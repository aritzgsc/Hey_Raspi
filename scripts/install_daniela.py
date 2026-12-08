"""Descarga de Daniela fijada por revisión y SHA-256, dentro del proyecto."""

import hashlib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REVISION = "e7229f7d33a10e145e109b886d661984201ac3c4"
BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/" + REVISION + "/es/es_AR/daniela/high/"
FILES = {
    "es_AR-daniela-high.onnx": "7ceb1fc0dab349418c5b54a639ae9ee595212d7c9ea422220d8419163d5cc985",
    "es_AR-daniela-high.onnx.json": "aedbf69647e1d754c62ecf8e0366ca5f16af3e768e3c6b5329af6eb6bde3852b",
    "MODEL_CARD": "39fda44bb85009b0bd7aabb455b113e50abf1f2a2013f3264c482691105e4e3b",
}


def main():
    folder = ROOT / ".local/models/piper"
    folder.mkdir(parents=True, exist_ok=True)
    for name, digest in FILES.items():
        target = folder / ("daniela_MODEL_CARD" if name == "MODEL_CARD" else name)
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
            print(name, "verificado")
            continue
        partial = target.with_suffix(target.suffix + ".part")
        try:
            with (
                urllib.request.urlopen(BASE + name, timeout=120) as response,  # noqa: S310 -- URL HTTPS constante y archivos fijados por hash.
                partial.open("wb") as output,
            ):
                while data := response.read(1024 * 1024):
                    output.write(data)
            if hashlib.sha256(partial.read_bytes()).hexdigest() != digest:
                raise ValueError("La descarga no coincide con el SHA-256 fijado")
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
        print(name, "instalado y verificado")


if __name__ == "__main__":
    main()
