import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from manage import load_env

from heyraspi.core.knowledge import index_project_knowledge
from heyraspi.memory.store import Store


def main() -> int:
    load_env()
    data = Path(os.getenv("HEYRASPI_DATA_DIR") or ROOT / ".local/state")
    parser = argparse.ArgumentParser(description="Indexa documentación local para RAG FTS5.")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument(
        "--extra",
        type=Path,
        default=Path(os.getenv("HEYRASPI_KNOWLEDGE_DIR") or data / "knowledge"),
    )
    args = parser.parse_args()
    store = Store(data / "heyraspi.sqlite")
    try:
        result = index_project_knowledge(store, args.root, args.extra)
    finally:
        store.close()
    print(
        f"Documentos: {result['files']}; fragmentos: {result['chunks']}; "
        f"fuentes actualizadas: {result['changed_sources']}; "
        f"retiradas: {result['removed_sources']}; omitidos: {result['skipped']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
