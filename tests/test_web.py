from hashlib import sha256
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from heyraspi.web.app import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path, bootstrap_token="test-bootstrap")
    with TestClient(app) as c:
        yield c


def setup(c, name="aritz"):
    return c.post(
        "/api/v1/setup/admin",
        json={
            "username": name,
            "password": "Long local test password 42!",
            "setup_token": "test-bootstrap",
        },
    )


def login(c, name="aritz"):
    r = c.post(
        "/api/v1/auth/login", json={"username": name, "password": "Long local test password 42!"}
    )
    assert r.status_code == 200
    return {"X-CSRF-Token": r.json()["csrf"]}


def test_bootstrap_is_one_use_and_requires_local_secret(client):
    assert (
        client.post(
            "/api/v1/setup/admin",
            json={
                "username": "aritz",
                "password": "Long local test password 42!",
                "setup_token": "wrong",
            },
        ).status_code
        == 403
    )
    assert setup(client).status_code == 201
    assert setup(client).status_code == 409


def test_authentication_csrf_and_cookie_security(client):
    assert client.get("/api/v1/entities").status_code == 401
    setup(client)
    h = login(client)
    assert client.post("/api/v1/chat", json={"text": "ayuda"}).status_code == 403
    assert client.post("/api/v1/chat", json={"text": "ayuda"}, headers=h).status_code == 200
    assert (
        client.post(
            "/api/v1/chat", json={"text": "ayuda"}, headers={**h, "Origin": "https://evil.invalid"}
        ).status_code
        == 403
    )
    assert "default-src 'self'" in client.get("/").headers["content-security-policy"]


def test_first_plan_is_suggested_but_saved_empty_plan_stays_empty(client):
    setup(client)
    headers = login(client)
    first = client.get("/api/v1/home/plan", headers=headers).json()
    assert first["_suggested"] is True
    empty = {key: value for key, value in first.items() if not key.startswith("_")}
    empty.update({"rooms": [], "placements": [], "fixtures": [], "controls": []})
    assert client.put("/api/v1/home/plan", json=empty, headers=headers).status_code == 200
    saved = client.get("/api/v1/home/plan", headers=headers).json()
    assert saved["_suggested"] is False
    assert saved["rooms"] == []
    assert saved["placements"] == []


def test_enrollment_only_activates_after_permissions_and_token_cannot_replay(client):
    setup(client)
    h = login(client)
    plan = {"rooms": [{"id": "studio", "name": "Estudio", "x": 5, "y": 5}], "placements": []}
    client.put("/api/v1/home/plan", json=plan, headers=h).raise_for_status()
    e = client.post("/api/v1/enrollments", json={}, headers=h).json()
    assert client.get("/api/v1/entities").json() == []
    base = "/api/v1/enrollments/" + e["id"]
    assert client.post(base + "/identify", headers=h).status_code == 200
    assert (
        client.patch(base, json={"name": "Escritorio", "area": "Estudio"}, headers=h).status_code
        == 200
    )
    assert client.put(base + "/policy", json={"risk": 1}, headers=h).status_code == 200
    assert client.post(base + "/test", json={"token": e["token"]}, headers=h).status_code == 200
    assert client.post(base + "/test", json={"token": e["token"]}, headers=h).status_code == 409
    r = client.post(
        "/api/v1/chat", json={"text": "enciende la luz del escritorio"}, headers=h
    ).json()
    assert r["state"] == "APPLIED"
    placements = client.get("/api/v1/home/plan").json()["placements"]
    assert len(placements) == 2 and {p["room_id"] for p in placements} == {"studio"}
    light = next(p["entity_id"] for p in placements if p["entity_id"].startswith("light."))
    endpoint = "/api/v1/lights/batch"
    bad = client.post(
        endpoint,
        json={
            "changes": [{"entity_id": light, "action": "off"}, {"entity_id": light, "action": "on"}]
        },
        headers=h,
    )
    assert bad.status_code >= 400
    reply = client.post(
        endpoint, json={"changes": [{"entity_id": light, "action": "off"}]}, headers=h
    ).json()
    assert reply["state"] == "APPLIED" and reply["results"][0]["device_state"]["on"] is False
    days = client.get("/api/v1/home/activity").json()["days"]
    assert len(days) == 7 and days[-1]["verified"] == days[-1]["total"] == 2
    assert client.get("/api/v1/audit/verify").json()["valid"] is True


def test_login_rate_limit_and_logout_invalidation(client):
    setup(client)
    h = login(client)
    assert client.post("/api/v1/auth/logout", headers=h).status_code == 200
    assert client.get("/api/v1/me").status_code == 401
    for _ in range(5):
        client.post("/api/v1/auth/login", json={"username": "aritz", "password": "wrong"})
    assert (
        client.post(
            "/api/v1/auth/login", json={"username": "aritz", "password": "wrong"}
        ).status_code
        == 429
    )


def test_request_cannot_inject_identity_or_role(client):
    setup(client)
    h = login(client)
    assert (
        client.post(
            "/api/v1/chat", headers=h, json={"text": "ayuda", "role": "admin", "channel": "voice"}
        ).status_code
        == 422
    )


def test_plugin_disable_preserves_existing_timers(client):
    setup(client)
    headers = login(client)
    first = client.post("/api/v1/chat", json={"text": "temporizador de 1 hora"}, headers=headers)
    assert first.json()["state"] == "APPLIED"
    assert (
        client.put(
            "/api/v1/tools/temporizador", json={"enabled": False}, headers=headers
        ).status_code
        == 200
    )
    second = client.post("/api/v1/chat", json={"text": "temporizador de 1 hora"}, headers=headers)
    assert second.json()["state"] == "FAILED"
    assert len(client.get("/api/v1/timers").json()) == 1
    assert (
        client.put(
            "/api/v1/tools/temporizador", json={"enabled": True}, headers=headers
        ).status_code
        == 200
    )


def test_streamed_body_limit_and_invalid_length(client):
    response = client.post("/api/v1/setup/admin", content=iter([b"x" * 9000, b"x" * 9000]))
    assert response.status_code == 413
    response = client.post(
        "/api/v1/setup/admin", content=b"{}", headers={"Content-Length": "invalid"}
    )
    assert response.status_code == 400


def test_timer_plugin_can_be_removed_and_reinstalled_with_pending_timers(client):
    setup(client)
    headers = login(client)
    assert (
        client.post(
            "/api/v1/chat", json={"text": "temporizador de 1 hora"}, headers=headers
        ).json()["state"]
        == "APPLIED"
    )
    route = "/api/v1/tools/temporizador/installation"
    removed = client.put(route, json={"installed": False}, headers=headers)
    assert removed.status_code == 200
    assert removed.json()["installed"] is False
    assert (
        client.post(
            "/api/v1/chat", json={"text": "temporizador de 1 hora"}, headers=headers
        ).json()["state"]
        == "FAILED"
    )
    assert len(client.get("/api/v1/timers").json()) == 1
    assert client.put(route, json={"installed": True}, headers=headers).json()["installed"] is True
    assert (
        client.post(
            "/api/v1/chat", json={"text": "temporizador de 1 hora"}, headers=headers
        ).json()["state"]
        == "APPLIED"
    )
    assert len(client.get("/api/v1/timers").json()) == 2


def test_live_voice_indicator_reaches_the_panel_without_speech_content(client):
    setup(client)
    login(client)
    with client.websocket_connect(
        "/api/v1/ws", headers={"origin": "http://testserver"}
    ) as websocket:

        async def emit():
            client.app.state.engine.emit("voice_local", "voice.state", {"state": "CAPTURING"})

        client.portal.call(emit)
        assert websocket.receive_json() == {"type": "voice.state", "data": {"state": "CAPTURING"}}


def test_voice_silence_has_its_own_message_and_skips_model_loading(client, monkeypatch):
    from heyraspi.voice import capture, service

    model_loads = []

    def silent_microphone(*args, **kwargs):
        for _ in range(4):
            yield bytes(3200)

    monkeypatch.setenv("HEYRASPI_STT_MODEL", "local-test")
    monkeypatch.setattr(capture, "microphone_pcm", silent_microphone)
    monkeypatch.setattr(service, "laptop_devices", lambda: (0, 1))
    monkeypatch.setattr(service, "WhisperSTT", lambda model: model_loads.append(model))
    setup(client)
    headers = login(client)

    with client.websocket_connect("/api/v1/ws", headers={"origin": "http://testserver"}) as ws:
        reply = client.post("/api/v1/voice/listen", json={}, headers=headers)
        states = []
        while len(states) < 3:
            event = ws.receive_json()
            if event.get("type") == "voice.state" and "state" in event.get("data", {}):
                states.append(event["data"]["state"])

    assert states == ["LOADING", "CAPTURING", "MUTED"]

    assert reply.status_code == 200, reply.json()
    assert reply.json()["state"] == "NO_SPEECH"
    assert "No he detectado voz" in reply.json()["text"]
    assert model_loads == []


def test_voice_reports_unavailable_microphone_without_exposing_device_error(client, monkeypatch):
    from sounddevice import PortAudioError

    from heyraspi.voice import capture, service

    def unavailable_microphone(*args, **kwargs):
        raise PortAudioError("ruta privada del controlador", -9999)

    monkeypatch.setenv("HEYRASPI_STT_MODEL", "local-test")
    monkeypatch.setattr(capture, "microphone_pcm", unavailable_microphone)
    monkeypatch.setattr(service, "laptop_devices", lambda: (0, 1))
    setup(client)
    headers = login(client)

    reply = client.post("/api/v1/voice/listen", json={}, headers=headers)

    assert reply.status_code == 503
    assert "No se pudo capturar audio" in reply.json()["detail"]
    assert "ruta privada" not in reply.json()["detail"]


def test_chat_preserves_agent_envelope_and_validates_request_id(client):
    import json

    setup(client)
    headers = login(client)

    class Model:
        async def turn(self, messages, tools):
            return {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "answer1",
                        "type": "function",
                        "function": {
                            "name": "raspi__respond",
                            "arguments": json.dumps({"out": "Soy Raspi, tu asistente local."}),
                        },
                    }
                ],
            }

    client.app.state.engine.model = Model()
    response = client.post(
        "/api/v1/chat",
        json={"text": "¿Quién eres?", "request_id": "test-request-123"},
        headers=headers,
    )
    assert response.status_code == 200
    result = response.json()
    assert result["protocol"] == "raspi.agent.v1" and result["request_id"] == "test-request-123"
    assert result["out"] == result["text"] and result["tools"] == []
    assert (
        client.post(
            "/api/v1/chat", json={"text": "hola", "request_id": "<malformed>"}, headers=headers
        ).status_code
        == 422
    )


def test_quick_timer_uses_the_executor_and_requires_csrf(client):
    setup(client)
    h = login(client)
    assert client.post("/api/v1/timers", json={"seconds": 300}).status_code == 403
    assert client.post("/api/v1/timers", headers=h, json={"seconds": 0}).status_code == 422
    result = client.post("/api/v1/timers", headers=h, json={"seconds": 300})
    assert result.status_code == 200
    assert result.json()["state"] == "APPLIED"
    assert len(client.get("/api/v1/timers").json()) == 1
    assert client.get("/api/v1/audit/verify").json()["valid"]


def test_preparation_can_be_requested_without_opening_voice_capture(client):
    setup(client)
    h = login(client)
    assert client.post("/api/v1/assistant/preparation", json={}).status_code == 403
    assert client.post("/api/v1/assistant/preparation", headers=h, json={}).status_code == 200
    state = client.get("/api/v1/assistant/preparation").json()
    assert state["state"] != "ready"
    assert client.get("/api/v1/system/metrics").json()["voice_state"] == "MUTED"


def test_guides_remain_available_after_documentation_reorganization(client):
    assert client.get("/api/v1/guide/web").status_code == 401
    setup(client)
    login(client)
    for name, expected in (("web", "arrancar.cmd"), ("telegram", "BotFather")):
        response = client.get("/api/v1/guide/" + name)
        assert response.status_code == 200
        assert expected in response.text
    assert client.get("/api/v1/guide/unknown").status_code == 404


def test_invited_account_registers_once_and_edits_own_profile(client):
    setup(client)
    admin = login(client)
    invite = client.post("/api/v1/people/invitations", headers=admin, json={"role": "member"})
    assert invite.status_code == 201
    client.post("/api/v1/auth/logout", headers=admin)
    data = {
        "username": "leire",
        "display_name": "Leire García",
        "password": "un secreto de ejemplo 25",
        "code": invite.json()["code"],
    }
    assert (
        client.post("/api/v1/auth/register", json={**data, "username": "aritz"}).status_code == 409
    )
    assert client.post("/api/v1/auth/register", json={**data, "role": "admin"}).status_code == 422
    signup = client.post("/api/v1/auth/register", json=data)
    assert signup.status_code == 201
    member = {"X-CSRF-Token": signup.json()["csrf"]}
    assert client.get("/api/v1/me").json()["display_name"] == "Leire García"
    assert client.get("/api/v1/me").json()["role"] == "member"
    assert (
        client.post("/api/v1/auth/register", json={**data, "username": "julen"}).status_code == 403
    )
    assert (
        client.post(
            "/api/v1/people/invitations", headers=member, json={"role": "guest"}
        ).status_code
        == 403
    )
    assert (
        client.patch("/api/v1/me", headers=member, json={"display_name": "  Lei  "}).json()[
            "display_name"
        ]
        == "Lei"
    )
    assert client.get("/api/v1/me").json()["username"] == "leire"
    assert client.patch("/api/v1/me", headers=member, json={"display_name": " "}).status_code == 422
    assert client.patch("/api/v1/me", json={"display_name": "Otro"}).status_code == 403


def test_invitation_expires_and_password_change_ends_other_sessions(client):
    setup(client)
    login(client)
    old_cookie = client.cookies["heyraspi_session"]
    h = login(client)
    invite = client.post("/api/v1/people/invitations", headers=h, json={"role": "guest"})
    assert invite.status_code == 201
    client.app.state.store.execute("UPDATE account_invitation SET expires_at=0")
    assert (
        client.post(
            "/api/v1/auth/register",
            json={
                "code": invite.json()["code"],
                "username": "lea",
                "display_name": "Lea",
                "password": "Long local test password 42!",
            },
        ).status_code
        == 403
    )
    password = {
        "current_password": "invalid",
        "new_password": "  Another local test password 64!  ",
    }
    assert client.put("/api/v1/me/password", headers=h, json=password).status_code == 403
    password = {**password, "current_password": "Long local test password 42!"}
    assert client.put("/api/v1/me/password", headers=h, json=password).status_code == 200
    assert client.get("/api/v1/me").status_code == 200
    assert client.app.state.sessions.get(old_cookie) is None
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"username": "aritz", "password": password["current_password"]},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"username": "aritz", "password": password["new_password"].strip()},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login", json={"username": "aritz", "password": password["new_password"]}
        ).status_code
        == 200
    )


def test_house_scan_versions_and_panel_permissions(client):
    base = "/api/v1/home/scan"
    model = base + "/model"
    data = (Path(__file__).parent / "fixtures" / "suelo.glb").read_bytes()
    revision = sha256(data).hexdigest()
    assert client.get(base).status_code == 401
    setup(client)
    admin = login(client)
    assert client.get(base).json() == {"revision": None, "pins": {}}
    assert client.put(model, content=data).status_code == 403
    assert client.put(model, headers=admin, content=data).status_code == 410

    control = {"name": "TV", "kind": "tv", "entity_id": "panel.salon", "url": "http://tv.local/"}
    plan = {
        "rooms": [{"id": "salon", "name": "Salón", "x": 2, "y": 3}],
        "placements": [{"entity_id": "panel.salon", "room_id": "salon"}],
        "controls": [control],
    }
    assert client.put("/api/v1/home/plan", headers=admin, json=plan).status_code == 200
    invalid = {**control, "url": "javascript:void(0)"}
    assert (
        client.put(
            "/api/v1/home/plan", headers=admin, json={**plan, "controls": [invalid]}
        ).status_code
        == 422
    )
    equip = {"entity_id": "fixture.temperatura", "kind": "sensor", "name": "Temperatura"}
    new = {
        **plan,
        "dwelling": "apartment",
        "fixtures": [equip],
        "placements": [*plan["placements"], {"entity_id": equip["entity_id"], "room_id": "salon"}],
    }
    assert client.post("/api/v1/home/plan/preview", headers=admin, json=new).status_code == 200
    assert client.get("/api/v1/home/plan").json()["fixtures"] == []
    assert client.put("/api/v1/home/plan", headers=admin, json=new).status_code == 200
    broken = {**new, "fixtures": [{**equip, "linked_id": "light.missing"}]}
    assert client.put("/api/v1/home/plan", headers=admin, json=broken).status_code == 422
    assert client.get("/api/v1/home/plan").json()["dwelling"] == "apartment"

    invite = client.post("/api/v1/people/invitations", headers=admin, json={"role": "guest"})
    client.post("/api/v1/auth/logout", headers=admin)
    signup = client.post(
        "/api/v1/auth/register",
        json={
            "username": "lector",
            "display_name": "Lector",
            "password": "Una contraseña de prueba 42",
            "code": invite.json()["code"],
        },
    )
    guest = {"X-CSRF-Token": signup.json()["csrf"]}
    assert client.get("/api/v1/home/plan").json()["controls"] == []
    assert client.get(model + "/" + revision).status_code == 404
    assert client.delete(model + "/" + revision, headers=guest).status_code == 403
    assert client.put(model, headers=guest, content=data).status_code == 403
    client.post("/api/v1/auth/logout", headers=guest)
    admin = login(client)
    assert client.get(base).json()["revision"] is None


def test_shared_shopping_list_from_chat_and_panel(client):
    setup(client)
    h = login(client)

    def say(text):
        return client.post("/api/v1/chat", headers=h, json={"text": text}).json()

    added = say("¿Puedes añadir café y manzanas a la lista de la compra?")
    assert added["state"] == "APPLIED", added
    assert client.get("/api/v1/shopping").json()["items"] == ["café", "manzanas"]
    assert client.post("/api/v1/shopping", json={"items": ["  CAFÉ  ", "pan"]}, headers=h).json()[
        "items"
    ] == ["café", "manzanas", "pan"]
    assert "manzanas" in say("¿Qué queda en nuestra lista de compras?")["text"]
    assert client.post("/api/v1/shopping/check", json={"items": ["pan"]}, headers=h).json()[
        "items"
    ] == ["café", "manzanas"]
    assert say("Tacha manzanas de la lista de la compra")["state"] == "APPLIED"
    assert client.get("/api/v1/shopping").json()["items"] == ["café"]
    assert client.post("/api/v1/shopping", json={"items": ["leche"]}).status_code == 403
    assert client.post("/api/v1/shopping", headers=h, json={"items": [" "]}).status_code == 422


def test_saved_light_scene_can_switch_off_without_confirmation_and_keeps_roles(client):
    setup(client)
    admin = login(client)
    node = client.post("/api/v1/enrollments", json={}, headers=admin).json()
    base = "/api/v1/enrollments/" + node["id"]
    client.post(base + "/identify", headers=admin).raise_for_status()
    client.patch(base, json={"name": "Mesilla", "area": "Cuarto"}, headers=admin).raise_for_status()
    client.put(base + "/policy", json={"risk": 2}, headers=admin).raise_for_status()
    client.post(base + "/test", json={"token": node["token"]}, headers=admin).raise_for_status()
    light = next(e for e in client.get("/api/v1/entities").json() if e["class_"] == "light")
    resource = "/api/v1/home/scenes"
    capture = {"name": "Lectura", "lights": [light["entity_id"]]}
    saved = client.post(resource, json=capture, headers=admin)
    assert saved.status_code == 201, saved.text
    item = saved.json()
    assert [item] == client.get(resource).json()
    assert (
        client.post(resource, json={**capture, "name": "LECTURA"}, headers=admin).status_code == 409
    )
    assert (
        client.post(
            resource, json={**capture, "lights": ["light.ausente"]}, headers=admin
        ).status_code
        == 409
    )
    target = resource + "/" + str(item["id"])
    for endpoint, payload in [
        (target + "/apply", {}),
        ("/api/v1/chat", {"text": "Por favor, aplica el ambiente Lectura"}),
    ]:
        reply = client.post(endpoint, headers=admin, json=payload).json()
        assert reply["state"] == "APPLIED", reply
    invite = client.post("/api/v1/people/invitations", headers=admin, json={"role": "guest"}).json()
    client.post("/api/v1/auth/logout", headers=admin)
    guest = client.post(
        "/api/v1/auth/register",
        json={
            "username": "visita",
            "display_name": "Visita",
            "password": "Una contraseña de prueba 42",
            "code": invite["code"],
        },
    ).json()
    h = {"X-CSRF-Token": guest["csrf"]}
    assert client.get(resource).status_code == 403
    assert client.post(target + "/apply", headers=h, json={}).status_code == 403
    assert client.delete(target, headers=h).status_code == 403
    assert (
        client.post("/api/v1/chat", headers=h, json={"text": "Activa el ambiente Lectura"}).json()[
            "state"
        ]
        != "APPLIED"
    )
    client.post("/api/v1/auth/logout", headers=h)
    admin = login(client)
    assert client.delete(target, headers=admin).status_code == 204
    assert client.post(target + "/apply", json={}, headers=admin).status_code == 404


def test_metric_plan_and_retiring_a_module(client):
    setup(client)
    h = login(client)
    resource = "/api/v1/home/plan"
    room = {
        "id": "office",
        "name": "Despacho",
        "x": 0,
        "y": 0,
        "width": 25,
        "height": 30,
        "pieces": [
            {
                "id": "sofa",
                "kind": "sofa",
                "width": 2.2,
                "depth": 0.9,
                "height": 0.8,
                "angle": 35,
                "x": 50,
                "y": 50,
            }
        ],
        "ceiling_m": 2.75,
        "furnished": False,
    }
    plan = {"rooms": [room], "width_m": 24}
    client.put(resource, headers=h, json=plan).raise_for_status()
    client.put(resource + "/view", headers=h, json={"view": "builder"}).raise_for_status()
    first = client.get(resource).json()
    assert first["view"] == "builder"
    assert first["rooms"][0]["pieces"] == [{**room["pieces"][0], "elevation": 0}]
    node = client.post("/api/v1/enrollments", headers=h, json={}).json()
    base = "/api/v1/enrollments/" + node["id"]
    client.post(base + "/identify", headers=h).raise_for_status()
    client.patch(base, headers=h, json={"name": "Mesa", "area": "Despacho"}).raise_for_status()
    client.put(base + "/policy", headers=h, json={"risk": 1}).raise_for_status()
    client.post(base + "/test", headers=h, json={"token": node["token"]}).raise_for_status()
    light = next(e for e in client.get("/api/v1/entities").json() if e["class_"] == "light")
    saved = client.get(resource).json()
    assert len(saved["placements"]) == 2
    scan = "/api/v1/home/scan"
    # Una instalación anterior puede conservar un escaneo al retirar el módulo.
    data = (Path(__file__).parent / "fixtures" / "suelo.glb").read_bytes()
    revision = sha256(data).hexdigest()
    client.app.state.store.execute("INSERT INTO house_scan VALUES(1,?,?,?)", (revision, data, "{}"))
    pin = scan + "/pins/" + light["entity_id"]
    point = {"revision": revision, "point": [1, 0, 2]}
    client.put(pin, headers=h, json=point).raise_for_status()
    scenes = "/api/v1/home/scenes"
    client.post(
        scenes, headers=h, json={"name": "Lectura", "lights": [light["entity_id"]]}
    ).raise_for_status()
    target = "/api/v1/devices/" + light["device_id"]
    assert client.delete(target).status_code == 403
    for _ in range(2):
        assert client.delete(target, headers=h).status_code == 204
    assert client.get("/api/v1/entities").json() == []
    assert client.get(resource).json()["rooms"] == first["rooms"]
    assert client.get(resource).json()["placements"] == []
    assert client.get(scan).json() == {"revision": revision, "pins": {}}
    assert client.get(scenes).json() == []
    assert client.put(resource, headers=h, json=saved).status_code == 422
    assert client.put(pin, headers=h, json=point).status_code == 422


def test_plan_simulators_and_binding_keep_placement(client):
    setup(client)
    headers = login(client)
    base = "/api/v1/home"
    fixtures = [
        {"entity_id": "fixture." + kind, "kind": kind, "name": name, "simulate": True}
        for kind, name in [
            ("light", "Luz mesa"),
            ("sensor", "Temperatura salón"),
            ("cover", "Persiana"),
            ("tv", "Televisor"),
            ("speaker", "Altavoz"),
        ]
    ]
    pins = [{"room_id": "salon", "entity_id": f["entity_id"], "x": 30, "y": 60} for f in fixtures]
    plan = {
        "rooms": [{"id": "salon", "name": "Salón", "x": 2, "y": 2}],
        "fixtures": fixtures,
        "placements": pins,
    }
    client.put(base + "/plan", json=plan, headers=headers).raise_for_status()
    ids = {e["entity_id"] for e in client.get("/api/v1/entities").json()}
    assert ids == {"light.plan_light", "sensor.plan_sensor"}
    result = client.post(
        "/api/v1/entities/light.plan_light/actions", headers=headers, json={"text": "on"}
    ).json()
    assert result["state"] == "APPLIED" and result["simulated"]
    for kind, action, value, field, expected in [
        ("sensor", "temperature", 24.8, "temperature", 24.8),
        ("cover", "position", 42, "position", 42),
        ("tv", "on", None, "on", True),
        ("speaker", "play", None, "playing", True),
        ("speaker", "volume", 71, "volume", 71),
    ]:
        result = client.post(
            f"{base}/simulation/fixture.{kind}",
            headers=headers,
            json={"action": action, "value": value},
        )
        result.raise_for_status()
        assert result.json()[field] == expected
    assert client.get(base + "/simulation").json()["fixture.light"]["on"] is True
    cover = base + "/fixtures/fixture.cover/binding"
    client.put(
        cover, headers=headers, json={"mode": "panel", "target": "http://blind.local"}
    ).raise_for_status()
    assert "fixture.cover" not in client.get(base + "/simulation").json()
    assert (
        client.post(
            base + "/simulation/fixture.cover",
            headers=headers,
            json={"action": "position", "value": 0},
        ).status_code
        == 409
    )
    client.put(cover, headers=headers, json={"mode": "simulation"}).raise_for_status()
    assert client.get(base + "/simulation").json()["fixture.cover"]["position"] == 42
    after = client.get(base + "/plan").json()
    assert after["placements"] == pins
    assert (
        client.put(
            cover, headers=headers, json={"mode": "module", "target": "light.missing"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            base + "/simulation/fixture.light", headers=headers, json={"action": "off"}
        ).status_code
        == 422
    )

    node = client.post("/api/v1/enrollments", headers=headers, json={}).json()
    enrollment = "/api/v1/enrollments/" + node["id"]
    client.post(enrollment + "/identify", headers=headers).raise_for_status()
    client.patch(
        enrollment, headers=headers, json={"name": "Módulo uno", "area": "Salón"}
    ).raise_for_status()
    client.put(enrollment + "/policy", headers=headers, json={"risk": 1}).raise_for_status()
    client.post(
        enrollment + "/test", headers=headers, json={"token": node["token"]}
    ).raise_for_status()
    module = next(
        e["entity_id"]
        for e in client.get("/api/v1/entities").json()
        if e["class_"] == "light" and not e.get("fixture_id")
    )
    light_binding = base + "/fixtures/fixture.light/binding"
    client.put(
        light_binding, headers=headers, json={"mode": "module", "target": module}
    ).raise_for_status()
    bound = client.get(base + "/plan").json()
    assert pins[0] in bound["placements"]
    assert module not in {p["entity_id"] for p in bound["placements"]}
    assert "fixture.light" not in client.get(base + "/simulation").json()
    entities = client.get("/api/v1/entities").json()
    assert not any(e["entity_id"] == "light.plan_light" for e in entities)
    from heyraspi.core.router import matching_entities

    found = matching_entities(
        "enciende la luz mesa", {e["entity_id"]: e for e in entities}, "light", require_mention=True
    )
    assert [e["entity_id"] for e in found] == [module]
    client.put(light_binding, headers=headers, json={"mode": "simulation"}).raise_for_status()
    assert client.get(base + "/simulation").json()["fixture.light"]["on"] is True


def test_monitor_reports_samples_and_groups_recorded_commands(client):
    from datetime import UTC, datetime, timedelta

    setup(client)
    login(client)
    store = client.app.state.store
    current = datetime.now(UTC)
    for idx, (state, stamp) in enumerate(
        [
            ("APPLIED", current),
            ("FAILED", current),
            ("CANCELLED", current),
            ("APPLIED", current - timedelta(hours=8)),
        ]
    ):
        store.execute(
            "INSERT INTO command(cmd_id,request_id,state,created_at) VALUES(?,?,?,?)",
            (str(idx), str(idx), state, stamp.isoformat()),
        )
    for hours, applied in [(6, 1), (24, 2)]:
        buckets = client.get(f"/api/v1/system/commands?hours={hours}").json()["hours"]
        assert len(buckets) == hours
        assert all(b["ts"] - a["ts"] == 3600 for a, b in zip(buckets, buckets[1:], strict=False))
        assert sum(b["applied"] for b in buckets) == applied
        assert sum(b["issues"] for b in buckets) == 1
        assert sum(b["other"] for b in buckets) == 1
    assert client.get("/api/v1/system/commands?hours=7").status_code == 422
    report = client.get("/api/v1/system/monitor").json()
    assert report["samples"][-1]["ts"] > 0
    assert report["disk"]["total"] >= report["disk"]["free"]
    for mode, secs in [("manual", 2.5), ("ambient", 4), ("manual", 0)]:
        store.audit(
            "aritz", "web", "voice.completed", {"mode": mode, "duration_s": secs, "private": "omit"}
        )
    turns = client.get("/api/v1/system/voice-timings").json()["turns"]
    assert [t["seconds"] for t in turns] == [2.5, 0]
    assert all(set(t) == {"ts", "seconds"} for t in turns)


def test_panel_accounts_and_notes_keep_personal_scope(client):
    setup(client)
    h = login(client)
    for name, role in [("member1", "member"), ("visitor", "guest")]:
        client.post(
            "/api/v1/people",
            json={"username": name, "role": role, "password": "Long local test password 42!"},
            headers=h,
        ).raise_for_status()
    people = client.get("/api/v1/people").json()
    assert {p["username"] for p in people} >= {"aritz", "member1", "visitor"}
    assert all(set(p) == {"username", "display_name", "role"} for p in people)
    assert (
        client.post(
            "/api/v1/memory", json={"text": "Me gusta leer en el salón."}, headers=h
        ).json()["state"]
        == "APPLIED"
    )
    client.post("/api/v1/auth/logout", headers=h).raise_for_status()
    member = login(client, "member1")
    assert client.get("/api/v1/memory").json() == []
    assert (
        client.post(
            "/api/v1/memory", json={"text": "Prefiero el despacho."}, headers=member
        ).json()["state"]
        == "APPLIED"
    )
    assert len(client.get("/api/v1/memory").json()) == 1
    for route in ["people", "system/commands", "system/voice-timings", "system/monitor"]:
        assert client.get("/api/v1/" + route).status_code == 403
    client.post("/api/v1/auth/logout", headers=member).raise_for_status()
    guest = login(client, "visitor")
    assert client.post("/api/v1/memory", json={"text": "Mi nota"}, headers=guest).status_code == 403


def test_cpu_sampler_requires_two_recent_readings(tmp_path, monkeypatch):
    from heyraspi.web import system_monitor as monitor

    ticks = iter([0.0, 5.0, 100.0])
    readings = iter([(100, 50), (200, 70), (500, 90)])
    monkeypatch.setattr(monitor.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(monitor, "cpu_times", lambda: next(readings))
    monkeypatch.setattr(monitor, "memory_bytes", lambda: None)
    host = monitor.HostMonitor(tmp_path)
    assert host.snapshot()["cpu_percent"] is None
    assert host.snapshot()["cpu_percent"] == 80.0
    sample = host.snapshot()
    assert sample["cpu_percent"] is None and sample["ram_used_mb"] is None


def test_remove_unplaced_fixture_and_cleanup_placed_light(client):
    import json

    setup(client)
    admin = login(client)
    base = "/api/v1/home"
    fixtures = [
        {"entity_id": "fixture." + kind, "kind": kind, "name": name, "simulate": True}
        for kind, name in [("tv", "Televisor Aritz"), ("light", "Entrada"), ("sensor", "Sonda")]
    ]
    plan = {
        "rooms": [{"id": "entrada", "name": "Entrada", "x": 5, "y": 5}],
        "fixtures": fixtures,
        "placements": [{"room_id": "entrada", "entity_id": "fixture.light", "x": 40, "y": 40}],
    }
    client.put(base + "/plan", json=plan, headers=admin).raise_for_status()
    client.post(
        base + "/simulation/fixture.tv", json={"action": "on"}, headers=admin
    ).raise_for_status()
    delete = base + "/fixtures/fixture."
    assert client.delete(delete + "tv").status_code == 403
    client.post(
        "/api/v1/people",
        json={"username": "member1", "role": "member", "password": "Long local test password 42!"},
        headers=admin,
    ).raise_for_status()
    client.post("/api/v1/auth/logout", headers=admin).raise_for_status()
    member = login(client, "member1")
    assert client.delete(delete + "tv", headers=member).status_code == 403
    client.post("/api/v1/auth/logout", headers=member).raise_for_status()
    admin = login(client)
    assert client.delete(delete + "tv", headers=admin).status_code == 204
    assert client.delete(delete + "tv", headers=admin).status_code == 204
    store = client.app.state.store
    assert not store.rows("SELECT 1 FROM plan_simulation WHERE fixture='fixture.tv'")
    for scene, ids in [
        ("lectura", ["light.plan_light", "light.other"]),
        ("entrada", ["light.plan_light"]),
    ]:
        store.execute(
            "INSERT INTO light_scene(key,name,changes) VALUES(?,?,?)",
            (scene, scene, json.dumps([{"entity_id": i, "action": "on"} for i in ids])),
        )
    assert client.delete(delete + "light", headers=admin).status_code == 204
    saved = client.get(base + "/plan").json()
    assert [f["entity_id"] for f in saved["fixtures"]] == ["fixture.sensor"]
    assert saved["placements"] == [] and saved["rooms"][0]["name"] == "Entrada"
    assert set(client.get(base + "/simulation").json()) == {"fixture.sensor"}
    scenes = store.rows("SELECT key,changes FROM light_scene")
    assert len(scenes) == 1 and json.loads(scenes[0]["changes"]) == [
        {"entity_id": "light.other", "action": "on"}
    ]


def test_browser_audio_does_not_open_physical_audio(client, monkeypatch):
    setup(client)
    headers = login(client)
    voice = client.app.state.voice
    calls = []

    async def transcribe(audio, *, container, max_seconds):
        calls.append((audio, container, max_seconds))
        return "Enciende la luz del salón."

    async def synthesize(text):
        calls.append(text)
        return b"RIFF-test"

    async def forbidden(*args, **kwargs):
        pytest.fail("Browser audio must not open the physical microphone or speaker")

    monkeypatch.setattr(voice, "transcribe_note", transcribe)
    monkeypatch.setattr(voice, "browser_speech", synthesize)
    monkeypatch.setattr(voice, "listen", forbidden)
    monkeypatch.setattr(voice, "notify", forbidden)
    voice.privacy_enabled = True
    client.post("/api/v1/voice/mute", headers=headers, json={"muted": True}).raise_for_status()
    assert voice.privacy_muted
    endpoint = "/api/v1/voice/browser/transcribe"
    assert client.post(endpoint, content=b"audio", headers={"Content-Type": "audio/webm"}).status_code == 403
    assert client.post(endpoint, content=b"audio", headers={**headers, "Content-Type": "application/json"}).status_code == 415
    assert client.post(endpoint, content=b"", headers={**headers, "Content-Type": "audio/webm"}).status_code == 422
    response = client.post(endpoint, content=b"audio", headers={**headers, "Content-Type": "audio/webm;codecs=opus"})
    assert response.status_code == 200
    assert response.json() == {"transcript": "Enciende la luz del salón."}
    assert calls == [(b"audio", "webm", 60)]
    assert client.post(endpoint, content=b"x" * 1_000_001, headers={**headers, "Content-Type": "audio/webm"}).status_code == 413
    reply = client.post("/api/v1/voice/browser/speak", json={"text": "Hola"}, headers=headers)
    assert reply.status_code == 200 and reply.headers["content-type"] == "audio/wav"
    assert reply.content == b"RIFF-test" and calls[-1] == "Hola"
    assert "microphone=(self)" in client.get("/").headers["permissions-policy"]



def test_https_house_sessions_host_origin_csrf_and_wss(tmp_path, monkeypatch):
    from starlette.websockets import WebSocketDisconnect

    monkeypatch.setenv("HEYRASPI_WEB_TLS_REQUIRED", "1")
    monkeypatch.setenv("HEYRASPI_WEB_ALLOWED_HOSTS", "grupo05.local,192.168.1.50")
    origin = "https://grupo05.local:8765"
    app = create_app(tmp_path / "houses" / "fisica", bootstrap_token="test-bootstrap")
    with TestClient(app, base_url=origin) as client:
        assert client.get("/api/v1/setup", headers={"Host": "evil.invalid"}).status_code == 400
        assert client.post("http://grupo05.local:8765/api/v1/setup/admin", json={
            "username": "aritz", "password": "Long local test password 42!", "setup_token": "test-bootstrap",
        }).status_code == 400
        assert setup(client).status_code == 201
        response = client.post("/api/v1/auth/login", json={"username": "aritz", "password": "Long local test password 42!"})
        assert response.status_code == 200
        cookie = response.headers["set-cookie"]
        assert "heyraspi_session_fisica=" in cookie
        assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
        headers = {"X-CSRF-Token": response.json()["csrf"], "Origin": origin}
        assert client.get("/api/v1/me").status_code == 200
        assert client.post("/api/v1/chat", json={"text": "ayuda"}).status_code == 403
        assert client.post("/api/v1/chat", json={"text": "ayuda"}, headers={**headers, "Origin": "https://evil.invalid"}).status_code == 403
        assert client.post("/api/v1/chat", json={"text": "ayuda"}, headers=headers).status_code == 200
        assert "microphone=(self)" in client.get("/").headers["permissions-policy"]
        csp = client.get("/").headers["content-security-policy"]
        assert "'wasm-unsafe-eval'" not in csp
        assert "'unsafe-eval'" not in csp
        assert "worker-src 'self' blob:" in csp
        # Explicit Cookie because some TestClient versions do not attach Secure
        # cookies to their internally constructed websocket request.
        auth_cookie = "heyraspi_session_fisica=" + client.cookies.get("heyraspi_session_fisica")
        with client.websocket_connect("wss://grupo05.local:8765/api/v1/ws", headers={"Origin": origin, "Cookie": auth_cookie}):
            pass
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("wss://grupo05.local:8765/api/v1/ws", headers={"Origin": "https://evil.invalid", "Cookie": auth_cookie}):
                pass
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("ws://grupo05.local:8765/api/v1/ws", headers={"Origin": "http://grupo05.local:8765", "Cookie": auth_cookie}):
                pass
        assert client.post("/api/v1/auth/logout", json={}, headers=headers).status_code == 200
        assert client.get("/api/v1/me").status_code == 401
    personal = create_app(tmp_path / "houses" / "personal", bootstrap_token="test-bootstrap")
    with TestClient(personal, base_url="https://grupo05.local:8766") as client:
        assert setup(client).status_code == 201
        response = client.post("/api/v1/auth/login", json={"username": "aritz", "password": "Long local test password 42!"})
        assert "heyraspi_session_personal=" in response.headers["set-cookie"]
        assert client.get("/api/v1/me").status_code == 200


def test_link_real_replaces_only_the_selected_simulator_and_preserves_its_position(client):
    setup(client)
    headers = login(client)
    store = client.app.state.store
    from heyraspi.memory.store import canonical, now

    for node, adapter in (("virtual", "simulated"), ("hardware", "mqtt_physical")):
        store.execute(
            "INSERT INTO device VALUES(?,?,?,?,?,?)", (node, adapter, node, "Salón", now(), None)
        )
        for kind in ("light", "sensor"):
            store.execute(
                "INSERT INTO entity VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    f"{kind}.{node}",
                    node,
                    kind,
                    node,
                    "Salón",
                    canonical(["on_off"]),
                    "{}",
                    None,
                    None,
                ),
            )
    client.app.state.engine.gateway.add_node("virtual", "Módulo", "Salón")
    pin = {"entity_id": "light.virtual", "room_id": "salon", "x": 20, "y": 45}
    plan = {"rooms": [{"id": "salon", "name": "Salón", "x": 2, "y": 2}], "placements": [pin]}
    client.put("/api/v1/home/plan", headers=headers, json=plan).raise_for_status()
    scene = client.post(
        "/api/v1/home/scenes", headers=headers, json={"name": "Ensayo", "lights": ["light.virtual"]}
    )
    scene.raise_for_status()
    path = "/api/v1/devices/light.virtual/link-real"
    assert client.post(path, headers=headers, json={"target": "sensor.hardware"}).status_code == 422
    assert client.post(path, headers=headers, json={"target": "light.virtual"}).status_code == 422
    response = client.post(path, headers=headers, json={"target": "light.hardware"})
    response.raise_for_status()
    fixture = response.json()
    assert fixture["linked_id"] == "light.hardware"
    plan = client.get("/api/v1/home/plan").json()
    assert plan["placements"] == [{**pin, "entity_id": fixture["entity_id"]}]
    entities = {e["entity_id"] for e in client.get("/api/v1/entities").json()}
    assert "light.virtual" not in entities
    assert "sensor.virtual" in entities
    scenes = client.get("/api/v1/home/scenes").json()
    assert scenes[0]["changes"] == [{"entity_id": "light.hardware", "action": "off"}]
    assert client.post(path, headers=headers, json={"target": "light.hardware"}).json() == fixture

def test_enabling_physical_microphone_from_panel_starts_continuous_listening(client, monkeypatch):
    import asyncio

    setup(client)
    headers = login(client)
    voice = client.app.state.voice
    voice.privacy_enabled = True
    voice.set_privacy_mute(True)
    observed = []
    voice.privacy_observers.append(lambda muted: observed.append((muted, voice.continuous)))

    installed = True
    original_is_file = Path.is_file

    def is_file(path):
        if path.as_posix().endswith("faster-whisper-base/model.bin"):
            return installed
        return original_is_file(path)

    async def simulated_listener(_path):
        while voice.continuous:
            await asyncio.sleep(0.01)

    monkeypatch.setattr(Path, "is_file", is_file)
    monkeypatch.setattr(voice, "_continuous", simulated_listener)

    route = "/api/v1/voice/mute"
    enabled = client.post(route, headers=headers, json={"muted": False}).json()
    assert enabled["muted"] is False
    assert enabled["continuous"] is True
    assert observed[-1] == (False, True)

    disabled = client.post(route, headers=headers, json={"muted": True}).json()
    assert disabled["muted"] is True and disabled["continuous"] is False
    assert observed[-1] == (True, False)

    installed = False
    failure = client.post(route, headers=headers, json={"muted": False})
    assert failure.status_code == 503
    assert voice.privacy_muted and not voice.continuous
