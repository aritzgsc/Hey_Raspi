"""Descarga una copia candidata de Qwen3.5-0.8B GGUF con SHA-256 verificado."""

from __future__ import annotations

import argparse
import hashlib
import os
import tempfile
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

MODEL_URL = (
    "https://huggingface.co/ggml-org/Qwen3.5-0.8B-GGUF/resolve/main/"
    "Qwen3.5-0.8B-Q4_0.gguf"
)
MODEL_SHA256 = "57d1997790d1744fba5b40a7317df71ea5e2acee28c47e78f0cce39c0703f8cf"
MODEL_LIMIT = 650_000_000
DEFAULT_DEST = (
    Path(__file__).resolve().parents[1]
    / ".local/models/candidates/Qwen3.5-0.8B-Q4_0.gguf"
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def install(destination: Path = DEFAULT_DEST) -> None:
    destination = destination.expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file():
        if sha256_file(destination) == MODEL_SHA256:
            print(f"Qwen3.5-0.8B ya está verificado en {destination}")
            return
        raise FileExistsError(
            f"{destination} ya existe y su SHA-256 no coincide; no se sobrescribe."
        )

    request = Request(MODEL_URL, headers={"User-Agent": "HEY-RASPI-Model-Installer/1.0"})
    digest = hashlib.sha256()
    size = 0
    with tempfile.NamedTemporaryFile(
        dir=destination.parent, prefix=".qwen35-download-", delete=False
    ) as temporary:
        pending = Path(temporary.name)

    try:
        with urlopen(request, timeout=60) as response, pending.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                if size > MODEL_LIMIT:
                    raise ValueError("El modelo supera el tamaño máximo esperado.")
                digest.update(chunk)
                output.write(chunk)

        if digest.hexdigest() != MODEL_SHA256:
            raise ValueError("El SHA-256 de Qwen3.5 no coincide; se descarta la descarga.")
        os.replace(pending, destination)
    finally:
        pending.unlink(missing_ok=True)

    print(f"Qwen3.5-0.8B Q4_0 descargado en {destination}")
    print(f"{size:,} bytes · SHA-256 correcto")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    args = parser.parse_args()
    try:
        install(args.dest)
    except (OSError, ValueError, URLError) as exc:
        parser.exit(1, f"No se pudo descargar Qwen3.5-0.8B: {exc}\n")


if __name__ == "__main__":
    main()
