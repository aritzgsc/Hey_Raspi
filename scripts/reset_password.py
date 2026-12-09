"""Recuperación local: no expone una ruta de restablecimiento en la red."""

import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from heyraspi.memory.store import Store
from heyraspi.web.security import password_hash


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Uso: python scripts/reset_password.py USUARIO")
    password = getpass.getpass("Nueva contraseña (mínimo 12 caracteres): ")
    if len(password) < 12 or password != getpass.getpass("Repítela: "):
        raise SystemExit("Las contraseñas no coinciden o son demasiado cortas")
    store = Store(Path(os.getenv("HEYRASPI_DATA_DIR", ".local/state")) / "heyraspi.sqlite")
    if not store.rows("SELECT id FROM person WHERE id=?", (sys.argv[1],)):
        raise SystemExit("Usuario no encontrado")
    store.execute("UPDATE person SET pw_hash=? WHERE id=?", (password_hash(password), sys.argv[1]))
    store.execute("DELETE FROM session WHERE person_id=?", (sys.argv[1],))
    store.audit(sys.argv[1], "web", "password.local_reset", {})
    store.close()
    print("Contraseña cambiada y sesiones cerradas.")


if __name__ == "__main__":
    main()
