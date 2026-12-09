import json
import secrets
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from heyraspi.brain.tool_routing import build_request
from heyraspi.core.catalog import catalog
from heyraspi.core.models import Identity
from heyraspi.core.tools import TOOLS
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.llm.backends import LlamaCppModel
from heyraspi.llm.runtime import LlamaRuntime
from heyraspi.web.app import create_app

QUESTION = "¿En qué fecha entró en servicio el puente de Göltzsch?"


def login(client):
    user = {"username": "captura", "password": secrets.token_urlsafe(34)}
    created = client.post("/api/v1/setup/admin", json={**user, "setup_token": "local-test"})
    assert created.status_code == 201
    response = client.post("/api/v1/auth/login", json=user)
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json()["csrf"]}


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYRASPI_BRAIN", "v2")
    monkeypatch.setenv("HEYRASPI_MODEL_ROUTING", "1")
    gateway = SimulatedGateway()
    gateway.add_node("studio", "Estudio", "Estudio")
    app = create_app(tmp_path, bootstrap_token="local-test", gateway=gateway)
    app.state.engine.laya = None
    return app


@pytest.mark.parametrize("use_wrong_tool", [False, True])
def test_web_chat_sends_a_json_system_catalog_and_uses_the_proposal(
    app, monkeypatch, tmp_path, use_wrong_tool
):
    requests, searches = [], []
    text = "¿Cuál es la versión estable actual de Haxe?" if use_wrong_tool else QUESTION

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        output = {
            "d": "act",
            "tool": "web.search",
            "args": {
                "query": QUESTION,
                "keywords": "puente de Göltzsch fecha de apertura",
                "search_mode": "reference",
            },
        }
        if use_wrong_tool:
            output = {"d": "act", "tool": "news.headlines", "args": {"topic": "Haxe"}}
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": json.dumps(output)},
                        "finish_reason": "stop",
                    }
                ]
            },
        )

    async def lookup(tool, args, identity):
        searches.append((tool, args))
        return {"state": "UNAVAILABLE", "text": "No hay fuentes en esta prueba.", "results": []}

    engine = app.state.engine
    client_model = LlamaCppModel(
        "http://127.0.0.1:8080", "test", transport=httpx.MockTransport(respond)
    )
    runtime = LlamaRuntime(Path(sys.executable), Path(__file__), tmp_path)

    async def start():
        return client_model

    monkeypatch.setattr(runtime, "start", start)
    engine.model = runtime
    engine.internet.call = lookup
    with TestClient(app) as client:
        headers = login(client)
        result = client.post("/api/v1/chat", json={"text": text}, headers=headers)
        assert result.status_code == 200
    assert len(requests) == 1
    prompt = json.loads(requests[0]["messages"][0]["content"])
    assert prompt["herramientas"]["web.search"]["argumentos"] == TOOLS["web.search"]["schema"]
    assert (
        prompt["herramientas"]["weather.current"]["argumentos"]
        == TOOLS["weather.current"]["schema"]
    )
    assert "device.read" in prompt["herramientas"]
    assert "simulation.set" not in prompt["herramientas"]
    assert "web.read" not in prompt["herramientas"]
    assert json.loads(requests[0]["messages"][1]["content"])["petición"] == text
    if use_wrong_tool:
        assert searches[0][0] == "web.search"
        assert searches[0][1]["search_mode"] == "current"
        assert result.json()["routing"]["public_evidence_fallback"] is True
        return
    assert searches == [
        (
            "web.search",
            {
                "query": QUESTION,
                "keywords": "puente de Göltzsch fecha de apertura",
                "search_mode": "reference",
            },
        )
    ]


def test_catalog_cannot_turn_a_question_into_a_light_write(app):
    def respond(request):
        output = {
            "d": "act",
            "tool": "lights.set",
            "args": {"entity_ids": ["light.studio"], "action": "on"},
        }
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": json.dumps(output)},
                        "finish_reason": "stop",
                    }
                ]
            },
        )

    engine = app.state.engine
    engine.model = LlamaCppModel(
        "http://127.0.0.1:8080", "test", transport=httpx.MockTransport(respond)
    )
    with TestClient(app) as client:
        headers = login(client)
        result = client.post(
            "/api/v1/chat", json={"text": "¿Me habré dejado iluminado el estudio?"}, headers=headers
        )
        assert result.status_code == 200
    assert engine.gateway.applied_count == 0
    assert not any(row["name"] == "lights.set" for row in result.json()["results"])


@pytest.mark.parametrize("library_ready", [False, True])
def test_music_uses_registry_contract_and_library_state(app, monkeypatch, library_ready):
    engine = app.state.engine
    tracks = (
        [{"id": "pista-lab", "name": "Pista de ensayo", "tags": ["jazz"]}] if library_ready else []
    )
    monkeypatch.setattr(engine.media, "tracks", lambda: tracks)
    owner = Identity("captura", "admin", "web")
    messages, _, allowed, _ = build_request(
        engine, owner, "Pon jazz de mi biblioteca", {}, public=True, local=("media.play",)
    )
    content = json.loads(messages[0]["content"])
    user = json.loads(messages[1]["content"])
    _, registry = catalog(engine, owner)
    assert set(content["herramientas"]) == set(registry.values()) - {"agent.respond", "web.read"}
    assert content["herramientas"]["media.stop"]["argumentos"] == TOOLS["media.stop"]["schema"]
    assert ("media.play" in allowed) == library_ready
    assert ("media.play" in user["herramientas_invocables"]) == library_ready
    if library_ready:
        assert content["herramientas"]["media.play"]["argumentos"] == TOOLS["media.play"]["schema"]
    else:
        assert (
            content["herramientas_no_disponibles"]["media.play"]["argumentos"]
            == TOOLS["media.play"]["schema"]
        )


def test_catalog_keeps_play_and_stop_on_the_real_app_path(app, monkeypatch):
    engine = app.state.engine
    playback = []
    track = {"id": "pista-lab", "name": "Pista de ensayo", "tags": ["jazz"]}
    monkeypatch.setattr(engine.media, "tracks", lambda: [track])
    monkeypatch.setattr(
        engine.media, "select", lambda query, style: track if query == "jazz" else None
    )
    monkeypatch.setattr(engine.media, "play", lambda track_id, *_: playback.append(track_id))
    monkeypatch.setattr(engine.media, "stop", lambda: playback.append("stop"))

    def unexpected_model_call(request):
        pytest.fail("Una orden de música ya ligada no debería llamar al modelo.")

    engine.model = LlamaCppModel(
        "http://127.0.0.1:8080", "test", transport=httpx.MockTransport(unexpected_model_call)
    )
    with TestClient(app) as client:
        headers = login(client)
        play = client.post("/api/v1/chat", json={"text": "Pon música de jazz"}, headers=headers)
        stop = client.post("/api/v1/chat", json={"text": "Para la música"}, headers=headers)

    assert [row["name"] for row in play.json()["results"]] == ["media.play"]
    assert [row["name"] for row in stop.json()["results"]] == ["media.stop"]
    assert playback == ["pista-lab", "stop"]
