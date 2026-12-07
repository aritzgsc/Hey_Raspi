"""Trazas locales acotadas. El llamante suministra solo metadatos técnicos."""

import json
import logging
from pathlib import Path


def record(directory: Path, name: str, fields: dict) -> None:
    try:
        folder = directory / "brain_v2"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = folder / (name + ".jsonl")
        if path.exists() and path.stat().st_size >= 1024 * 1024:
            path.replace(path.with_suffix(".previous.jsonl"))
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(fields, ensure_ascii=False) + "\n")
    except OSError:
        logging.getLogger(__name__).warning("No se pudo guardar la traza local del cerebro.")
