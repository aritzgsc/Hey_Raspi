"""Regression tests for the real production binding and review code.

Inference is mocked intentionally; these tests never touch hardware or user data.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest

from heyraspi.brain.deterministic_review import WRITES, candidate, certify, equivalent
from heyraspi.brain.laya_pilot import PilotLayaBrain
from heyraspi.brain.laya_pilot_contract import serialize, state
from heyraspi.brain.plan import Clarify, Condition, Node
from heyraspi.core.agent import Session
from heyraspi.core.models import Identity, Proposal


class Reviewer:
    def __init__(self, allow=False):
        self.allow = allow
        self.calls = []

    async def route_request(self, messages, schema):
        self.calls.append((messages, schema))
        value = {"decision": "coincide" if self.allow else "distinta"}
        if "autorizado" in schema["properties"]:
            value = {"autorizado": self.allow}
        return {"content": json.dumps(value)}


class Store:
    def __init__(self):
        self.timers = [{"id": "abcdefgh12345678", "payload": '{"seconds":600}'}]
        self.items = [{"key": "leche", "name": "leche"}, {"key": "pan", "name": "pan"}]
        self.owner_checks = []

    def rows(self, sql, args=()):
        if "scheduled" in sql:
            self.owner_checks.append(args)
            return self.timers
        if "shopping_item" in sql:
            return self.items
        raise AssertionError(sql)

    def memories(self, person):
        self.owner_checks.append((person,))
        return [{"id": 17, "text": "Mi color favorito es azul"}]


class Media:
    def tracks(self):
        return [{"id": "1" * 24, "name": "Horizonte azul", "artist": "Raspi", "tags": ["jazz"]}]

    def select(self, query="", style=""):
        return self.tracks()[0] if query in {"", "Horizonte azul", "Raspi"} and style in {"", "jazz"} else None


def brain(count=1, reviewer=None):
    lights = {"light.nodo01": {"name": "Luz del salón", "area": "Salón", "class_": "light"}}
    for i in range(1, count):
        lights[f"light.l{i}"] = {"name": f"Luz {i} del pasillo", "area": "Pasillo", "class_": "light"}
    entities = {**lights, "sensor.taller": {"name": "Sensor del taller", "area": "Taller", "class_": "sensor"}}
    engine = SimpleNamespace(laya=SimpleNamespace(profile="p3"), model=reviewer or Reviewer(),
                             inference_lock=asyncio.Lock(), gateway=SimpleNamespace(entities=entities),
                             store=Store(), media=Media())
    return PilotLayaBrain(engine)


def session(text, tool, source="laya"):
    s = Session(Identity("test", "admin", "web"), "test", [], [], {}, user_text=text)
    s.routing.update(resolved_tool=tool, route_source=source)
    return s


@pytest.mark.parametrize("count", [1, 2, 18])
@pytest.mark.parametrize("action,verb", [("on", "Enciende"), ("off", "Apaga")])
async def test_whole_home_direct_in_any_inventory(count, action, verb):
    b = brain(count)
    s = session(f"{verb} todas las luces de la casa", "lights.set")
    data = serialize(state(s.user_text))
    tasks = await b.bind_actions(s, data, "lights.set")
    assert len(tasks) == 1
    assert tasks[0].args["action"] == action
    assert len(tasks[0].args["entity_ids"]) == count
    await b.approve_plan(s, data, [Node(tasks[0], s.user_text)])
    assert s.routing["semantic_review_backend"] == "deterministic"
    assert s.routing["write_review"] == "not_required"
    assert not b.engine.model.calls
    assert s.routing_turns == 0


@pytest.mark.parametrize("text,tool,args", [
    ("Enciende la luz del salón", "lights.set", {"action": "on", "entity_ids": ["light.nodo01"]}),
    ("Apaga la luz del salón", "lights.set", {"action": "off", "entity_ids": ["light.nodo01"]}),
    ("Pon la luz del salón al 40 %", "lights.set", {"action": "set_brightness", "entity_ids": ["light.nodo01"], "value": 40}),
    ("Pon un temporizador de diez minutos", "timer.set", {"seconds": 600}),
    ("Pon un temporizador de una hora y cinco minutos", "timer.set", {"seconds": 3900}),
    ("Cancela el temporizador de diez minutos", "timer.cancel", {"id": "abcdefgh12345678"}),
    ("Añade leche y pan a la lista de la compra", "shopping.add", {"items": ["leche", "pan"]}),
    ("Marca la leche y el pan como comprados", "shopping.check", {"items": ["leche", "pan"]}),
    ("Recuerda que mi color favorito es el azul", "memory.remember", {"text": "mi color favorito es el azul"}),
    ("Borra el recuerdo número 17", "memory.forget", {"id": 17}),
    ("Pon música", "media.play", {}),
    ("Quiero escuchar Horizonte azul", "media.play", {"query": "Horizonte azul"}),
    ("Pon algo de jazz", "media.play", {"style": "jazz"}),
    ("Corta la música un momento", "media.stop", {}),
])
async def test_literal_writes_bind_and_skip_qwen(text, tool, args):
    b = brain(18)
    s = session(text, tool)
    data = serialize(state(text))
    tasks = await b.bind_actions(s, data, tool)
    assert len(tasks) == 1 and equivalent(Proposal(tool, args), tasks[0])
    await b.approve_plan(s, data, [Node(tasks[0], text)])
    assert s.routing["review_policy"]["backend"] == "deterministic"
    assert not b.engine.model.calls
    if tool in {"timer.cancel", "memory.forget"}:
        assert b.engine.store.owner_checks and all(x == ("test",) for x in b.engine.store.owner_checks)


async def test_cover_parser_and_review(monkeypatch):
    # Use the actual shared fixture parser with a read-only synthetic plan.
    room = SimpleNamespace(id="r", name="Salón")
    fixture = SimpleNamespace(entity_id="cover.salon", name="Persiana del salón", kind="cover")
    plan = SimpleNamespace(rooms=[room], fixtures=[fixture], placements=[SimpleNamespace(entity_id=fixture.entity_id, room_id=room.id)])
    monkeypatch.setattr("heyraspi.preferences.load_plan", lambda store: plan)
    monkeypatch.setattr("heyraspi.gateway.plan_simulation.active", lambda fixture: True)
    monkeypatch.setattr("heyraspi.brain.laya_pilot.simulated_covers", lambda engine: {"cover.salon": {"name": "Persiana del salón", "area": "Salón"}})
    b = brain()
    s = session("Baja la persiana del salón al 30 %", "simulation.set")
    data = serialize(state(s.user_text))
    tasks = await b.bind_actions(s, data, "simulation.set")
    assert tasks == [Proposal("simulation.set", {"fixtures": ["cover.salon"], "kind": "cover", "action": "position", "value": 30})]
    await b.approve_plan(s, data, [Node(tasks[0], s.user_text)])
    assert s.routing["write_review"] == "not_required"
    assert not b.engine.model.calls


@pytest.mark.parametrize("text", [
    "No apagues la luz del salón",
    "Imagina que apagas la luz del salón",
    "¿Apaga la luz del salón?",
    "Enciende la luz de la cocina",
    "Apaga todas las luces excepto la del salón",
    "Apaga la luz del salón cuando llegue",
    "Apaga la luz del salón durante cinco minutos",
    "Apaga la luz del salón y dime qué tengo mañana",
    "Escribe «apaga la luz del salón»",
    "Sube la luz del salón un 10 %",
])
def test_unsafe_or_unresolved_request_cannot_be_certified(text):
    b = brain(18)
    s = session(text, "lights.set")
    assert candidate(b.engine, s.identity, text, "lights.set") is None
    wrong = Node(Proposal("lights.set", {"action": "off", "entity_ids": ["light.nodo01"]}), text)
    assert certify(b.engine, s, [wrong])[0] != "matched"


@pytest.mark.parametrize("args", [
    {"action": "on", "entity_ids": ["light.nodo01"]},
    {"action": "off", "entity_ids": ["light.l1"]},
    {"action": "off", "entity_ids": ["light.nodo01", "light.l1"]},
])
async def test_wrong_polarity_or_target_cannot_be_overridden_by_qwen(args):
    b = brain(2, Reviewer(True))
    s = session("Apaga la luz del salón", "lights.set")
    with pytest.raises(Clarify):
        await b.approve_plan(s, serialize(state(s.user_text)), [Node(Proposal("lights.set", args), s.user_text)])
    assert not b.engine.model.calls


async def test_unproved_request_still_uses_reviewer():
    b = brain(1, Reviewer(False))
    s = session("Me vendría bien que hubiera más luz", "lights.set")
    node = Node(Proposal("lights.set", {"action": "on", "entity_ids": ["light.nodo01"]}), s.user_text)
    with pytest.raises(Clarify):
        await b.approve_plan(s, serialize(state(s.user_text)), [node])
    assert s.routing["write_review"] == "rejected"
    assert len(b.engine.model.calls) == 1


async def test_route_recovered_by_qwen_still_reviewed():
    b = brain(1, Reviewer(False))
    s = session("Apaga la luz del salón", "lights.set", source="qwen")
    node = Node(Proposal("lights.set", {"action": "off", "entity_ids": ["light.nodo01"]}), s.user_text)
    with pytest.raises(Clarify):
        await b.approve_plan(s, serialize(state(s.user_text)), [node])
    assert len(b.engine.model.calls) == 1


async def test_complete_plan_and_no_omitted_clause():
    b = brain()
    text = "Apaga la luz del salón y dime qué tengo mañana en la agenda"
    s = session(text, "plan")
    nodes = [Node(Proposal("lights.set", {"action": "off", "entity_ids": ["light.nodo01"]}), "Apaga la luz del salón"),
             Node(Proposal("calendar.agenda", {"period": "tomorrow"}), "dime qué tengo mañana en la agenda")]
    assert certify(b.engine, s, nodes)[0] == "matched"
    assert certify(b.engine, s, nodes[:1])[0] != "matched"
    await b.approve_plan(s, serialize(state(text)), nodes)
    assert s.routing["review_policy"]["reason"] == "complete_multi_step_plan"
    assert not b.engine.model.calls


async def test_condition_requires_exact_sensor_threshold_and_dependency():
    b = brain()
    text = "Si la temperatura del taller supera los 30 grados, apaga la luz del salón"
    s = session(text, "plan")
    read = Node(Proposal("sensor.read", {"entity_id": "sensor.taller"}), "la temperatura del taller supera los 30 grados")
    write = Node(Proposal("lights.set", {"action": "off", "entity_ids": ["light.nodo01"]}), "apaga la luz del salón", after=[0], when=[Condition(0, "temperature", "gt", "30")])
    assert certify(b.engine, s, [read, write])[0] == "matched"
    await b.approve_plan(s, serialize(state(text)), [read, write])
    assert not b.engine.model.calls
    write.when = [Condition(0, "temperature", "lt", "30")]
    assert certify(b.engine, s, [read, write])[0] == "mismatch"
    write.when = [Condition(0, "temperature", "gt", "31")]
    assert certify(b.engine, s, [read, write])[0] == "mismatch"
    write.when = []
    assert certify(b.engine, s, [read, write])[0] == "mismatch"


def test_ambiguous_timer_and_unknown_memory_have_no_literal_certificate():
    b = brain()
    s = session("Cancela el temporizador de diez minutos", "timer.cancel")
    b.engine.store.timers.append({"id": "second", "payload": '{"seconds":600}'})
    assert candidate(b.engine, s.identity, s.user_text, "timer.cancel") is None
    assert candidate(b.engine, s.identity, "Borra el recuerdo número 42", "memory.forget") is None


async def test_stock_literal_query_no_second_model():
    b = brain()
    s = session("Dime cuánto cotiza AAPL en bolsa hoy", "stocks.quote")
    data = serialize(state(s.user_text))
    assert await b.bind_actions(s, data, "stocks.quote") == [Proposal("stocks.quote", {"symbol": "AAPL"})]
    await b.approve_plan(s, data, [Node(Proposal("stocks.quote", {"symbol": "AAPL"}), s.user_text)])
    assert not b.engine.model.calls
    assert s.routing["public_review"][-1]["source"] == "literal_arguments"


def test_write_catalog_is_complete():
    from heyraspi.brain.laya_pilot_contract import FAMILIES
    catalog = {tool for family in FAMILIES.values() for tool in family}
    assert WRITES == {tool for tool in catalog if Node(Proposal(tool, {}), "").writes}
