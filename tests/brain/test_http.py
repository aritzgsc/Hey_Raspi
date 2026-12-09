from fastapi.testclient import TestClient

from heyraspi.core.engine import Engine
from heyraspi.web.app import create_app


def test_math_http_and_error_envelope(tmp_path, monkeypatch):
    monkeypatch.setenv("HEYRASPI_BRAIN", "v2")
    app = create_app(tmp_path, bootstrap_token="test-bootstrap")
    with TestClient(app, raise_server_exceptions=False) as client:
        credentials = dict(username="tester", password="Long local test password 42!")
        client.post("/api/v1/setup/admin", json={**credentials, "setup_token": "test-bootstrap"})
        headers = {
            "X-CSRF-Token": client.post("/api/v1/auth/login", json=credentials).json()["csrf"]
        }
        body = {
            "text": "¿Cuánto es el veintiuno por ciento de doscientos cincuenta euros?",
            "request_id": "math0001",
        }
        res = client.post("/api/v1/chat", headers=headers, json=body)
        assert res.status_code == 200 and "52,50 euros" in res.json()["text"], res.status_code

        async def broken(*args, **kwargs):
            raise RuntimeError("dato privado")

        monkeypatch.setattr(Engine, "handle", broken)
        res = client.post("/api/v1/chat", headers=headers, json=body)
        assert res.status_code == 500 and res.json()["request_id"] == "math0001"
        assert "privado" not in res.text
