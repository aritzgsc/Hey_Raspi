from heyraspi.memory.store import Store
from heyraspi.secrets import Vault


def test_secrets_are_encrypted_and_key_survives_restart(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    vault = Vault(store, tmp_path)
    vault.set("telegram.token", "test-only-token")
    raw = store.rows("SELECT value FROM setting WHERE key='secret.telegram.token'")[0]["value"]
    assert "test-only-token" not in raw
    assert Vault(store, tmp_path).get("telegram.token") == "test-only-token"
