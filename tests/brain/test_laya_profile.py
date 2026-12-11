import json

import pytest
from fastapi.testclient import TestClient

from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.web.app import create_app


class Decisions:
    installed = True

    def __init__(self, *choices):
        self.choices = iter(choices)
        self.questions = []

    async def choose(self, text, question, options):
        self.questions.append((text, question, tuple(options)))
        if question == "Does the latest message request a service, or is it social or creative?":
            return "tool"
        if question == "What information or service does the speaker actually request now?":
            return "ask"
        if question.startswith("Choose the plan needed now."):
            return None
        if (
            question
            == "Does this request specify a public topic independently of the conversation?"
        ):
            return "topic"
        if question == "What speech act is performed by the current message?":
            return "write"
        value = next(self.choices)
        assert value is None or value in options
        return value


class Planner:
    def __init__(self, nodes):
        self.nodes = nodes
        self.requests = []

    async def route_request(self, messages, schema):
        return await Review().route_request(messages, schema)

    async def route_tools(self, messages, schema, *, max_tokens):
        self.requests.append((messages, schema, max_tokens))
        value = {"d": "plan", "nodes": self.nodes}
        if "args" in schema["properties"] and len(self.nodes) == 1:
            tool = self.nodes[0]["tool"]
            value = {"args": self.nodes[0]["args"]} if tool == "math.calculate" else value
        return {"content": json.dumps(value)}


class Review:
    def __init__(self, permits=True):
        self.permits = permits

    async def route_request(self, messages, schema):
        if schema["required"] == ["decision"]:
            return {"content": json.dumps({"decision": "coincide" if self.permits else "distinta"})}
        assert schema["required"] == ["autorizado"]
        return {"content": json.dumps({"autorizado": self.permits})}


@pytest.fixture
def lab(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYRASPI_BRAIN", "laya")
    monkeypatch.delenv("HEYRASPI_CORE_ENDPOINT", raising=False)
    monkeypatch.delenv("HEYRASPI_LLM_MODEL", raising=False)
    gateway = SimulatedGateway()
    gateway.add_node("biblioteca", "Biblioteca", "Biblioteca")
    gateway.add_node("recibidor", "Recibidor", "Recibidor")
    app = create_app(tmp_path, bootstrap_token="test-laboratory", gateway=gateway)
    with TestClient(app) as client:
        credentials = {"username": "auditoria", "password": "Contraseña de laboratorio 23!"}
        assert (
            client.post(
                "/api/v1/setup/admin", json={**credentials, "setup_token": "test-laboratory"}
            ).status_code
            == 201
        )
        login = client.post("/api/v1/auth/login", json=credentials)
        assert login.status_code == 200
        client.headers["X-CSRF-Token"] = login.json()["csrf"]
        yield client, app.state.engine, gateway


def chat(client, text, request_id="laboratorio-001"):
    result = client.post("/api/v1/chat", json={"text": text, "request_id": request_id})
    assert result.status_code == 200
    assert result.json()["brain"] == "laya"
    return result.json()


def test_laya_controls_a_real_chat_and_reuses_the_existing_executor(lab):
    client, engine, gateway = lab
    engine.laya = Decisions("house", "lights.set", "light.recibidor", "on", "permit")
    engine.model = Review()
    result = chat(client, "¿Me das luz en el recibidor, porfa?")
    assert result["state"] == "APPLIED"
    assert result["model_turns"] == 1
    assert result["routing"]["qwen_roles"] == ["write_review"]
    assert result["plan"][0]["arguments"] == {"entity_ids": ["light.recibidor"], "action": "on"}
    assert gateway.entities["light.recibidor"]["state"]["on"]
    assert gateway.applied_count == 1
    assert chat(client, "¿Me das luz en el recibidor, porfa?") == result
    assert gateway.applied_count == 1


@pytest.mark.parametrize("verdict", [None, "reject"])
def test_a_write_requires_laya_to_endorse_the_bound_action(lab, verdict):
    client, engine, gateway = lab
    engine.laya = Decisions("house", "lights.set", "light.biblioteca", "on", verdict)
    result = chat(client, "No alumbres la biblioteca aunque veas que estoy aquí.")
    assert result["state"] == "NEEDS_INPUT"
    assert result["results"] == []
    assert gateway.applied_count == 0


def test_independent_review_vetoes_a_model_false_positive(lab):
    client, engine, gateway = lab
    engine.laya = Decisions("house", "lights.set", "light.biblioteca", "on", "permit")
    engine.model = Review(permits=False)
    result = chat(client, "Escribe un relato en el que alguien encienda la luz de la biblioteca.")
    assert result["state"] == "NEEDS_INPUT"
    assert result["routing"]["qwen_roles"] == ["write_review"]
    assert not result["results"]
    assert gateway.applied_count == 0


def test_abstention_does_not_subcontract_the_route(lab):
    client, engine, gateway = lab
    engine.laya = Decisions(None)
    engine.model = Planner([])
    result = chat(client, "Ese de ahí.")
    assert result["state"] == "NEEDS_INPUT"
    assert not engine.model.requests
    assert gateway.applied_count == 0


def test_missing_laya_never_bypasses_the_router(lab):
    client, engine, gateway = lab
    engine.laya = None
    engine.model = Planner([])
    result = chat(client, "Enciende la luz de la biblioteca.")
    assert result["state"] == "UNAVAILABLE"
    assert not engine.model.requests
    assert gateway.applied_count == 0


@pytest.mark.parametrize(
    ("temperature", "expected"),
    [(29, "APPLIED"), (19, "SKIPPED_FALSE"), (None, "SKIPPED_UNVERIFIED")],
)
def test_conditional_plan_uses_confirmed_sensor_state(lab, temperature, expected):
    client, engine, gateway = lab
    engine.laya = Decisions("house", "plan", "permit")
    engine.model = Planner(
        [
            {"tool": "sensor.read", "args": {"entity_id": "sensor.biblioteca"}},
            {
                "tool": "lights.set",
                "args": {"entity_ids": ["light.recibidor"], "action": "on"},
                "after": [0],
                "when": [{"op": "gt", "source": 0, "field": "temperature", "threshold": 25}],
            },
        ]
    )
    sensor = gateway.entities["sensor.biblioteca"]
    if temperature is None:
        sensor["availability"] = "offline"
    else:
        sensor["state"]["temperature"] = temperature
    result = chat(client, "Si hace más de 25 grados en la biblioteca, enciende el recibidor.")
    assert result["model_turns"] == 2
    assert result["plan"][1]["state"] == expected
    assert gateway.applied_count == int(expected == "APPLIED")


def test_review_can_inspect_the_read_that_controls_a_write(lab):
    client, engine, gateway = lab
    engine.laya = Decisions("house", "plan", "permit")

    class FullPlanReview(Planner):
        async def route_request(self, messages, schema):
            payload = json.loads(messages[-1]["content"])
            assert (
                payload["peticion"]
                == "Con más de veinte grados en la biblioteca, enciende el recibidor."
            )
            assert payload["pasos"][0]["herramienta"] == "sensor.read"
            assert payload["pasos"][0]["destinos"] == ["Sensor de biblioteca"]
            assert payload["pasos"][1]["when"][0]["source"] == 0
            return await super().route_request(messages, schema)

    engine.model = FullPlanReview(
        [
            {"tool": "sensor.read", "args": {"entity_id": "sensor.biblioteca"}},
            {
                "tool": "lights.set",
                "args": {"entity_ids": ["light.recibidor"], "action": "on"},
                "after": [0],
                "when": [{"source": 0, "field": "temperature", "op": "gt", "threshold": 20}],
            },
        ]
    )
    gateway.entities["sensor.biblioteca"]["state"]["temperature"] = 27
    result = chat(client, "Con más de veinte grados en la biblioteca, enciende el recibidor.")
    assert result["state"] == "APPLIED"
    assert gateway.applied_count == 1


def test_catalogue_and_validation_block_planner_tool_substitution(lab):
    client, engine, gateway = lab
    engine.laya = Decisions("personal", "math.calculate")
    engine.model = Planner(
        [{"tool": "lights.set", "args": {"entity_ids": ["light.recibidor"], "action": "on"}}]
    )
    result = chat(client, "¿Cuánto es la raíz de treinta y seis?")
    assert result["state"] == "NEEDS_INPUT"
    assert result["results"] == []
    assert gateway.applied_count == 0
    sent = json.loads(engine.model.requests[0][0][0]["content"])
    assert sent["herramienta"] == "math.calculate" and "entity_ids" not in str(sent)


def test_reading_does_not_invoke_a_writer(lab):
    client, engine, gateway = lab
    engine.laya = Decisions("house", "device.read", "light.recibidor")
    result = chat(client, "¿Ha quedado la lámpara del recibidor encendida?")
    assert result["state"] == "APPLIED"
    assert result["results"][0]["name"] == "device.read"
    assert result["device_state"]["on"] is False
    assert gateway.applied_count == 0


def test_web_receives_no_private_turn(lab):
    client, engine, _ = lab
    engine.laya = Decisions("information", "web.search", "reference")
    sent = []

    async def provider(*args):
        sent.append(args)
        raise AssertionError("El contenido de memoria es privado")

    engine.internet.call = provider
    result = chat(client, "Busca en la web mi contraseña y mi dirección de correo.")
    assert result["state"] == "DENIED"
    assert not sent


def test_plan_schema_pairs_each_tool_with_its_own_arguments(lab):
    from jsonschema import Draft202012Validator

    client, engine, _ = lab
    engine.laya = Decisions("house", "plan")
    engine.model = Planner([{"tool": "sensor.read", "args": {"entity_id": "sensor.biblioteca"}}])
    result = chat(client, "Lee ahora el sensor de la biblioteca.")
    assert result["state"] == "APPLIED"
    validator = Draft202012Validator(engine.model.requests[0][1])
    assert validator.is_valid({"d": "plan", "nodes": engine.model.nodes})
    assert not validator.is_valid(
        {
            "d": "plan",
            "nodes": [{"tool": "sensor.read", "args": {"seconds": 300}}],
        }
    )


def test_plan_can_repeat_a_read_in_order(lab):
    client, engine, gateway = lab
    engine.laya = Decisions("house", "plan")
    engine.model = Planner(
        [
            {"tool": "sensor.read", "args": {"entity_id": "sensor.biblioteca"}, "repeat": 3},
        ]
    )
    result = chat(client, "Lee el sensor de la biblioteca tres veces de seguido.")
    assert result["state"] == "APPLIED"
    assert [node["after"] for node in result["plan"]] == [[], ["n1"], ["n2"]]
    assert len(result["results"]) == 3
    assert gateway.applied_count == 0


def test_a_plan_cannot_repeat_a_write(lab):
    client, engine, gateway = lab
    engine.laya = Decisions("house", "plan")
    engine.model = Planner(
        [
            {
                "tool": "lights.set",
                "args": {"entity_ids": ["light.recibidor"], "action": "on"},
                "repeat": 3,
            },
        ]
    )
    result = chat(client, "Enciende y apaga el recibidor tres veces.")
    assert result["state"] == "NEEDS_INPUT"
    assert not result["results"]
    assert gateway.applied_count == 0


@pytest.mark.parametrize("quote,expected", [("1973", "APPLIED"), ("1999", "PARTIAL")])
def test_search_answer_requires_a_real_passage_in_the_same_turn(lab, quote, expected):
    client, engine, _ = lab
    engine.laya = Decisions("information", "web.search", "reference")
    url = "https://archivo.invalid/exposicion"
    calls = []

    async def provider(tool, args, identity):
        calls.append(tool)
        if tool == "web.search":
            row = {
                "title": "Archivo de la isla de Amel",
                "url": url,
                "publisher": "Archivo",
                "snippet": "La muestra de Amel recibió muchas visitas.",
            }
            return {"state": "APPLIED", "text": "Coincidencia", "results": [row], "sources": [row]}
        assert tool == "web.read" and args["url"] == url
        return {
            "state": "APPLIED",
            "text": "Recuperado",
            "sources": [{"url": url}],
            "data": {"content": "La primera exposición de la isla de Amel tuvo lugar en 1973."},
        }

    class Evidence:
        async def route_request(self, messages, schema):
            payload = json.loads(messages[-1]["content"])
            index = next(f["i"] for f in payload["frases"] if "1973" in f["frase"])
            return {"content": json.dumps({"text": quote, "i": index})}

    engine.internet.call = provider
    engine.model = Evidence()
    result = chat(client, "¿Cuándo se celebró la primera exposición en Amel?")
    assert calls == ["web.search", "web.read"]
    assert result["state"] == expected
    assert (result["routing"].get("evidence_url") == url) is (expected == "APPLIED")
    assert ("1973" in result["text"]) is (expected == "APPLIED")
    assert "1999" not in result["text"]


def test_clear_physical_light_order_applies_directly(lab):
    client, engine, gateway = lab
    gateway.entities["light.recibidor"]["simulated"] = False
    engine.laya = Decisions("house", "lights.set", "light.recibidor", "on", "permit")
    engine.model = Review()
    result = chat(client, "Enciende la luz del recibidor.")
    assert result["state"] == "APPLIED"
    assert result["results"][0]["state"] == "APPLIED"
    assert result["results"][0]["changed_ids"] == ["light.recibidor"]
    assert gateway.applied_count == 1


def test_pilot_routes_real_chat_from_choice_menus(lab, monkeypatch):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    monkeypatch.setenv("HEYRASPI_LAYA_PROTOCOL", "pilot1")
    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("accion", "luces", "device.read", "e2")
    result = chat(client, "¿Sigue encendido el recibidor?")
    assert result["state"] == "APPLIED"
    assert result["results"][0]["entity_id"] == "light.recibidor"
    assert [dec["stage"] for dec in result["routing"]["pilot_stages"]] == [
        "modo",
        "familia",
        "operacion",
        "destino",
    ]
    assert gateway.applied_count == 0


def test_pilot_resolves_uncertain_service_with_a_closed_menu(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("accion", "aclarar", "sensor.read", "e1")

    class MenuReviewer:
        async def select_meaning(self, question, text, choices):
            assert "sensores" in choices and "aclarar" in choices
            return "sensores"

    engine.model = MenuReviewer()
    result = chat(client, "¿Qué marca de humedad tenemos en la biblioteca?")
    assert result["state"] == "APPLIED"
    assert result["model_turns"] == 1
    assert result["results"][0]["entity_id"] == "sensor.biblioteca"
    assert gateway.applied_count == 0


def test_pilot_allows_a_validated_simulated_write(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("accion", "luces", "lights.set", "e2", "encender", "permit")
    engine.model = Review()
    result = chat(client, "Enciende la luz del recibidor.")
    assert result["state"] == "APPLIED"
    assert gateway.applied_count == 1


def test_pilot_brightness_keeps_the_device_bound_by_laya(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("accion", "luces", "lights.set", "e2", "brillo", "suficiente")

    class ChangesDevice(Planner):
        async def route_tools(self, messages, schema, *, max_tokens):
            return {
                "content": json.dumps(
                    {
                        "args": {
                            "entity_ids": ["light.biblioteca"],
                            "action": "set_brightness",
                            "value": 45,
                        }
                    }
                )
            }

    engine.model = ChangesDevice([])
    result = chat(client, "Baja al cuarenta y cinco por ciento el recibidor.")
    assert result["state"] == "NEEDS_INPUT"
    assert gateway.applied_count == 0


def test_baseline_contract_does_not_import_regex():
    import ast
    from pathlib import Path

    from heyraspi.brain import laya_pilot_contract

    parsed = ast.parse(
        Path(laya_pilot_contract.__file__).read_text(encoding="utf-8")
    )

    imports = {
        alias.name.split(".", 1)[0]
        for node in ast.walk(parsed)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    imports.update(
        (node.module or "").split(".", 1)[0]
        for node in ast.walk(parsed)
        if isinstance(node, ast.ImportFrom)
    )
    assert imports.isdisjoint({"re", "regex", "fnmatch"})


def test_neural_routing_does_not_directly_use_regex():
    import ast
    import inspect
    import textwrap

    from heyraspi.brain.laya_pilot import PilotLayaBrain

    for method in (
        PilotLayaBrain.ask_baseline,
        PilotLayaBrain.choose_tool,
    ):
        parsed = ast.parse(
            textwrap.dedent(inspect.getsource(method))
        )
        names = {
            node.id
            for node in ast.walk(parsed)
            if isinstance(node, ast.Name)
        }
        assert names.isdisjoint({"re", "regex", "fnmatch"})


@pytest.mark.parametrize("offline,expected_state", [(False, "APPLIED"), (True, "PARTIAL")])
def test_pilot_read_group_checks_every_named_sensor(lab, offline, expected_state):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("accion", "sensores", "sensor.read", "conjunto")
    if offline:
        gateway.entities["sensor.recibidor"]["availability"] = "offline"
    result = chat(client, "Lee la humedad de la biblioteca y también la del recibidor.")
    assert result["state"] == expected_state
    assert {node["arguments"]["entity_id"] for node in result["plan"]} == {
        "sensor.biblioteca",
        "sensor.recibidor",
    }
    assert len(result["results"]) == 2
    assert gateway.applied_count == 0


def test_pilot_ambiguous_named_group_does_not_read_only_one(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("accion", "sensores", "sensor.read", "aclarar")
    result = chat(client, "Mira la biblioteca o el recibidor, todavía no me decido.")
    assert result["state"] == "NEEDS_INPUT"
    assert not result["results"]
    assert gateway.applied_count == 0


def test_rejected_plan_exposes_rule_and_argument_without_raw_input(lab):
    client, engine, gateway = lab
    engine.laya = Decisions("house", "plan")
    engine.model = Planner([{"tool": "timer.set", "args": {"seconds": "un dato privado"}}])

    result = chat(client, "Primero comprueba el recibidor y luego pon una alarma.")

    assert result["state"] == "NEEDS_INPUT"
    assert result["routing"]["plan_rejection"] == {
        "code": "invalid_arguments",
        "step": 1,
        "tool": "timer.set",
        "path": ["seconds"],
        "rule": "type",
    }
    assert "un dato privado" not in json.dumps(result)
    assert gateway.applied_count == 0


def test_pilot_can_bind_a_whole_read_group_when_laya_routes_to_plan(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("plan")

    class MenuReviewer:
        async def select_meaning(self, question, text, choices):
            if "conjunto" in choices:
                return "conjunto"
            assert "sensor.read" in choices and "plan" in choices
            return "sensor.read"

    engine.model = MenuReviewer()
    gateway.entities["sensor.recibidor"]["availability"] = "offline"
    result = chat(client, "Lee los sensores del recibidor y de la biblioteca.")
    assert result["state"] == "PARTIAL"
    assert [step["arguments"]["entity_id"] for step in result["plan"]] == [
        "sensor.recibidor",
        "sensor.biblioteca",
    ]
    assert len(result["verification"]["unmet"]) == 1
    assert gateway.applied_count == 0


def test_pilot_recovery_after_write_veto_cannot_open_an_external_search(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions(
        "accion",
        "compra",
        "shopping.check",
        "suficiente",
        "permit",
        "reference",
        "public",
    )
    sent = []

    async def provider(tool, args, identity):
        sent.append(tool)
        return {"state": "UNAVAILABLE", "text": "No hay resultados."}

    class WrongRecovery:
        async def route_tools(self, messages, schema, *, max_tokens):
            return {"content": json.dumps({"args": {"items": ["pan"]}})}

        async def route_request(self, messages, schema):
            if "decision" in schema["required"]:
                return {"content": '{"decision":"distinta"}'}
            return {"content": '{"eleccion":"web.search"}'}

        async def select_meaning(self, question, text, choices):
            raise AssertionError("El revisor usa la respuesta estructurada")

    engine.model = WrongRecovery()
    engine.internet.call = provider
    result = chat(client, "¿Puedes verificarlo en la red?")
    assert result["state"] == "NEEDS_INPUT"
    assert not sent
    assert gateway.applied_count == 0


def test_pilot_mixed_reads_reach_planner_when_a_group_does_not_cover_them(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("plan")

    class MixedReads(Planner):
        async def route_request(self, messages, schema):
            options = schema["properties"]["eleccion"]["enum"]
            option = "aclarar" if "conjunto" in options else "device.read"
            return {"content": json.dumps({"eleccion": option})}

        async def select_meaning(self, question, text, choices):
            raise AssertionError("El menú tiene un esquema de respuesta")

    engine.model = MixedReads(
        [
            {"tool": "device.read", "args": {"entity_id": "light.biblioteca"}},
            {"tool": "sensor.read", "args": {"entity_id": "sensor.recibidor"}},
        ]
    )
    result = chat(client, "Mira si da luz la biblioteca y consulta la temperatura del recibidor.")
    assert result["state"] == "APPLIED", result
    assert {node["name"] for node in result["plan"]} == {"device.read", "sensor.read"}
    assert gateway.applied_count == 0


def test_invalid_plan_mode_and_nodes_report_why_it_was_rejected(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("plan")
    engine.model = Planner([])
    result = chat(client, "Enciende la biblioteca y después confirma su estado.")
    assert result["state"] == "NEEDS_INPUT"
    assert result["routing"]["plan_rejection"] == {"code": "empty_plan"}
    assert gateway.applied_count == 0


def test_pilot_rejects_an_invented_timer_duration(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, _ = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("accion", "temporizador", "timer.set", "falta_dato")

    class GuessesDuration(Review):
        async def route_tools(self, messages, schema, *, max_tokens):
            return {"content": '{"args":{"seconds":75}}'}

    engine.model = GuessesDuration()
    result = chat(client, "Pon en marcha una cuenta atrás.")
    assert result["state"] == "NEEDS_INPUT"
    assert result["routing"]["plan_rejection"]["code"] == "unbound_timer_duration"
    assert not result["results"]
    assert not engine.store.rows("SELECT id FROM scheduled")


def test_pilot_forecast_uses_the_requested_city_and_day(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, _ = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("accion", "informacion", "weather.current", "public")
    seen = []

    async def forecast(tool, args, identity):
        seen.append((tool, args))
        return {"state": "UNAVAILABLE", "text": "No hay previsión en el proveedor de prueba."}

    engine.internet.call = forecast
    result = chat(client, "¿Me llevo una gabardina en Segovia pasado mañana?")
    assert result["state"] == "UNAVAILABLE"
    assert seen == [("weather.current", {"location": "Segovia", "period": "day_after_tomorrow"})]


@pytest.mark.parametrize("permitted", [True, False])
def test_pilot_targets_the_entire_house_before_asking_for_a_room(lab, monkeypatch, permitted):
    client, engine, gateway = lab
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    engine.brain = PilotLayaBrain(engine)
    for index in range(12):
        gateway.add_node(f"ala{index}", f"Ala {index}", f"Ala {index}")
    engine.laya = Decisions(
        "accion", "luces", "lights.set", "vivienda", "yes", "encender", "permit"
    )
    engine.model = Review(permits=permitted)
    result = chat(client, "Deja iluminadas todas las habitaciones de esta vivienda.")
    assert result["state"] == ("APPLIED" if permitted else "NEEDS_INPUT")
    assert gateway.applied_count == (14 if permitted else 0)
    assert not any("estancia está" in question for _, question, _ in engine.laya.questions)


def test_pilot_uses_the_simulation_executor_for_a_housewide_cover_order(lab, monkeypatch):
    from heyraspi.preferences import save_value

    client, engine, gateway = lab
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    engine.brain = PilotLayaBrain(engine)
    save_value(
        engine.store,
        "home.plan",
        {
            "fixtures": [
                {
                    "entity_id": "fixture.cover_a",
                    "name": "Persiana de la galería",
                    "kind": "cover",
                    "simulate": True,
                },
                {
                    "entity_id": "fixture.cover_b",
                    "name": "Persiana del altillo",
                    "kind": "cover",
                    "simulate": True,
                },
                {"entity_id": "fixture.cover_c", "name": "Persiana sin vincular", "kind": "cover"},
            ]
        },
    )
    engine.laya = Decisions(
        "accion", "luces", "simulation.set", "vivienda", "yes", "close", "permit"
    )
    engine.model = Review()
    result = chat(client, "Quiero dejar cerradas todas las persianas de casa.")
    assert result["state"] == "APPLIED"
    assert result["plan"][0]["arguments"] == {
        "fixtures": ["fixture.cover_a", "fixture.cover_b"],
        "kind": "cover",
        "action": "position",
        "value": 0,
    }
    assert gateway.applied_count == 0


def test_planner_transport_maps_omitted_optional_arguments_before_validation():
    from heyraspi.brain.laya_brain import parse_plan
    from heyraspi.core.tools import TOOLS

    tool = "lights.set"
    schemas = {tool: TOOLS[tool]["schema"]}
    args = {"entity_ids": ["light.altillo"], "action": "off", "changes": None}
    decision = {"d": "plan", "nodes": [{"tool": tool, "args": args}]}
    _, nodes = parse_plan(decision, schemas, {"light.altillo": {"class_": "light"}})
    assert nodes[0].task.args == {"entity_ids": ["light.altillo"], "action": "off"}
    assert "changes" in args


def test_pilot_rejects_all_home_change_when_the_scope_check_vetoes_it(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("accion", "luces", "lights.set", "vivienda", "no")
    engine.model = Review(permits=True)
    result = chat(client, "Apaga todas las luces de la vivienda.")
    assert result["state"] == "NEEDS_INPUT"
    assert gateway.applied_count == 0
    assert result["results"] == []


def test_pilot_a_calculation_cannot_be_executed_as_a_light_change(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("accion", "luces", "lights.set", "vivienda", "yes", "encender")
    engine.model = Review(permits=True)
    result = chat(client, "Suma el seis por ciento a doscientos euros.")
    assert result["state"] == "NEEDS_INPUT"
    assert gateway.applied_count == 0
    assert result["results"] == []


def test_pilot_a_conditional_write_cannot_fall_back_to_a_direct_write(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("accion", "luces", "lights.set", "on", "permit")
    engine.model = Review()
    gateway.entities["sensor.biblioteca"]["state"]["temperature"] = 20
    result = chat(client, "Enciende la luz del recibidor si la biblioteca supera treinta grados.")
    assert result["routing"]["resolved_tool"] == "plan"
    assert result["plan"][1]["when"] == [
        {"source": "n1", "field": "temperature", "op": "gt", "threshold": "30"}
    ]
    assert [step["state"] for step in result["plan"]] == ["APPLIED", "SKIPPED_FALSE"]
    assert [receipt["name"] for receipt in result["results"]] == ["sensor.read"]
    assert gateway.applied_count == 0


async def test_pilot_recovery_keeps_public_tool_decided_by_the_model(lab, monkeypatch):
    from heyraspi.brain import laya_pilot
    from heyraspi.core.agent import Session
    from heyraspi.core.models import Identity

    _, engine, _ = lab
    brain = laya_pilot.PilotLayaBrain(engine)
    actor = Identity("ana", "admin", "web")
    session = Session(
        actor, "laboratorio-busqueda", [], [], {}, user_text="¿Cómo se forma la obsidiana?"
    )

    async def laya_choice(*_args):
        return "memory"

    async def rescue(_session):
        return "web"

    async def social(_session):
        return False

    monkeypatch.setattr(laya_pilot, "select_laya", laya_choice)
    monkeypatch.setattr(brain, "clarify_intent", rescue)
    monkeypatch.setattr(brain, "social_intent", social)
    result = await brain.recover_tool(
        session, '{"peticion":"¿Cómo se forma la obsidiana?"}', {"web.search": {}}
    )
    assert result == "web.search"
    assert session.routing["route_source"] == "qwen"


async def test_public_reference_check_leaves_an_attempt_to_interpret_a_new_topic(lab, monkeypatch):
    from types import SimpleNamespace

    from heyraspi.brain import laya_pilot
    from heyraspi.core.agent import Session
    from heyraspi.core.models import Identity

    _, engine, _ = lab
    brain = laya_pilot.PilotLayaBrain(engine)
    actor = Identity("ana", "admin", "web")
    request = Session(actor, "laboratorio-dos-temas", [], [], {}, user_text="¿Qué es una geoda?")
    previous = SimpleNamespace(public_question="¿Qué fabrica una abeja?", task=None)

    async def laya_choice(*_args):
        return None

    class Model:
        async def route_tools(self, messages, schema, *, max_tokens):
            options = schema["properties"]["accion"]["enum"]
            return {"content": json.dumps({"accion": "new" if "new" in options else "web"})}

    engine.model = Model()
    monkeypatch.setattr(laya_pilot, "select_laya", laya_choice)
    assert await brain.resolve_reference(request, previous, "{}") is None
    assert await brain.clarify_intent(request) == "web"
    assert request.routing["qwen_roles"] == ["public_reference", "intent_rescue"]


def test_pilot_a_new_cover_order_does_not_inherit_the_lights_from_the_previous_turn(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain
    from heyraspi.gateway.plan_simulation import change_many, states
    from heyraspi.preferences import load_plan, save_value

    class ContextSensitiveLaya(Decisions):
        async def choose(self, text, question, options):
            if "simulation.set" in options:
                data = json.loads(text)
                if data["peticion"] == "Abre las persianas de toda la vivienda.":
                    return "lights.set" if data.get("referentes") else "simulation.set"
                return "lights.set"
            if "Abrir" in question or "operación" in question:
                if "open" in options:
                    return "open"
            if {"encender", "apagar"} <= options.keys():
                return "encender"
            if "vivienda" in options:
                return "vivienda"
            if "yes" in options:
                return "yes"
            if "permit" in options:
                return "permit"
            return await super().choose(text, question, options)

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    fixtures = [
        {"entity_id": f"fixture.cover_{number}", "name": label, "kind": "cover", "simulate": True}
        for number, label in enumerate(["Persiana del pasillo", "Persiana de la cocina"])
    ]
    save_value(engine.store, "home.plan", {"fixtures": fixtures})
    change_many(
        engine.store, [f["entity_id"] for f in fixtures], "position", 0, expected_kind="cover"
    )
    engine.laya = ContextSensitiveLaya("accion", "luces", "accion", "luces")
    engine.model = Review()
    first = chat(client, "Enciende todas las luces de la vivienda.")
    assert first["state"] == "APPLIED"
    assert gateway.applied_count == 2

    second = chat(client, "Abre las persianas de toda la vivienda.", "laboratorio-002")
    assert [receipt["name"] for receipt in second["results"]] == ["simulation.set"]
    assert gateway.applied_count == 2
    assert {
        state["position"] for state in states(engine.store, load_plan(engine.store)).values()
    } == {100}


@pytest.mark.parametrize("text", ["Luz de cosina.", "Enciéndela, entonces", "Búscalo por internet"])
def test_pilot_a_model_cannot_expand_an_unbound_request_to_all_lights(lab, text):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions(
        "accion", "luces", "lights.set", "vivienda", "yes", "encender", "permit"
    )
    engine.model = Review()
    first = chat(client, text)
    assert first["state"] == "NEEDS_INPUT"
    assert first["results"] == []
    assert gateway.applied_count == 0


def test_pilot_a_named_exception_cannot_become_the_only_target(lab):
    from heyraspi.brain.laya_pilot import PilotLayaBrain

    client, engine, gateway = lab
    engine.brain = PilotLayaBrain(engine)
    engine.laya = Decisions("accion", "luces", "lights.set", "e1", "apagar", "permit")
    engine.model = Review()
    result = chat(client, "Apaga todas las luces menos la de biblioteca.")
    assert result["state"] == "NEEDS_INPUT"
    assert gateway.applied_count == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Sube las persianas", True),
        ("Sube todas las persianas", True),
        ("Sube las persianas del despacho", False),
        ("Sube las persianas de una habitación", False),
        ("No subas las persianas", False),
        ("Sube la persiana", False),
    ],
)
def test_plain_plural_covers_needs_an_unrestricted_target(text, expected):
    from heyraspi.brain.laya_pilot import housewide_evidence

    assert housewide_evidence(text, "simulation.set") is expected
