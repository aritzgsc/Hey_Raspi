#!/usr/bin/env python3
"""Install optional, local browser wake assets. No audio or credentials are uploaded."""
import base64
import hashlib
import io
import json
import re
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "src/heyraspi/web/static/wake-assets"
VERSION = "0.0.8"
MODEL = "vosk-model-small-es-0.42"
LAYOUT = 4
WORKER_URL = "/static/wake-assets/vosk-worker.js"


def download(url: str, maximum: int) -> bytes:
    with urllib.request.urlopen(url, timeout=90) as response:
        data = response.read(maximum + 1)
    if not data or len(data) > maximum:
        raise ValueError("Tamaño de descarga no válido")
    return data


def separate_worker(source: bytes) -> tuple[bytes, bytes]:
    """Externalize the single inlined worker produced by the pinned Rollup loader.

    Mirror createURL's base64 decode and first-line removal. Refuse an unknown
    bundle instead of relaxing the document's CSP or guessing at its contents.
    """
    pattern = rb"""createBase64WorkerFactory\(\s*(['"])([A-Za-z0-9+/=]{1000,})\1\s*,\s*(?:null|undefined)(?:\s*,\s*false)?\s*\)"""
    matches = list(re.finditer(pattern, source))
    if len(matches) != 1:
        raise ValueError("No se reconoce el worker integrado de Vosk 0.0.8.")
    match = matches[0]
    decoded = base64.b64decode(match.group(2), validate=True).decode("latin-1")
    start = decoded.find("\n", 10)
    if start < 0:
        raise ValueError("No se reconoce el encabezado del worker Vosk.")
    worker = decoded[start + 1:].encode("utf-8")
    if b"RecognizerWorker" not in worker or b"createNamedFunction" not in worker:
        raise ValueError("El contenido del worker Vosk no es el esperado.")
    factory = f'(function(options){{return new Worker("{WORKER_URL}", options);}})'.encode()
    return source[:match.start()] + factory + source[match.end():], worker


def memory_only_worker(worker: bytes) -> bytes:
    """Use the default Emscripten MEMFS, avoiding the broken IDBFS sync path.

    The upstream RecognizerWorker creates /vosk, mounts IDBFS, syncs before
    downloading and syncs again after extraction. MEMFS already exists; keep
    mkdir, extraction and model construction, replacing only those three calls.
    Reject unknown bundles instead of silently publishing an unpatched worker.
    """
    if b"/* HEYRASPI: use MEMFS */" in worker:
        # Recover an interrupted upgrade where the worker was replaced but the
        # readiness manifest still refers to layout 2.
        if re.search(rb"this\.Vosk\.(?:FS\.mount|syncFilesystem)\(", worker):
            raise ValueError("El worker Vosk esta parcialmente actualizado.")
        return worker
    mount = rb"this\.Vosk\.FS\.mount\(\s*this\.Vosk\.IDBFS\s*,\s*\{\s*\}\s*,\s*storagePath\s*\)\s*;"
    worker, count = re.subn(mount, b"/* HEYRASPI: use MEMFS */", worker)
    if count != 1:
        raise ValueError("No se reconoce el montaje IDBFS del worker Vosk.")
    for direction in (b"true", b"false"):
        sync = rb"return\s+this\.Vosk\.syncFilesystem\(\s*" + direction + rb"\s*\)\s*;"
        worker, count = re.subn(sync, b"return Promise.resolve();", worker)
        if count != 1:
            raise ValueError("No se reconoce la sincronizacion IDBFS del worker Vosk.")
    return worker


def direct_model_worker(worker: bytes) -> bytes:
    """Bypass the native archive writer and verify every file in MEMFS."""
    worker = memory_only_worker(worker)
    marker = b"/* HEYRASPI: direct model loader */"
    if marker in worker:
        if b"heyRaspiLoadModel(this.Vosk, fullModelUrl.toString(), modelPath)" not in worker:
            raise ValueError("El cargador directo está parcialmente instalado.")
        return worker
    call = rb"return\s+this\.Vosk\.downloadAndExtract\(\s*fullModelUrl\.toString\(\)\s*,\s*modelPath\s*\)\s*;"
    worker, count = re.subn(call, b"return heyRaspiLoadModel(this.Vosk, fullModelUrl.toString(), modelPath);", worker)
    if count != 1:
        raise ValueError("No se reconoce la extracción del modelo Vosk.")
    ctor = rb"this\.model\s*=\s*new this\.Vosk\.Model\(modelPath\)\s*;"
    worker, count = re.subn(
        ctor,
        b'try { this.model = new this.Vosk.Model(modelPath); } catch (error) { '
        b'throw new Error("Vosk no pudo abrir el modelo verificado: " + (error?.message || String(error))); }',
        worker,
    )
    if count != 1:
        raise ValueError("No se reconoce el constructor del modelo Vosk.")
    loader = (ROOT / "scripts/browser_model_loader.js").read_bytes()
    # Append a hoisted function declaration, preserving upstream directives.
    return worker + b"\n" + marker + b"\n" + loader


def ready():
    try:
        info = json.loads((ASSETS / "ready.json").read_text(encoding="utf-8"))
        return info == {"version": VERSION, "model": MODEL, "layout": LAYOUT} and all(
            (ASSETS / name).is_file()
            for name in ("vosk.js", "vosk-worker.js", "model.tar.gz")
        )
    except (OSError, ValueError):
        return False


def main():
    if ready():
        print("Los recursos de escucha local ya están instalados.")
        return
    # Upgrade existing layouts 2 and 3 in place, without another download.
    try:
        old = json.loads((ASSETS / "ready.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    if old.get("version") == VERSION and old.get("model") == MODEL and old.get("layout") in (2, 3) and all(
        (ASSETS / name).is_file()
        for name in ("vosk.js", "vosk-worker.js", "model.tar.gz")
    ):
        worker = direct_model_worker((ASSETS / "vosk-worker.js").read_bytes())
        with tempfile.TemporaryDirectory(dir=ASSETS) as temporary:
            temp = Path(temporary)
            (temp / "vosk-worker.js").write_bytes(worker)
            (temp / "ready.json").write_text(json.dumps({"version": VERSION, "model": MODEL, "layout": LAYOUT}), encoding="utf-8")
            for name in ("vosk-worker.js", "ready.json"):
                (temp / name).replace(ASSETS / name)
        print("Worker actualizado: carga directa y verificada del modelo, sin nuevas descargas.")
        return
    print("Descargando Vosk para el navegador (versión fija)...")
    metadata = json.loads(download(f"https://registry.npmjs.org/vosk-browser/{VERSION}", 2_000_000))
    distribution = metadata["dist"]
    archive = download(
        f"https://registry.npmjs.org/vosk-browser/-/vosk-browser-{VERSION}.tgz", 20_000_000
    )
    integrity = "sha512-" + base64.b64encode(hashlib.sha512(archive).digest()).decode()
    if integrity != distribution["integrity"]:
        raise ValueError("Integridad npm incorrecta")
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as package:
        member = package.getmember("package/dist/vosk.js")
        if not member.isfile() or not 1_000 < member.size < 20_000_000:
            raise ValueError("Distribución Vosk inválida")
        source = package.extractfile(member).read()
    source, worker = separate_worker(source)
    worker = direct_model_worker(worker)
    ASSETS.mkdir(parents=True, exist_ok=True)
    # Reuse the already prepared model if this is an upgrade from layout 1.
    try:
        old = json.loads((ASSETS / "ready.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    if old.get("model") == MODEL and (ASSETS / "model.tar.gz").is_file():
        with tempfile.TemporaryDirectory(dir=ASSETS) as temporary:
            temp = Path(temporary)
            (temp / "vosk.js").write_bytes(source)
            (temp / "vosk-worker.js").write_bytes(worker)
            (temp / "ready.json").write_text(json.dumps({"version": VERSION, "model": MODEL, "layout": LAYOUT}), encoding="utf-8")
            for name in ("vosk-worker.js", "vosk.js", "ready.json"):
                (temp / name).replace(ASSETS / name)
        print("Worker actualizado. Se conserva el modelo español ya descargado.")
        return
    print("Descargando el modelo español pequeño de Vosk (aprox. 39 MB)...")
    archive = download(f"https://alphacephei.com/vosk/models/{MODEL}.zip", 80_000_000)
    with tempfile.TemporaryDirectory(dir=ASSETS) as temporary:
        temp = Path(temporary)
        (temp / "vosk.js").write_bytes(source)
        (temp / "vosk-worker.js").write_bytes(worker)
        total = 0
        names = set()
        with zipfile.ZipFile(io.BytesIO(archive)) as model, tarfile.open(
            temp / "model.tar.gz", "w:gz"
        ) as target:
            for info in model.infolist():
                path = PurePosixPath(info.filename)
                if info.is_dir():
                    continue
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or not path.parts
                    or path.parts[0] != MODEL
                    or len(path.parts) < 2
                    or info.flag_bits & 1
                    or info.file_size > 100_000_000
                ):
                    raise ValueError("Entrada de modelo no válida")
                total += info.file_size
                if total > 250_000_000:
                    raise ValueError("Modelo demasiado grande")
                name = str(path)
                if name in names:
                    raise ValueError("Entrada duplicada")
                names.add(name)
                entry = tarfile.TarInfo(name)
                entry.size = info.file_size
                entry.mode = 0o644
                with model.open(info) as content:
                    target.addfile(entry, content)
        if not {f"{MODEL}/am/final.mdl", f"{MODEL}/conf/mfcc.conf", f"{MODEL}/conf/model.conf"} <= names:
            raise ValueError("Faltan archivos del modelo español")
        (temp / "ready.json").write_text(json.dumps({"version": VERSION, "model": MODEL, "layout": LAYOUT}), encoding="utf-8")
        for name in ("vosk-worker.js", "vosk.js", "model.tar.gz", "ready.json"):
            (temp / name).replace(ASSETS / name)
    print("Listo. Activa «Oye Raspi» desde la barra superior del cliente.")


if __name__ == "__main__":
    main()
