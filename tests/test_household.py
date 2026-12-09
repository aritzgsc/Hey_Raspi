import json

import httpx
import pytest
from fastapi.testclient import TestClient

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity, Proposal
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.integrations.google_calendar import agenda
from heyraspi.memory.store import Store
from heyraspi.secrets import Vault
from heyraspi.web.app import create_app

PASSWORD = "Household test pass 42!"  # noqa: S105 -- Cuenta de pruebas desechable.


def login(client, username):
    response = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json()["csrf"]}


def test_personal_preferences_and_playlist_links_are_isolated(tmp_path):
    app = create_app(tmp_path, bootstrap_token="test-bootstrap")
    with TestClient(app) as alice:
        bob = TestClient(app)
        setup = {"username": "alice", "password": PASSWORD, "setup_token": "test-bootstrap"}
        assert alice.post("/api/v1/setup/admin", json=setup).status_code == 201
        a = login(alice, "alice")
        assert (
            alice.post(
                "/api/v1/people",
                headers=a,
                json={
                    "username": "bob",
                    "password": PASSWORD,
                    "role": "member",
                },
            ).status_code
            == 201
        )
        b = login(bob, "bob")
        preferences = bob.get("/api/v1/me/preferences").json()
        preferences.update(accent="amber", briefing="detailed", calendar_voice=True)
        assert bob.put("/api/v1/me/preferences", headers=b, json=preferences).status_code == 200
        assert alice.get("/api/v1/me/preferences").json()["accent"] == "mint"
        assert alice.get("/api/v1/me/preferences").json()["calendar_voice"] is False
        assert bob.get("/api/v1/me/preferences").json()["briefing"] == "detailed"
        assert (
            bob.put(
                "/api/v1/preferences", headers=b, json=alice.get("/api/v1/preferences").json()
            ).status_code
            == 403
        )

        link = {
            "name": "Clásica privada",
            "url": "https://open.spotify.com/playlist/" + "a" * 22 + "?si=tracking",
        }
        saved = bob.post("/api/v1/me/spotify/lists", headers=b, json=link)
        assert saved.status_code == 201
        assert "tracking" not in saved.text
        assert alice.get("/api/v1/me/spotify/lists").json() == []
        assert bob.get("/api/v1/me/spotify/lists").json()[0]["name"] == link["name"]
        assert (
            alice.delete("/api/v1/me/spotify/lists/" + saved.json()["id"], headers=a).status_code
            == 404
        )
        assert (
            bob.post(
                "/api/v1/me/spotify/lists",
                headers=b,
                json={**link, "url": "https://open.spotify.com.evil.example/playlist/" + "a" * 22},
            ).status_code
            == 422
        )
        bob.close()


async def test_calendar_voice_reads_only_the_authenticated_owner(tmp_path):
    from time import time

    store = Store(tmp_path / "voice.sqlite")
    vault = Vault(store, tmp_path)
    try:
        for person in ("alice", "bob"):
            vault.set(
                "google.tokens." + person,
                json.dumps(
                    {
                        "access_token": "test-" + person,
                        "expires_at": time() + 300,
                    }
                ),
            )
        vault.set("google.voice_owner", "alice")

        def respond(request):
            who = request.headers["authorization"].split("-")[-1]
            return httpx.Response(
                200,
                json={"items": [{"summary": "Agenda de " + who, "start": {"date": "2026-11-08"}}]},
            )

        transport = httpx.MockTransport(respond)
        bob = await agenda(vault, Identity("bob", "member", "voice"), True, transport)
        assert bob["events"][0]["title"] == "Agenda de bob"
        ambient = await agenda(
            vault, Identity("voice_local", "voice_local", "voice"), True, transport
        )
        assert ambient["state"] == "DENIED"
        assert "events" not in ambient
    finally:
        store.close()


async def test_style_uses_local_tags_and_refuses_unrelated_music(tmp_path, monkeypatch):
    store = Store(tmp_path / "music.sqlite")
    engine = Engine(store, SimulatedGateway())
    try:
        for key, name, genres in [
            ("a" * 24, "Aria de Bach", ["Clásica"]),
            ("b" * 24, "Un rock", ["Rock"]),
        ]:
            (engine.media.directory / (key + ".ogg")).touch()
            (engine.media.directory / (key + ".json")).write_text(
                json.dumps({"name": name, "tags": genres}, ensure_ascii=False), encoding="utf-8"
            )
        chosen = []
        monkeypatch.setattr(
            engine.media, "play", lambda track_id, *a, **kw: chosen.append(track_id)
        )
        who = Identity("voice_local", "voice_local", "voice")
        good = await engine.execute(who, Proposal("media.play", {"style": "música clásica"}))
        assert good["state"] == "APPLIED" and chosen == ["a" * 24]
        # El modelo puede elegir query para un género. Solo se aceptan coincidencias reales.
        by_tag = await engine.execute(
            who, Proposal("media.play", {"query": "Clásica", "style": "clásica"})
        )
        assert by_tag["state"] == "APPLIED" and chosen == ["a" * 24, "a" * 24]
        missing = await engine.execute(who, Proposal("media.play", {"style": "metal extremo"}))
        assert missing["state"] == "NEEDS_INPUT" and chosen == ["a" * 24, "a" * 24]
    finally:
        store.close()


@pytest.mark.parametrize(
    "identity", [Identity("alice", "member", "voice"), Identity("bob", "admin", "voice")]
)
async def test_voice_pipeline_keeps_authenticated_identity(tmp_path, identity):
    from heyraspi.voice.pipeline import VoicePipeline

    class FakeSTT:
        def transcribe(self, audio):
            return "¿Qué tengo en mi calendario?"

    class SilentTTS:
        def speak(self, text):
            pass

    class Recorder:
        import asyncio

        inference_lock = asyncio.Lock()
        seen = None

        async def handle(self, person, text, **kwargs):
            self.seen = person
            return {"state": "REPLY", "text": "Tu agenda."}

        def emit(self, owner, event, data):
            if event == "voice.result":
                assert owner == identity.person_id

    engine = Recorder()
    pipeline = VoicePipeline(engine, FakeSTT(), SilentTTS())
    pipeline.set_muted(False)
    await pipeline.process(b"audio", identity=identity)
    assert engine.seen == identity
