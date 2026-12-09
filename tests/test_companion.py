import json
import secrets

import httpx
import pytest
from fastapi.testclient import TestClient

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.integrations.internet import InternetTools, feed_items
from heyraspi.memory.store import Store
from heyraspi.web.app import create_app


def test_rss_rejects_entities_and_untrusted_links():
    with pytest.raises(ValueError):
        feed_items(b'<!DOCTYPE rss [<!ENTITY a "b">]><rss/>')
    assert (
        feed_items(
            b"<rss><channel><item><title>X</title><link>javascript:alert(1)</link></item></channel></rss>"
        )
        == []
    )


async def test_search_has_sources_and_goes_through_audited_executor(tmp_path):
    store = Store(tmp_path / "internet.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        engine.internet = InternetTools(
            store,
            httpx.MockTransport(
                lambda request: httpx.Response(
                    200,
                    content=b"<rss><channel><item><title>Fuente sobre la ultima Raspberry</title><link>https://example.org</link><pubDate>today</pubDate></item></channel></rss>",
                )
            ),
        )
        result = await engine.handle(
            Identity("alice", "member", "web"), "Busca la última Raspberry"
        )
        assert result["state"] == "APPLIED"
        assert result["sources"][0]["url"] == "https://example.org"
        assert store.rows("SELECT action,state FROM command")[0] == {
            "action": "web.search",
            "state": "APPLIED",
        }
        assert store.verify_audit()
        assert "web.search" in [
            x["name"]
            for x in engine.assistant_context(Identity("alice", "member", "web"))["abilities"]
        ]
    finally:
        store.close()


def test_home_preferences_and_secrets_require_auth_and_are_persistent(tmp_path):
    app = create_app(tmp_path, bootstrap_token="test-bootstrap")
    with TestClient(app) as client:
        assert client.get("/api/v1/preferences").status_code == 401
        assert (
            client.post(
                "/api/v1/setup/admin",
                json={
                    "username": "aritz",
                    "password": "Disposable long password 42!",
                    "setup_token": "test-bootstrap",
                },
            ).status_code
            == 201
        )
        login = client.post(
            "/api/v1/auth/login",
            json={"username": "aritz", "password": "Disposable long password 42!"},
        )
        headers = {"X-CSRF-Token": login.json()["csrf"]}
        prefs = client.get("/api/v1/preferences").json()
        prefs["home_name"] = "Mi rincón"
        assert client.put("/api/v1/preferences", json=prefs).status_code == 403
        assert client.put("/api/v1/preferences", json=prefs, headers=headers).status_code == 200
        assert client.get("/api/v1/preferences").json()["home_name"] == "Mi rincón"
        plan = {
            "rooms": [
                {"id": "study", "name": "Estudio", "x": 5, "y": 5, "width": 40, "height": 30}
            ],
            "placements": [],
        }
        assert client.put("/api/v1/home/plan", json=plan, headers=headers).status_code == 200
        assert client.get("/api/v1/home/plan").json()["rooms"][0]["name"] == "Estudio"
        plan["rooms"][0]["x"] = 90
        assert client.put("/api/v1/home/plan", json=plan, headers=headers).status_code == 422
        secret = secrets.token_urlsafe(16)
        assert (
            client.put(
                "/api/v1/connections/secret",
                json={"service": "google.weather", "value": secret},
                headers=headers,
            ).status_code
            == 200
        )
        assert secret not in json.dumps(client.get("/api/v1/connections").json())
        assert client.get("/api/v1/connections").json()["weather"] is True


async def test_google_weather_and_stock_quote_use_configured_services(tmp_path):
    from heyraspi.preferences import Preferences, save_value

    store = Store(tmp_path / "providers.sqlite")
    try:
        settings = Preferences(latitude=43.2, longitude=-2.9)
        save_value(store, "app.preferences", settings.model_dump())
        seen = []

        def response(request):
            seen.append(request)
            if request.url.host == "weather.googleapis.com":
                assert request.url.params["location.latitude"] == "43.2"
                return httpx.Response(
                    200,
                    json={
                        "weatherCondition": {"description": {"text": "Nublado"}},
                        "temperature": {"degrees": 16},
                        "currentTime": "2026-11-08T12:00:00Z",
                    },
                )
            assert request.url.params["symbol"] == "AAPL"
            return httpx.Response(
                200,
                json={
                    "Global Quote": {"05. price": "123.45", "07. latest trading day": "2026-11-06"}
                },
            )

        internet = InternetTools(store, httpx.MockTransport(response))
        internet.vault.set("google.weather", "test-value")
        internet.vault.set("alphavantage", "test-value")
        who = Identity("alice", "member", "web")
        weather = await internet.call("weather.current", {}, who)
        quote = await internet.call("stocks.quote", {"symbol": "AAPL"}, who)
        assert weather["state"] == quote["state"] == "APPLIED"
        assert "16" in weather["text"] and "2026-11-06" in quote["text"]
        assert "test-value" not in json.dumps([weather, quote])
        assert len(seen) == 2
    finally:
        store.close()


async def test_google_calendar_connection_is_personal_and_oauth_state_is_checked(tmp_path):
    from urllib.parse import parse_qs, urlparse

    from heyraspi.integrations.google_calendar import agenda, begin, finish
    from heyraspi.secrets import Vault

    store = Store(tmp_path / "calendar.sqlite")
    try:
        vault = Vault(store, tmp_path)
        vault.set(
            "google.client", json.dumps({"client_id": "test-client", "client_secret": "test-value"})
        )
        url = begin(vault, "alice", "http://127.0.0.1:8765/api/v1/connections/calendar/callback")
        query = parse_qs(urlparse(url).query)
        assert query["code_challenge_method"] == ["S256"]
        assert query["scope"] == ["https://www.googleapis.com/auth/calendar.events.readonly"]
        assert "test-value" not in url
        with pytest.raises(ValueError):
            await finish(vault, "alice", "wrong-state", "unused")
        assert (await agenda(vault, Identity("bob", "member", "web"), False))[
            "state"
        ] == "NEEDS_INPUT"
        assert (await agenda(vault, Identity("voice_local", "voice_local", "voice"), False))[
            "state"
        ] == "DENIED"
        assert (await agenda(vault, Identity("alice", "member", "telegram_group"), True))[
            "state"
        ] == "DENIED"
    finally:
        store.close()


async def test_music_voice_order_uses_executor_and_the_selected_output(tmp_path, monkeypatch):
    import wave

    import numpy as np
    import sounddevice as sd

    store = Store(tmp_path / "music.sqlite")
    engine = Engine(store, SimulatedGateway())
    track_id = "a" * 24
    track = engine.media.directory / (track_id + ".wav")
    with wave.open(str(track), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(
            (np.sin(np.arange(3200) * 2 * np.pi * 440 / 16000) * 2000).astype(np.int16).tobytes()
        )
    played = []
    stopped = []

    class Stream:
        def __init__(self, **options):
            self.options = options

        def start(self):
            samples = np.zeros((512, 2), dtype=np.int16)
            self.options["callback"](samples, len(samples), None, None)
            played.append((samples, self.options["samplerate"], self.options))

        def close(self):
            self.options["finished_callback"]()
            stopped.append(True)

    monkeypatch.setattr(sd, "OutputStream", Stream)
    monkeypatch.setattr("heyraspi.media.laptop_devices", lambda: (1, 3))
    person = Identity("voice_local", "voice_local", "voice")
    try:
        result = await engine.handle(person, "Pon música.")
        assert result["state"] == "APPLIED"
        assert played[0][0].any() and played[0][1] == 44100
        assert played[0][2]["device"] == 3
        assert engine.media.playing == track_id
        result = await engine.handle(person, "Para la música.")
        assert result["state"] == "APPLIED" and stopped == [True]
        assert engine.media.playing is None
        assert store.verify_audit()
    finally:
        store.close()


async def test_web_search_prioritizes_relevant_excerpts_and_identifies_publishers(tmp_path):
    def respond(request):
        if request.url.host == "news.google.com":
            return httpx.Response(
                200,
                content=b"<rss><channel><item><title>Marte: sus lunas son Fobos y Deimos</title><description>La sonda estudia las dos lunas.</description><source>Diario de prueba</source><link>https://example.org/marte</link></item></channel></rss>",
            )
        return httpx.Response(
            200,
            content=b"<rss><channel><item><title>Diccionario de la palabra quien</title><link>https://example.org/quien</link></item></channel></rss>",
        )

    store = Store(tmp_path / "search.sqlite")
    try:
        result = await InternetTools(store, httpx.MockTransport(respond)).call(
            "web.search", {"query": "Marte lunas"}, Identity("alice", "member", "web")
        )
        assert result["results"][0]["url"] == "https://example.org/marte"
        assert result["results"][0]["publisher"] == "Diario de prueba"
        assert "Fobos y Deimos" in result["results"][0]["title"]
    finally:
        store.close()


async def test_equal_search_matches_prefer_more_recent_publications():
    from heyraspi.integrations.internet import search_sources

    def respond(request):
        return httpx.Response(
            200,
            content=b"<rss><channel><item><title>Marte en febrero</title><pubDate>Mon, 09 Feb 2026 08:00:00 GMT</pubDate><link>https://example.org/feb</link></item><item><title>Marte en octubre</title><pubDate>Fri, 02 Oct 2026 07:00:00 GMT</pubDate><link>https://example.org/oct</link></item></channel></rss>",
        )

    results = await search_sources("Marte", httpx.MockTransport(respond))
    assert [item["url"] for item in results] == [
        "https://example.org/oct",
        "https://example.org/feb",
    ]


async def test_calendar_pages_past_cancelled_events_without_losing_day_or_query(tmp_path):
    from heyraspi.integrations.google_calendar import agenda
    from heyraspi.secrets import Vault

    store = Store(tmp_path / "pages.sqlite")
    try:
        vault = Vault(store, tmp_path)
        vault.set(
            "google.tokens.alice", json.dumps({"access_token": "test", "expires_at": 4000000000})
        )
        calls = []

        def respond(request):
            params = request.url.params
            calls.append(dict(params))
            if "pageToken" not in params:
                return httpx.Response(
                    200, json={"items": [{"status": "cancelled"}], "nextPageToken": "p2"}
                )
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "a",
                            "summary": "Taller",
                            "location": "Aula 3",
                            "start": {"date": "2027-01-12"},
                            "end": {"date": "2027-01-13"},
                        }
                    ]
                },
            )

        args = dict(on_date="2027-01-12", query="Taller", limit=1)
        result = await agenda(
            vault, Identity("alice", "member", "web"), False, httpx.MockTransport(respond), **args
        )
        assert result["state"] == "APPLIED" and len(calls) == 2
        assert calls[0]["timeMin"].startswith("2027-01-12T00:00")
        assert calls[1] == {**calls[0], "pageToken": "p2"}
        assert result["events"][0]["location"] == "Aula 3"
        assert "todo el día" in result["text"]
        repeated = httpx.MockTransport(
            lambda _: httpx.Response(200, json={"items": [], "nextPageToken": "same"})
        )
        partial = await agenda(vault, Identity("alice", "member", "web"), False, repeated, **args)
        assert partial["state"] == "PARTIAL" and "No tienes citas" not in partial["text"]
    finally:
        store.close()
