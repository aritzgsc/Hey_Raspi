"""Regression tests for the actual P3 production router; fake inference only."""
import asyncio
import hashlib
import json
import sys
from types import SimpleNamespace

import pytest

from heyraspi.brain.laya_brain import INTENTS
from heyraspi.brain.laya_pilot import PilotLayaBrain
from heyraspi.brain.laya_pilot_contract import FAMILIES, LABELS, QUESTIONS, baseline_job, serialize, spec, state
from heyraspi.brain.plan import Clarify, Node
from heyraspi.core.agent import Session
from heyraspi.core.models import Identity, Proposal
from heyraspi.core.tools import TOOLS
from heyraspi.llm.laya import Laya


class Selector:
    installed = True
    profile = "p3"

    def __init__(self, *choices):
        self.choices = iter(choices)
        self.calls = []

    async def choose(self, data, question, options):
        self.calls.append((data, question, list(options.items())))
        result = next(self.choices)
        assert result is None or result in options
        return result


class Reviewer:
    def __init__(self, permit=True):
        self.permit = permit
        self.calls = []

    async def route_request(self, messages, schema):
        self.calls.append((messages, schema))
        result = {"decision": "coincide" if self.permit else "distinta"} if "decision" in schema["properties"] else {"autorizado": self.permit}
        return {"content": json.dumps(result)}


def session(text):
    return Session(Identity("test", "admin", "web"), "test", [], [], {}, user_text=text)


def brain(selector, model=None):
    engine = SimpleNamespace(laya=selector, model=model, inference_lock=asyncio.Lock(),
                             gateway=SimpleNamespace(entities={}))
    return PilotLayaBrain(engine)


SCHEMAS = {tool: TOOLS[tool]["schema"] for tools in FAMILIES.values() for tool in tools}


@pytest.mark.parametrize("family,tool", [(family, tool) for family, tools in FAMILIES.items() for tool in tools])
async def test_every_tool_uses_frozen_baseline_job_without_history(family, tool):
    text = "Petición nueva de prueba"
    current = state(text, capacidades=list(FAMILIES))
    selector = Selector("accion", family, tool)
    b = brain(selector)
    data = state(text, anterior={"usuario": "Pregunta de otro tema", "raspi": "Respuesta anterior"}, referentes={"entity_id": "old"})
    assert await b.choose_tool(session(text), serialize(data), SCHEMAS) == tool
    menus = [("modo", None), ("familia", LABELS), ("operacion", {name: INTENTS[name] for name in FAMILIES[family]})]
    expected = [(serialize(current), spec(stage, options)["instructions"], list(spec(stage, options)["criteria"].items())) for stage, options in menus]
    assert selector.calls == expected


@pytest.mark.parametrize("mode,expected", [("plan", "plan"), ("charla", "chat"), ("aclarar", "ask"), ("no_actuar", "REPLY"), ("sin_capacidad", "UNSUPPORTED")])
async def test_mode_is_authoritative(mode, expected):
    s = session("Petición de prueba")
    selector = Selector(mode)
    b = brain(selector)
    if mode in {"no_actuar", "sin_capacidad"}:
        with pytest.raises(Clarify) as exc:
            await b.choose_tool(s, serialize(state(s.user_text)), SCHEMAS)
        assert exc.value.state == expected
    else:
        assert await b.choose_tool(s, serialize(state(s.user_text)), SCHEMAS) == expected
    assert len(selector.calls) == 1


async def test_abstention_uses_context_but_never_silently_switches_service():
    s = session("Otra más")
    selector = Selector(None, "accion", "temporizador", "timer.set")
    b = brain(selector, MenuReviewer("reference"))
    old = state(s.user_text, anterior={"usuario": "Pon un temporizador", "raspi": "Hecho"})
    assert await b.choose_tool(s, serialize(old), SCHEMAS) == "timer.set"
    assert "turno_anterior" not in json.loads(selector.calls[0][0])
    assert "turno_anterior" in json.loads(selector.calls[1][0])
    assert len(selector.calls) == 4


async def test_only_real_available_tools_are_candidates():
    s = session("Consulta")
    selector = Selector("accion", "informacion", "web.search")
    b = brain(selector)
    assert await b.choose_tool(s, serialize(state(s.user_text)), {"web.search": SCHEMAS["web.search"]}) == "web.search"
    assert json.loads(selector.calls[0][0])["capacidades"] == ["informacion"]
    assert [key for key, _ in selector.calls[2][2]] == ["web.search", "aclarar"]


async def test_independent_review_is_mandatory_for_music_and_other_writes():
    for tool, args, text in [("media.play", {}, "Reproduce una canción"), ("media.stop", {}, "Detén la reproducción")]:
        for permit in (True, False):
            model = Reviewer(permit)
            b = brain(Selector(), model)
            s = session(text)
            if permit:
                await b.approve_plan(s, serialize(state(text)), [Node(Proposal(tool, args), text)])
                assert s.routing["write_review"] == "accepted"
            else:
                with pytest.raises(Clarify):
                    await b.approve_plan(s, serialize(state(text)), [Node(Proposal(tool, args), text)])
                assert s.routing["write_review"] == "rejected"
            assert len(model.calls) == 1
            assert s.routing["semantic_review_backend"] == "qwen"
            assert not b.engine.laya.calls


async def test_missing_reviewer_does_not_authorize_mutation():
    b = brain(Selector())
    s = session("Reproduce música")
    with pytest.raises(Clarify):
        await b.approve_plan(s, serialize(state(s.user_text)), [Node(Proposal("media.play", {}), s.user_text)])


async def test_inventory_binding_never_creates_a_device():
    b = brain(Selector())
    candidates = [("light.entry", {"name": "Lámpara del recibidor", "area": "Recibidor"}), ("light.kitchen", {"name":"Lámpara de la cocina", "area":"Cocina"})]
    s = session("Enciende la lámpara del recibidor")
    assert await b.select_targets(s, serialize(state(s.user_text)), "lights.set", candidates) == ["light.entry"]
    assert not b.engine.laya.calls


async def test_p3_runtime_uses_native_probabilities_and_manifest(tmp_path, monkeypatch):
    meta = {"model_name": "LAYA RASPI P3", "protocol": "laya-0.3.11-choice", "graph": "model.onnx", "verified": True}
    (tmp_path / "runtime.json").write_text(json.dumps(meta))
    for filename in ("model.onnx", "tokenizer.json"):
        (tmp_path / filename).write_text("fixture")
    (tmp_path / "SHA256.json").write_text(json.dumps({f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in tmp_path.iterdir()}))
    calls = []
    def predictor(folder, threads):
        calls.append((folder, threads))
        return lambda text, questions: {"answers": {"decision": {"probabilities": {"a": .8, "b": .2}}}}
    monkeypatch.setitem(sys.modules, "heyraspi.llm.laya_ptes_runtime", SimpleNamespace(predictor=predictor))
    laya = Laya(tmp_path)
    assert laya.installed and laya.profile == "p3"
    result = await laya.choose_with_metrics("text", "question", {"a": "A", "b": "B"})
    assert result.choice == "a" and result.top_probability == .8 and len(calls) == 1
    (tmp_path / "model.onnx").write_text("corrupt")
    damaged = Laya(tmp_path)
    result = await damaged.choose_with_metrics("text", "question", {"a": "A", "b": "B"})
    assert result.status == "error" and damaged.failed


@pytest.mark.parametrize("args,text,available,expected", [
    ({}, "Reproduce una canción", True, {}),
    ({"query": "Bach"}, "Escucha a Bach", True, {"query": "Bach"}),
    ({"style": "jazz"}, "Pon jazz", False, None),
    ({"style": "jazz"}, "Reproduce audio", True, None),
    (None, "No pongas audio", True, None),
])
async def test_selected_music_uses_schema_not_track_classifier(args, text, available, expected):
    class Extractor:
        async def route_tools(self, messages, schema, max_tokens):
            assert messages[-1]["content"] == text
            return {"content": json.dumps({"args": args})}
    b = brain(Selector(), Extractor())
    b.engine.media = SimpleNamespace(select=lambda *_: {"id":"track"} if available else None)
    s = session(text)
    data = state(text, anterior={"usuario":"Tema anterior", "raspi":"Respuesta"})
    assert await b.finite_action(s, serialize(data), "media.play") is None
    if expected is None and args is not None:
        with pytest.raises(Clarify):
            await b.generate(s, serialize(data), SCHEMAS, "media.play")
    else:
        mode, nodes = await b.generate(s, serialize(data), SCHEMAS, "media.play")
        if expected is None:
            assert mode == "ask" and not nodes
        else:
            assert mode == "plan" and nodes[0].task.args == expected
    assert not b.engine.laya.calls


class MenuReviewer(Reviewer):
    def __init__(self, *choices, permit=True):
        super().__init__(permit)
        self.menu = iter(choices)
        self.menus = []

    async def select_meaning(self, question, text, choices):
        self.menus.append((question, json.loads(text), choices))
        answer = next(self.menu)
        assert answer in choices
        return answer


async def test_context_is_not_replayed_when_new_request_abstains():
    selector = Selector("accion", "informacion", "aclarar")
    model = MenuReviewer("new", "weather.current")
    b = brain(selector, model)
    s = session("¿Lloverá el martes en Pamplona?")
    old = state(s.user_text, anterior={"usuario": "Dame las noticias", "raspi": "Titulares"}, referentes={"topic":"noticias"})
    assert await b.choose_tool(s, serialize(old), SCHEMAS) == "weather.current"
    assert len(selector.calls) == 3
    assert "turno_anterior" in model.menus[0][1]  # only the reference check sees history
    assert "turno_anterior" not in model.menus[1][1]
    assert s.routing["pilot_stages"][-1]["input_variant"] == "bounded_current"


async def test_false_plan_mode_keeps_plan_then_compiles_group_operation():
    b = brain(Selector("plan", "luces", "lights.set", "apagar"), MenuReviewer("grupo"))
    b.engine.gateway.entities = {
        "light.a": {"name":"Lámpara del techo", "area":"Habitación de Ana", "class_":"light"},
        "light.b": {"name":"Lámpara de la mesa", "area":"Habitación de Ana", "class_":"light"},
        "light.c": {"name":"Lámpara del pasillo", "area":"Pasillo", "class_":"light"},
    }
    s = session("Apaga las luces de la habitación de Ana.")
    data = serialize(state(s.user_text))
    assert await b.choose_tool(s, data, SCHEMAS) == "plan"
    s.routing["resolved_tool"] = "plan"
    assert await b.bind_actions(s, data, "plan") == []
    mode, nodes = await b.generate(s, data, SCHEMAS)
    assert mode == "plan" and len(nodes) == 1
    assert nodes[0].task.args == {"action":"off", "entity_ids":["light.a", "light.b"]}
    await b.approve_plan(s, data, nodes)
    assert s.routing["write_review"] == "not_required"
    assert s.routing["semantic_review_backend"] == "deterministic"
    assert s.routing["pilot_stages"][0]["choice"] == "plan"
    assert not any("Cuántas operaciones" in question for question, _, _ in b.engine.model.menus)


@pytest.mark.parametrize("text,expected", [
    ("Ajusta el foco al 30 por ciento.",30),
    ("Ponla al 40%",40),
    ("Ajusta en el salón la luz al 40%",40),
    ("Sube hasta el treinta por ciento",30),
    ("Baja un 30%",None),
    ("Apaga la luz que está al 40%",None),
])
def test_level_binding_is_absolute(text, expected):
    from heyraspi.brain.laya_pilot import explicit_level
    assert explicit_level(text) == expected


def cover_inventory():
    return {
        "cover.left": {"name":"Persiana izquierda", "area":"Dormitorio de Ana"},
        "cover.right": {"name":"Persiana derecha", "area":"Dormitorio de Ana"},
        "cover.out": {"name":"Persiana del comedor", "area":"Comedor"},
    }


async def test_cover_exact_level_and_whole_home(monkeypatch):
    monkeypatch.setattr("heyraspi.brain.laya_pilot.simulated_covers", lambda _: cover_inventory())
    b = brain(Selector("open"), MenuReviewer())
    s = session("Sube todas las persianas de la casa")
    task = await b.finite_action(s, serialize(state(s.user_text)), "simulation.set")
    assert set(task.args["fixtures"]) == set(cover_inventory()) and task.args["value"] == 100
    s = session("Deja la persiana izquierda al 30%")
    task = await b.finite_action(s, serialize(state(s.user_text)), "simulation.set")
    assert task.args["fixtures"] == ["cover.left"] and task.args["value"] == 30
    assert len(b.engine.laya.calls) == 1
    s = session("Baja la persiana del dormitorio de Ana al 30 por ciento")
    with pytest.raises(Clarify, match="varios equipos"):
        await b.finite_action(s, serialize(state(s.user_text)), "simulation.set")


@pytest.mark.parametrize("fixtures,value", [(["cover.out"],30), (["cover.left"],0)])
async def test_wrong_cover_destination_or_value_is_vetoed_before_qwen(monkeypatch, fixtures, value):
    monkeypatch.setattr("heyraspi.brain.laya_pilot.simulated_covers", lambda _: cover_inventory())
    model = Reviewer(True)  # even an erroneous model approval cannot override grounded arguments
    b = brain(Selector(), model)
    s = session("Baja la persiana izquierda al 30 por ciento")
    task = Proposal("simulation.set", {"fixtures":fixtures,"kind":"cover","action":"position","value":value})
    with pytest.raises(Clarify):
        await b.approve_plan(s, serialize(state(s.user_text)), [Node(task,s.user_text)])
    assert not model.calls


async def test_previous_target_reference_is_not_a_free_choice():
    b = brain(Selector(), MenuReviewer("reference"))
    candidates = [("light.a", {"name":"Luz del porche", "area":"Porche"}), ("light.b", {"name":"Luz del jardín", "area":"Jardín"})]
    s = session("Ponla al cuarenta por ciento.")
    old = state(s.user_text, anterior={"usuario":"Enciende la luz del porche", "raspi":"Encendida"}, referentes={"entity_ids":["light.a"]})
    assert await b.select_targets(s, serialize(old), "lights.set", candidates) == ["light.a"]
    assert s.routing["context_reference"] == "reference"


@pytest.mark.parametrize("durations,valid", [([600,120],True),([600,600],False),([120],False)])
async def test_timer_cancellation_binds_duration_in_owner_inventory(durations,valid):
    b = brain(Selector())
    def rows(sql, params):
        assert "owner=?" in sql and params == ("test",)
        return [{"id":str(i),"payload":json.dumps({"seconds":seconds})} for i,seconds in enumerate(durations)]
    b.engine.store = SimpleNamespace(rows=rows)
    s = session("Cancela el temporizador de diez minutos")
    if valid:
        assert (await b.finite_action(s, serialize(state(s.user_text)), "timer.cancel")).args == {"id":"0"}
    else:
        with pytest.raises(Clarify):
            await b.finite_action(s, serialize(state(s.user_text)), "timer.cancel")


class AgendaExtractor(MenuReviewer):
    async def route_tools(self, messages, schema, max_tokens):
        props = schema["properties"]["args"]["anyOf"][0]["properties"]
        return {"content": json.dumps({"args": {key: value["const"] for key,value in props.items() if "const" in value}})}


@pytest.mark.parametrize("text,key,value", [
    ("¿Qué tengo en la agenda la semana que viene?", "period", "next_week"),
    ("Dime mis citas de mañana", "period", "tomorrow"),
    ("¿Tengo alguna cita el 14 de diciembre de 2026?", "date", "2026-12-14"),
])
async def test_calendar_temporal_constraint_is_not_guessed_by_qwen(text,key,value):
    b = brain(Selector(), AgendaExtractor())
    s = session(text)
    mode, nodes = await b.generate(s, serialize(state(text)), SCHEMAS, "calendar.agenda")
    assert mode == "plan" and nodes[0].task.args[key] == value
    assert s.routing["bound_calendar_arguments"][key] == value


async def test_read_only_plan_requires_review():
    b = brain(Selector(), Reviewer(False))
    s = session("Apaga las luces del dormitorio")
    s.routing["resolved_tool"] = "plan"
    with pytest.raises(Clarify):
        await b.approve_plan(s, serialize(state(s.user_text)), [Node(Proposal("shopping.list",{}), s.user_text)])
    assert s.routing["write_review"] == "rejected"


async def test_native_conditional_plan_keeps_measure_target_and_threshold():
    from heyraspi.brain.runner import skip
    b = brain(Selector("accion","luces","lights.set","apagar"), MenuReviewer())
    b.engine.gateway.entities = {
        "sensor.bed": {"name":"Sensor del dormitorio", "area":"Dormitorio", "class_":"sensor"},
        "light.entry": {"name":"Luz de la entrada", "area":"Entrada", "class_":"light"},
    }
    s = session("Si la temperatura del dormitorio supera los 30 grados, apaga la luz de la entrada.")
    data = serialize(state(s.user_text))
    nodes = await b.bound_native_plan(s, data, SCHEMAS)
    assert nodes[0].task.args == {"entity_id":"sensor.bed"}
    assert nodes[1].task.args == {"entity_ids":["light.entry"],"action":"off"}
    assert nodes[1].after == [0] and nodes[1].when[0].threshold == "30"
    assert skip(nodes[1], {0:{"state":"APPLIED","age_s":0,"device_state":{"temperature":21.5}}})["state"] == "SKIPPED_FALSE"
    await b.approve_plan(s, data, nodes)
    assert s.routing["write_review"] == "accepted"


async def test_two_services_compile_with_same_baseline_and_exact_date():
    b = brain(Selector("accion","luces","lights.set","apagar","accion","agenda","calendar.agenda"), AgendaExtractor())
    b.engine.gateway.entities = {
        "light.a": {"name":"Luz de la entrada", "area":"Entrada", "class_":"light"},
        "light.b": {"name":"Luz del salón", "area":"Salón", "class_":"light"},
    }
    s = session("Apaga todas las luces y dime qué tengo mañana en la agenda.")
    data = serialize(state(s.user_text))
    nodes = await b.bound_native_plan(s, data, SCHEMAS)
    assert len(nodes) == 2
    assert nodes[0].task.args == {"entity_ids":["light.a","light.b"],"action":"off"}
    assert nodes[1].task.args["period"] == "tomorrow"
    await b.approve_plan(s, data, nodes)
    assert s.routing["write_review"] == "accepted"
    assert len(s.routing["clause_routing"]) == 2


async def test_whole_home_cannot_silently_exclude_a_device():
    model = Reviewer(True)
    b = brain(Selector(), model)
    b.engine.gateway.entities = {
        "light.a": {"name":"Luz del porche", "area":"Porche", "class_":"light"},
        "light.b": {"name":"Luz del salon", "area":"Salon", "class_":"light"},
    }
    s = session("Apaga todas las luces de la casa")
    node = Node(Proposal("lights.set", {"entity_ids":["light.a", "light.b"],"except_ids":["light.b"],"action":"off"}), s.user_text)
    with pytest.raises(Clarify):
        await b.approve_plan(s, serialize(state(s.user_text)), [node])
    assert not model.calls

# Regression cases from the second real audit. These exercise the actual
# binders, compiler and review contract, not the accuracy of neural weights.

async def test_calendar_parser_is_final_not_a_hint_for_model_to_invent_filters():
    class MustNotExtract:
        async def route_tools(self, *args, **kwargs):
            pytest.fail("Known calendar arguments must not be re-generated")
    b = brain(Selector(), MustNotExtract())
    s = session("¿Qué tengo en la agenda la semana que viene?")
    task = await b.finite_action(s, serialize(state(s.user_text)), "calendar.agenda")
    assert task.args == {"period": "next_week"}
    mode, nodes = await b.generate(s, serialize(state(s.user_text)), SCHEMAS, "calendar.agenda")
    assert mode == "plan" and nodes[0].task.args == {"period": "next_week"}
    s = session("¿Qué tengo mañana por la tarde en mi agenda?")
    task = await b.finite_action(s, serialize(state(s.user_text)), "calendar.agenda")
    assert task.args == {"period": "tomorrow", "daypart": "afternoon"}


async def test_reordered_complete_inventory_name_beats_shared_room(monkeypatch):
    covers = {
        "cover.left": {"name":"Persiana Ana izquierda", "area":"Habitación Ana"},
        "cover.right": {"name":"Persiana Ana derecha", "area":"Habitación Ana"},
        "cover.other": {"name":"Persiana Pablo izquierda", "area":"Habitación Pablo"},
    }
    monkeypatch.setattr("heyraspi.brain.laya_pilot.simulated_covers", lambda _: covers)
    b = brain(Selector(), Reviewer())
    s = session("Baja la persiana izquierda de la habitación de Ana al 30 por ciento.")
    task = await b.finite_action(s, serialize(state(s.user_text)), "simulation.set")
    assert task.args == {"fixtures":["cover.left"],"kind":"cover","action":"position","value":30}
    await b.approve_plan(s, serialize(state(s.user_text)), [Node(task,s.user_text)])
    assert s.routing["write_review"] == "accepted"
    with pytest.raises(Clarify):
        await b.approve_plan(s, serialize(state(s.user_text)), [Node(Proposal("simulation.set",{**task.args,"fixtures":["cover.right"]}),s.user_text)])


async def test_pending_target_is_a_real_argument_choice_not_a_new_instruction(monkeypatch):
    from heyraspi.brain.slots import Context
    b = brain(Selector(), Reviewer())
    candidates = [("cover.left",{"name":"Persiana Ana izquierda","area":"Habitación Ana"}),
                  ("cover.right",{"name":"Persiana Ana derecha","area":"Habitación Ana"})]
    s = session("Baja la persiana de la habitación de Ana al 30 por ciento.")
    with pytest.raises(Clarify, match="varios equipos"):
        await b.select_targets(s, serialize(state(s.user_text)), "simulation.set", candidates)
    pending = s.routing["pending_target"]
    assert pending["request"] == s.user_text and set(pending["candidates"]) == {"cover.left","cover.right"}
    monkeypatch.setattr("heyraspi.core.catalog.sync_rooms", lambda _: None)
    monkeypatch.setattr("heyraspi.brain.laya_pilot.eligible_tools", lambda *a, **k: SCHEMAS)
    async def completed(s, previous, current, progress, schemas, encoded, selected, **kw):
        assert selected == "simulation.set" and "al 30 por ciento" in s.user_text
        assert s.routing["resumed_target"]["id"] == "cover.left"
        targets = await b.select_targets(s, encoded, selected, candidates)
        assert targets == ["cover.left"]
        return targets
    monkeypatch.setattr(b, "complete_selection", completed)
    assert await b.resolve(session("Persiana Ana izquierda"), Context(pending_target=pending), Context(), None, None) == ["cover.left"]


async def test_cancel_review_has_the_owned_duration_not_just_an_opaque_id():
    model = Reviewer()
    b = brain(Selector(),model)
    b.engine.store = SimpleNamespace(rows=lambda *a:[{"id":"opaque-timer-id","payload":'{"seconds":600}'}])
    s = session("Cancela el temporizador de diez minutos.")
    encoded = serialize(state(s.user_text))
    task = await b.finite_action(s,encoded,"timer.cancel")
    await b.approve_plan(s,encoded,[Node(task,s.user_text)])
    review = model.calls[0][0][-1]["content"]
    assert "10 minutos" in review and "Cancelar" in review
    model.permit = False
    with pytest.raises(Clarify):
        await b.approve_plan(s,encoded,[Node(task,s.user_text)])


async def test_multi_review_keeps_every_step_dependency_and_condition():
    from heyraspi.brain.plan import Condition
    model = Reviewer()
    b = brain(Selector(),model)
    b.engine.gateway.entities = {
        "sensor.a":{"class_":"sensor","name":"Sensor del taller","area":"Taller"},
        "light.a":{"class_":"light","name":"Luz del patio","area":"Patio"},
    }
    s = session("Si la temperatura del taller supera los 30 grados, apaga la luz del patio y dime qué tengo mañana en la agenda.")
    nodes = [Node(Proposal("sensor.read",{"entity_id":"sensor.a"}),"temperatura del taller"),
             Node(Proposal("lights.set",{"entity_ids":["light.a"],"action":"off"}),"apaga la luz del patio",after=[0],when=[Condition(0,"temperature","gt","30")]),
             Node(Proposal("calendar.agenda",{"period":"tomorrow"}),"dime qué tengo mañana en la agenda",after=[1])]
    await b.approve_plan(s,serialize(state(s.user_text)),nodes)
    review = model.calls[0][0][-1]["content"]
    assert all(term in review for term in ("Paso 1:","Sensor del taller","Paso 2:","SOLO SI","> 30","paso 1","Paso 3:","agenda personal de mañana","paso 2"))
    assert "por la tarde" not in review


async def test_unresolved_mode_cannot_turn_into_unsupported_factual_conversation():
    b = brain(Selector(None), MenuReviewer("charla"))
    s = session("¿Qué pasó hoy en el mundo?")
    assert await b.choose_tool(s,serialize(state(s.user_text)),SCHEMAS) == "ask"


async def test_qwen_menu_uses_semantic_identifiers_and_records_actual_choice():
    class StructuredMenu:
        async def select_meaning(self,*args):
            pytest.fail("Production recovery must not use a hidden letter mapping")
        async def route_request(self,*args):
            pytest.fail("The explicit bounded max_tokens route must be used")
        async def route_tools(self,messages,schema,max_tokens):
            assert schema["properties"]["eleccion"]["enum"] == ["web.search","weather.current","aclarar"]
            assert "weather.current: " in messages[0]["content"]
            assert json.loads(messages[-1]["content"])["peticion"] == "¿Lloverá en Pamplona?"
            return {"content":'{"eleccion":"weather.current"}'}
    b = brain(Selector(),StructuredMenu())
    s = session("¿Lloverá en Pamplona?")
    result = await b.resolve_menu(s,state(s.user_text),spec("operacion",{"web.search":INTENTS["web.search"],"weather.current":INTENTS["weather.current"]}))
    assert result == "weather.current" and s.routing["qwen_menu_results"][0]["choice"] == result


async def test_false_plan_tries_trained_family_and_operation_before_generic_planner():
    model = MenuReviewer("grupo")
    b = brain(Selector("luces","lights.set","apagar"), model)
    b.engine.gateway.entities = {
        "light.a":{"name":"Luz del escritorio","class_":"light","area":"Habitación de Ana"},
        "light.b":{"name":"Luz del techo","class_":"light","area":"Habitación de Ana"},
        "light.c":{"name":"Luz del pasillo","class_":"light","area":"Pasillo"},
    }
    s = session("Apaga las luces de la habitación de Ana.")
    s.routing["resolved_tool"] = "plan"
    encoded = serialize(state(s.user_text))
    mode,nodes = await b.generate(s,encoded,SCHEMAS)
    assert mode == "plan" and nodes[0].task.args == {"entity_ids":["light.a","light.b"],"action":"off"}
    assert s.routing["plan_single_candidate"] == "lights.set"
    await b.approve_plan(s,encoded,nodes)
    assert s.routing["write_review"] == "accepted"


async def test_primary_plan_cannot_be_demoted_to_one_read():
    b = brain(Selector("plan", "accion", "luces", "lights.set", "apagar", "accion", "agenda", "calendar.agenda"), MenuReviewer())
    b.engine.gateway.entities = {"light.galeria": {"name": "Luz del galería", "area": "Galería", "class_": "light"}}
    s = session("Apaga la luz de la galería y dime qué tengo mañana en la agenda.")
    data = serialize(state(s.user_text))
    assert await b.choose_tool(s, data, SCHEMAS) == "plan"
    s.routing["resolved_tool"] = "plan"
    assert await b.bind_actions(s, data, "plan") == []
    mode, nodes = await b.generate(s, data, SCHEMAS)
    assert mode == "plan" and [n.task.tool for n in nodes] == ["lights.set", "calendar.agenda"]
    assert nodes[0].task.args == {"action": "off", "entity_ids": ["light.galeria"]}
    assert nodes[1].task.args == {"period": "tomorrow"}
    await b.approve_plan(s, data, nodes)
    assert s.routing["write_review"] == "not_required"
    assert s.routing["semantic_review_backend"] == "deterministic"


@pytest.mark.parametrize("text,expected", [
    ("Ponla al 40 por ciento.", "pon la Luz de la galería al 40 por ciento"),
    ("¿Qué brillo tiene ahora?", "que brillo tiene la Luz de la galería ahora?"),
    ("Apágala.", "apaga la Luz de la galería"),
    ("No la apagues.", None),
    ("¿Qué brillo tiene la luz del garaje?", None),
    ("Inventa un cuento que diga «ponla al 40 por ciento».", None),
    ("¿Qué tengo mañana en la agenda?", None),
    ("Ponla al 40 por ciento y apaga el taller.", None),
    ("Ponla al 40 por ciento en el garaje.", None),
    ("Ponla al 40%.", "pon la Luz de la galería al 40%"),
])
def test_resolve_only_explicit_device_grammar(text, expected):
    from heyraspi.brain.laya_pilot import expand_device_reference
    task = Proposal("lights.set", {"action":"on", "entity_ids":["light.galeria"]})
    entities = {"light.galeria":{"name":"Luz de la galería","area":"Galería","class_":"light"}}
    result = expand_device_reference(text, task, entities)
    assert result == (("light.galeria", expected) if expected is not None else None)
    assert expand_device_reference(text, None, entities) is None
    assert expand_device_reference(text, Proposal("lights.set", {"action":"on","entity_ids":["light.galeria","light.otra"]}), entities) is None


async def test_resolved_reference_keeps_literal_device_and_value(monkeypatch):
    from heyraspi.brain.laya_brain import LayaBrain
    from heyraspi.brain.slots import Context
    b = brain(Selector("accion", "luces", "lights.set"), MenuReviewer())
    b.engine.gateway.entities = {
        "light.galeria":{"name":"Luz de la galería","area":"Galería","class_":"light"},
        "light.taller":{"name":"Luz del taller","area":"Taller","class_":"light"}}
    s = session("Ponla al 40 por ciento.")
    previous = Context(task=Proposal("lights.set", {"action":"on","entity_ids":["light.galeria"]}))
    async def resolve_base(self, session, previous, current, progress, source):
        data = self.state(session, previous)
        assert await self.choose_tool(session, data, SCHEMAS) == "lights.set"
        task = await self.finite_action(session, data, "lights.set")
        assert task.args == {"action":"set_brightness","value":40,"entity_ids":["light.galeria"]}
        await self.approve_plan(session, data, [Node(task, session.user_text)])
        with pytest.raises(Clarify):
            await self.approve_plan(session,data,[Node(Proposal("lights.set",{"action":"set_brightness","value":40,"entity_ids":["light.taller"]}),session.user_text)])
        return task
    monkeypatch.setattr(LayaBrain,"resolve",resolve_base)
    assert (await b.resolve(s,previous,Context(),None,None)).tool == "lights.set"
    assert s.routing["resolved_reference"]["original"] == "Ponla al 40 por ciento."
    assert s.routing["write_review"] == "accepted"


@pytest.mark.parametrize("tool,text,args", [
    ("weather.current","¿Lloverá mañana en Vitoria?",{"period":"tomorrow","location":"Vitoria"}),
    ("news.headlines","Cuéntame las noticias más importantes de hoy.",{"period":"today"}),
    ("news.headlines","Dime tres titulares de hoy.",{"period":"today","count":3}),
])
async def test_independent_public_argument_parser(tool,text,args):
    b = brain(Selector())
    s = session(text)
    task = await b.finite_action(s, serialize(state(text)), tool)
    assert task.args == args
    data = serialize({"estado":state(text),"consulta_propuesta":{"herramienta":tool,"argumentos":args}})
    assert await b.review_public_query(s,data) == "public"
    assert s.routing["public_review"][-1]["source"] == "literal_arguments"
    mismatch = dict(args)
    if tool == "weather.current":
        mismatch["period"] = "today"
    else:
        mismatch["topic"] = "ciencia"
    assert await b.review_public_query(s,serialize({"estado":state(text),"consulta_propuesta":{"herramienta":tool,"argumentos":mismatch}})) == "reject"


async def test_public_historical_event_binds_reference_and_extracts_source():
    from heyraspi.brain.research import chronology_answer
    from heyraspi.brain.slots import Context
    s = session("¿En qué año abrió al público el Museo del Puerto de Valdegavia?")
    b = brain(Selector())
    task = await b.public_query(s,Context(),Context(),serialize(state(s.user_text)))
    assert task.args["search_mode"] == "reference"
    row = {"title":"El Museo del Puerto de Valdegavia", "passage":"El Museo del Puerto de Valdegavia abrió al público en 1986. Conserva utensilios de navegación.","publisher":"Archivo de ensayo","url":"https://ejemplo.invalid/archivo","origin":"article","date":"2026-12-11"}
    answer = chronology_answer(s.user_text,[row])
    assert answer[:2] == ("En 1986, según Archivo de ensayo.","APPLIED")
    assert chronology_answer(s.user_text,[{**row,"passage":"El Museo del Puerto de Valdegavia no abrió al público en 1986."}]) is None
    assert chronology_answer(s.user_text,[row,{**row,"passage":row["passage"].replace("1986","1987")}])[1] == "PARTIAL"


async def test_named_music_filter_cannot_disappear_in_optional_argument_extraction():
    class Extractor:
        async def route_tools(self,messages,schema,max_tokens):
            return {"content":'{"args":{}}'}
    b = brain(Selector(),Extractor())
    b.engine.media = SimpleNamespace(tracks=lambda:[{"name":"Una pista distinta"},{"name":"Horizonte azul"}],
        select=lambda query,style: {"id":"correct"} if query=="Horizonte azul" and not style else None)
    s = session("Quiero escuchar Horizonte azul.")
    mode,nodes = await b.generate(s,serialize(state(s.user_text)),SCHEMAS,"media.play")
    assert mode=="plan" and nodes[0].task.args=={"query":"Horizonte azul"}
    assert s.routing["bound_media_title"]=="Horizonte azul"


@pytest.mark.parametrize("text,expanded,chosen", [
    ("Ponla al 40 por ciento.", "pon la Luz de la galería al 40 por ciento", "lights.set"),
    ("¿Qué brillo tiene ahora?", "que brillo tiene la Luz de la galería ahora?", "device.read"),
    ("Ponla al 40 por ciento.", "pon la Luz de la galería al 40 por ciento", "aclarar"),
])
async def test_resolved_reference_abstention_recovers_new_operation_without_replaying_history(text, expanded, chosen):
    selector = Selector("accion", "luces", None)
    model = MenuReviewer(chosen)
    b = brain(selector, model)
    s = session(expanded)
    s.routing["resolved_reference"] = {"original": text, "resolved": expanded, "entity_id": "light.galeria"}
    s.routing["context_reference"] = "reference"
    previous = state(expanded, anterior={"usuario": "Enciende la luz de la galería", "raspi": "Encendida al 100 por ciento"},
                     referentes={"herramienta": "lights.set", "entity_ids": ["light.galeria"], "action": "on"})
    assert await b.choose_tool(s, serialize(previous), SCHEMAS) == ("ask" if chosen == "aclarar" else chosen)
    assert len(selector.calls) == 3
    assert len(model.menus) == 1
    _, data, menu = model.menus[0]
    assert "turno_anterior" not in data and "referentes" not in data
    assert data["peticion"] == expanded
    assert data["referencia_resuelta"]["mensaje_original"] == text
    assert {"lights.set", "device.read", "aclarar"} <= menu.keys()
    assert s.routing["pilot_stages"][-1]["input_variant"] == "bounded_resolved_reference"
    assert s.routing["pilot_stages"][-1]["source"] == "qwen"
    if chosen != "aclarar":
        b.engine.gateway.entities = {"light.galeria": {"name": "Luz de la galería", "area": "Galería", "class_": "light"}}
        task = await b.finite_action(s, serialize(previous), chosen)
        wanted = {"entity_ids": ["light.galeria"], "action": "set_brightness", "value": 40} if chosen == "lights.set" else {"entity_id": "light.galeria"}
        assert task.args == wanted
