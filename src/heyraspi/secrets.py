from pathlib import Path

from cryptography.fernet import Fernet

from heyraspi.memory.store import Store


class Vault:
    """Protege copias de la base; la clave local no protege frente al administrador."""

    def __init__(self, store: Store, directory: Path):
        key = directory / "secret.key"
        if not key.exists():
            with key.open("xb") as stream:
                stream.write(Fernet.generate_key())
            key.chmod(0o600)
        self.fernet, self.store = Fernet(key.read_bytes()), store

    def set(self, name: str, secret: str) -> None:
        encrypted = self.fernet.encrypt(secret.encode()).decode()
        self.store.execute(
            "INSERT INTO setting(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("secret." + name, encrypted),
        )

    def set_if_current(
        self, name: str, secret: str, *, guard: str, expected: str, consume: bool = False
    ) -> bool:
        """Evita reactivar una conexión que se desvinculó durante una petición externa."""
        encrypted = self.fernet.encrypt(secret.encode()).decode()
        with self.store.lock, self.store.db:
            self.store.db.execute("BEGIN IMMEDIATE")
            if self.get(guard) != expected:
                return False
            self.store.db.execute(
                "INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("secret." + name, encrypted),
            )
            if consume:
                self.store.db.execute("DELETE FROM setting WHERE key=?", ("secret." + guard,))
            return True

    def get(self, name: str) -> str | None:
        rows = self.store.rows("SELECT value FROM setting WHERE key=?", ("secret." + name,))
        return self.fernet.decrypt(rows[0]["value"].encode()).decode() if rows else None
