"""Instala Canary 180M Flash INT8 desde el paquete oficial de sherpa-onnx."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from urllib.error import URLError
from urllib.request import Request, urlopen

ARCHIVE_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    "sherpa-onnx-nemo-canary-180m-flash-en-es-de-fr-int8.tar.bz2"
)
ARCHIVE_SHA256 = "7a38ed8b13f014ad632b09ff8d22e0c6f1359dd046af9235d281dfae841b9ab9"
ARCHIVE_LIMIT = 200_000_000
REQUIRED_FILES = ("encoder.int8.onnx", "decoder.int8.onnx", "tokens.txt")
DEFAULT_DEST = Path(__file__).resolve().parents[1] / ".local/models/canary-int8"


def download_archive(destination: Path) -> int:
    request = Request(ARCHIVE_URL, headers={"User-Agent": "HEY-RASPI-Canary-Installer/1.0"})
    digest = hashlib.sha256()
    size = 0
    with urlopen(request, timeout=60) as response, destination.open("wb") as output:
        while chunk := response.read(1024 * 1024):
            size += len(chunk)
            if size > ARCHIVE_LIMIT:
                raise ValueError("El paquete Canary supera el límite de descarga esperado.")
            digest.update(chunk)
            output.write(chunk)
    if digest.hexdigest() != ARCHIVE_SHA256:
        raise ValueError("El SHA-256 del paquete Canary no coincide; se descarta la descarga.")
    return size


def extract_archive(archive_path: Path, destination: Path) -> None:
    """Extrae únicamente los tres archivos esperados, sin confiar en rutas del tar."""
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, mode="r:bz2") as archive:
        members = {}
        for member in archive.getmembers():
            if not member.isfile():
                continue
            name = PurePosixPath(member.name).name
            if name not in REQUIRED_FILES:
                continue
            if name in members:
                raise ValueError(f"El paquete contiene más de un archivo {name}.")
            if member.size <= 0:
                raise ValueError(f"El archivo {name} está vacío.")
            members[name] = member

        missing = [name for name in REQUIRED_FILES if name not in members]
        if missing:
            raise ValueError("Faltan archivos del modelo Canary: " + ", ".join(missing))

        for name in REQUIRED_FILES:
            source = archive.extractfile(members[name])
            if source is None:
                raise ValueError(f"No se puede leer el archivo {name}.")
            target = destination / name
            with source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
            if target.stat().st_size != members[name].size:
                raise ValueError(f"La extracción de {name} quedó incompleta.")


def install(destination: Path = DEFAULT_DEST) -> None:
    destination = destination.expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_dir() and all(
        (destination / name).is_file() and (destination / name).stat().st_size > 0
        for name in REQUIRED_FILES
    ):
        print(f"Canary ya está instalado en {destination}")
        return

    with tempfile.TemporaryDirectory(prefix=".canary-install-", dir=destination.parent) as temp:
        workspace = Path(temp)
        archive_path = workspace / "canary.tar.bz2"
        staged = workspace / "model"
        size = download_archive(archive_path)
        extract_archive(archive_path, staged)

        backup = None
        if destination.exists():
            backup = Path(
                tempfile.mkdtemp(prefix=destination.name + ".previous-", dir=destination.parent)
            )
            backup.rmdir()
            os.replace(destination, backup)
        try:
            os.replace(staged, destination)
        except OSError:
            if backup is not None and backup.exists():
                os.replace(backup, destination)
            raise

    print(f"Canary 180M Flash INT8 instalado en {destination}")
    print(f"Paquete verificado: {size:,} bytes · SHA-256 correcto")
    if backup is not None:
        print(f"Se conservó el directorio anterior en {backup}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    args = parser.parse_args()
    try:
        install(args.dest)
    except (OSError, ValueError, tarfile.TarError, URLError) as exc:
        parser.exit(1, f"No se pudo instalar Canary: {exc}\n")


if __name__ == "__main__":
    main()
