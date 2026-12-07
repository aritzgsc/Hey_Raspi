"""Simulaciones del plano. Nunca envían tráfico al adaptador de hardware."""

import json

from heyraspi.memory.store import now
from heyraspi.preferences import load_plan

DEFAULTS: dict[str, dict[str, bool | int | float]] = {
    "light": {"on": False, "brightness": 0},
    "cover": {"position": 100},
    "sensor": {"temperature": 21.5, "humidity": 46},
    "tv": {"on": False, "volume": 35},
    "speaker": {"playing": False, "volume": 35},
}


def active(fixture):
    return fixture.simulate and not fixture.linked_id and not fixture.panel_url


def states(store, plan):
    saved = {r["fixture"]: r for r in store.rows("SELECT * FROM plan_simulation")}
    result = {}
    for f in plan.fixtures:
        if active(f):
            row = saved.get(f.entity_id)
            result[f.entity_id] = (
                json.loads(row["state"])
                if row and row["kind"] == f.kind
                else dict(DEFAULTS[f.kind])
            )
    return result


def refresh(engine, plan=None):
    plan = plan or load_plan(engine.store)
    values = states(engine.store, plan)
    gateway = engine.gateway.entities
    rooms = {r.id: r.name for r in plan.rooms}
    areas = {p.entity_id: rooms.get(p.room_id, "") for p in plan.placements}
    linked_names = {f.linked_id: f.name for f in plan.fixtures if f.linked_id}
    for key, entity in gateway.items():
        if key in linked_names:
            entity["plan_name"] = linked_names[key]
        else:
            entity.pop("plan_name", None)
    current = set()
    for f in plan.fixtures:
        if f.entity_id not in values or f.kind not in {"light", "sensor"}:
            continue
        key = f.kind + ".plan_" + f.entity_id.split(".", 1)[1]
        current.add(key)
        gateway[key] = {
            "entity_id": key,
            "fixture_id": f.entity_id,
            "device_id": f.entity_id,
            "name": f.name,
            "area": areas.get(f.entity_id, ""),
            "class_": f.kind,
            "availability": "online",
            "simulated": True,
            "risk": 1 if f.kind == "light" else 0,
            "capabilities": ["on_off", "brightness"]
            if f.kind == "light"
            else ["temperature", "humidity"],
            "state": values[f.entity_id],
        }
    for key in [k for k, e in gateway.items() if e.get("fixture_id") and k not in current]:
        del gateway[key]


def change(store, fixture_id, action, value=None, *, expected_kind=None):
    return change_many(store, [fixture_id], action, value, expected_kind=expected_kind)[fixture_id]


def change_many(store, ids, action, value=None, *, expected_kind):
    with store.lock, store.db:
        store.db.execute("BEGIN IMMEDIATE")
        plan = load_plan(store)
        fixtures = {f.entity_id: f for f in plan.fixtures if active(f)}
        if any(
            key not in fixtures or (expected_kind and fixtures[key].kind != expected_kind)
            for key in ids
        ):
            raise ValueError("La vinculación ha cambiado. Abre de nuevo el dispositivo.")
        saved = states(store, plan)
        return {key: _change(store, fixtures[key], saved[key], action, value) for key in ids}


def _change(store, f, state, action, value):
    fixture_id = f.entity_id
    if action == "get":
        return state
    if action in {"on", "off"} and f.kind in {"light", "tv"} and value is None:
        state["on"] = action == "on"
        if f.kind == "light":
            state["brightness"] = (state.get("brightness") or 100) if state["on"] else 0
    elif action in {"play", "pause"} and f.kind == "speaker" and value is None:
        state["playing"] = action == "play"
    elif (f.kind, action) in {
        ("light", "set_brightness"),
        ("cover", "position"),
        ("tv", "volume"),
        ("speaker", "volume"),
        ("sensor", "temperature"),
    }:
        if type(value) not in {float, int}:
            raise ValueError("Indica un valor numérico.")
        if action == "temperature":
            if not -40 <= value <= 70:
                raise ValueError("La temperatura debe estar entre −40 y 70 °C.")
            state["temperature"] = round(value, 1)
        else:
            if not 0 <= value <= 100 or value != int(value):
                raise ValueError("El porcentaje debe ser un entero entre 0 y 100.")
            if action == "set_brightness":
                state.update(brightness=int(value), on=value > 0)
            else:
                state[action] = int(value)
    else:
        raise ValueError("Esta acción no corresponde al dispositivo.")
    state["ts"] = now()
    store.db.execute(
        "INSERT OR REPLACE INTO plan_simulation VALUES(?,?,?)",
        (fixture_id, f.kind, json.dumps(state)),
    )
    return state


async def command(engine, entity_id, action, value, cmd_id):
    entity = engine.gateway.entities.get(entity_id, {})
    if fixture_id := entity.get("fixture_id"):
        state = change(engine.store, fixture_id, action, value, expected_kind=entity["class_"])
        entity["state"] = state
        return {"cmd_id": cmd_id, "result": "ok", "simulated": True, "state": state}
    return await engine.gateway.command(entity_id, action, value, cmd_id)
