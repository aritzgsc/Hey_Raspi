"""Instala los pesos fijados de Laya para el selector local."""

import argparse
import hashlib
import os
import tempfile
from pathlib import Path

import httpx

REVISION = "46b77bbf5642fec5f14e540570228a8cbe8ab81f"
BASE = f"https://huggingface.co/onnx-community/laya-multilingual-ONNX/resolve/{REVISION}"
FILES = {
    "tokenizer.json": "609d8f4c067cd3950f88594c5a802616cea245823836ef5848ee4fc40aab5b6f",
    "onnx/model_fp16.onnx_data": "3c9eb52f5f795f76d7a681197228131fac7e92c3e5a4c90b68ec4065699ee4cf",
    "onnx/model_fp16.onnx": "81f641e21289ddb2cd8ac774c1cddebfdb0fa7e4b183e49ad476d2faee46d98a",
}


def install(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with httpx.Client(follow_redirects=True, timeout=90) as client:
        for name, expected in FILES.items():
            target = folder / Path(name).name
            if target.is_file():
                with target.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() == expected:
                        continue
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
                pending = Path(temp.name)
            try:
                digest = hashlib.sha256()
                with client.stream("GET", f"{BASE}/{name}") as response, pending.open("wb") as dest:
                    response.raise_for_status()
                    for chunk in response.iter_bytes(1024 * 1024):
                        dest.write(chunk)
                        digest.update(chunk)
                if digest.hexdigest() != expected:
                    raise ValueError(f"Descarga incompleta o incorrecta de {name}")
                pending.replace(target)
            finally:
                pending.unlink(missing_ok=True)
    print(f"Laya preparado en {folder}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    state = Path(
        os.getenv("HEYRASPI_DATA_DIR") or Path(__file__).resolve().parents[1] / ".local/state"
    )
    folder = Path(os.getenv("HEYRASPI_LAYA_DIR") or state.parent / "models" / "laya")
    parser.add_argument("--dest", type=Path, default=folder)
    install(parser.parse_args().dest)
