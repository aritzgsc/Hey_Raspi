import pytest

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity, Proposal
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store


@pytest.mark.parametrize("tool", ["lights.set", "device.set_state"])
async def test_on_off_does_not_send_a_model_default_as_a_brightness(tool, tmp_path):
    class ContractNode(SimulatedGateway):
        async def command(self, entity_id, action, value, cmd_id):
            if action in {"on", "off"}:
                assert value is None, "MQTT no acepta brillo en una orden absoluta on/off"
            return await super().command(entity_id, action, value, cmd_id)

    store = Store(tmp_path / "wire.sqlite")
    gateway = ContractNode()
    gateway.add_node("desk", "Escritorio", "Estudio")
    engine = Engine(store, gateway)
    identity = Identity("voice_local", "voice_local", "voice")
    try:
        destination = (
            {"entity_ids": ["light.desk"]} if tool == "lights.set" else {"entity_id": "light.desk"}
        )
        result = await engine.execute(
            identity, Proposal(tool, {**destination, "action": "on", "value": 0})
        )
        assert result["state"] == "APPLIED"
        assert gateway.entities["light.desk"]["state"]["on"]
        result = await engine.execute(
            identity, Proposal(tool, {**destination, "action": "set_brightness", "value": 0})
        )
        assert result["state"] == "APPLIED"
        assert gateway.entities["light.desk"]["state"]["brightness"] == 0
        assert not gateway.entities["light.desk"]["state"]["on"]
        assert store.verify_audit()
    finally:
        store.close()
