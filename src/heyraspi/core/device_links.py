"""Vinculación de un equipo del plano a una entidad física registrada."""

import json
import secrets

from heyraspi.preferences import PlanFixture, load_plan, validate_plan


def stored_entity(store, entity_id):
    rows = store.rows(
        """SELECT e.*,d.adapter FROM entity e JOIN device d ON d.id=e.device_id
           WHERE e.id=? AND d.revoked_at IS NULL""",
        (entity_id,),
    )
    return rows[0] if rows else None


def move_scene_references(store, previous_id, target):
    if target["class"] != "light":
        return
    for scene in store.rows("SELECT id,changes FROM light_scene"):
        previous = json.loads(scene["changes"])
        if not any(change["entity_id"] == previous_id for change in previous):
            continue
        duplicate = any(change["entity_id"] == target["id"] for change in previous)
        changes = []
        for change in previous:
            if change["entity_id"] == previous_id:
                if duplicate:
                    continue
                change = {**change, "entity_id": target["id"]}
                if change["action"] == "set_brightness" and "brightness" not in json.loads(
                    target["capabilities"]
                ):
                    if change["value"] in {0, 100}:
                        change = {
                            "entity_id": target["id"],
                            "action": "on" if change["value"] else "off",
                        }
            changes.append(change)
        store.db.execute(
            "UPDATE light_scene SET changes=? WHERE id=?", (json.dumps(changes), scene["id"])
        )


def link_simulated(store, actor, source_id, target_id):
    with store.lock, store.db:
        store.db.execute("BEGIN IMMEDIATE")
        plan = load_plan(store)
        previous = stored_entity(store, source_id)
        replaced = store.rows(
            "SELECT fixture_id FROM simulated_replacement WHERE entity_id=?", (source_id,)
        )
        fixture = next(
            (
                f
                for f in plan.fixtures
                if f.entity_id == source_id
                or f.linked_id == source_id
                or (replaced and f.entity_id == replaced[0]["fixture_id"])
            ),
            None,
        )
        if previous is None and fixture is None:
            raise KeyError(source_id)
        if previous is not None and previous["adapter"] != "simulated":
            raise ValueError("El equipo de origen debe ser simulado.")
        target = stored_entity(store, target_id)
        kind = fixture.kind if fixture else previous["class"]
        if not target or target["adapter"] == "simulated" or target["class"] != kind:
            raise ValueError("Elige un equipo real registrado y del mismo tipo.")
        if fixture is not None and fixture.linked_id == target_id:
            return fixture, source_id if previous else None
        if replaced or (fixture and fixture.panel_url):
            raise ValueError("El equipo de origen ya no está en modo simulado.")

        if fixture is not None and fixture.linked_id:
            previous = stored_entity(store, fixture.linked_id)
            if not previous or previous["adapter"] != "simulated":
                raise ValueError("El equipo ya está vinculado a otro dispositivo real.")

        if any(f.linked_id == target_id for f in plan.fixtures):
            raise ValueError("Ese equipo real ya está vinculado en el plano.")

        if fixture is None:
            fixture = PlanFixture(
                entity_id="fixture." + secrets.token_hex(8), name=previous["name"], kind=kind
            )
            plan.fixtures.append(fixture)
        fixture.simulate = False
        fixture.linked_id = target_id

        related = {source_id, fixture.entity_id, target_id}
        if previous:
            related.add(previous["id"])
        pins = {pin.entity_id: pin for pin in plan.placements if pin.entity_id in related}
        placement = pins.get(fixture.entity_id) or pins.get(source_id)
        if placement is None and previous:
            placement = pins.get(previous["id"])
        placement = placement or pins.get(target_id)
        plan.placements = [pin for pin in plan.placements if pin.entity_id not in related]
        if placement:
            plan.placements.append(placement.model_copy(update={"entity_id": fixture.entity_id}))
        validate_plan(store, plan)

        if previous:
            store.db.execute(
                "INSERT INTO simulated_replacement VALUES(?,?)", (previous["id"], fixture.entity_id)
            )
        old_control = (
            previous["id"] if previous else f"{kind}.plan_{fixture.entity_id.split('.', 1)[1]}"
        )
        move_scene_references(store, old_control, target)
        store.db.execute(
            "INSERT INTO setting VALUES('home.plan',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (plan.model_dump_json(),),
        )
        store.audit(
            actor.person_id,
            "web",
            "home.device.linked",
            {
                "source": source_id,
                "fixture_id": fixture.entity_id,
                "target": target_id,
            },
        )
        return fixture, previous["id"] if previous else None
