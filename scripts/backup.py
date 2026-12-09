"""Copia SQLite coherente y cifrada; guarda la clave por un canal separado."""

import argparse
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from heyraspi.memory.store import Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--restore", action="store_true")
    parser.add_argument(
        "--data", type=Path, default=Path(os.getenv("HEYRASPI_DATA_DIR", ".local/state"))
    )
    args = parser.parse_args()
    key = (args.data / "secret.key").read_bytes()
    fernet = Fernet(key)
    if args.restore:
        target = args.data / "restored.sqlite"
        if target.exists():
            raise SystemExit("La copia restaurada ya existe; se conserva sin sobrescribir")
        target.write_bytes(fernet.decrypt(args.output.read_bytes()))
        with sqlite3.connect(target) as db:
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise SystemExit("La copia no supera la verificación de SQLite")
        print(
            "Restaurado como restored.sqlite. Revisa la auditoría y detén los servicios antes de sustituir la base activa."
        )
    else:
        store = Store(args.data / "heyraspi.sqlite")
        with tempfile.TemporaryDirectory(dir=args.data) as temporary:
            backup = Path(temporary) / "snapshot.sqlite"
            store.backup(backup)
            args.output.write_bytes(fernet.encrypt(backup.read_bytes()))
            args.output.chmod(0o600)
        store.close()
        print("Copia cifrada creada. Conserva secret.key por separado.")


if __name__ == "__main__":
    main()
