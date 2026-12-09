import pytest

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity, PolicyError, Proposal
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store


@pytest.mark.asyncio
async def test_switching_lights_and_reading_sensors_without_confirmation(tmp_path):
    store = Store(tmp_path / "test.sqlite")
    gateway = SimulatedGateway()
    gateway.add_node("desk", "Mesa", "Salón")
    light = gateway.entities["light.desk"]
    light["risk"] = 2
    engine = Engine(store, gateway)
    actor = Identity("owner", "admin", "web")
    switch_off = Proposal("device.set_state", {"entity_id": "light.desk", "action": "off"})
    switch_on = Proposal("device.set_state", {"entity_id": "light.desk", "action": "on"})
    try:
        for actor_role, channel in [("guest", "web"), ("member", "telegram_group")]:
            for proposal in (switch_off, switch_on):
                with pytest.raises(PolicyError):
                    await engine.execute(Identity("other", actor_role, channel), proposal)
        for proposal in [
            switch_off,
            switch_on,
            Proposal("lights.set", {"entity_ids": ["light.desk"], "action": "on"}),
            Proposal("lights.set", {"changes": [{"entity_id": "light.desk", "action": "on"}]}),
            Proposal("lights.set", {"entity_ids": ["light.desk"], "action": "off"}),
            Proposal("lights.set", {"changes": [{"entity_id": "light.desk", "action": "off"}]}),
            Proposal("sensor.read", {"entity_id": "sensor.desk"}),
        ]:
            override = 2 if proposal.tool == "sensor.read" else None
            reply = await engine.execute(actor, proposal, risk=override)
            assert reply["state"] == "APPLIED", reply
        inferred = await engine.execute(actor, switch_off, risk=2)
        assert inferred["state"] == "AWAITING_CONFIRMATION"
        inferred_on = await engine.execute(actor, switch_on, risk=2)
        assert inferred_on["state"] == "AWAITING_CONFIRMATION"
    finally:
        store.close()
