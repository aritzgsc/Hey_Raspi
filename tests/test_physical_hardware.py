import asyncio
import json

import pytest

from heyraspi.gateway.mqtt import MQTTGateway
from heyraspi.memory.store import now


def test_sensor_only_rejects_simulated_and_retained_values():
    gateway = MQTTGateway("127.0.0.1", 1883, "unused")
    gateway.add_physical_node("n", "Módulo", "Estudio", light=False, sensor=True)
    assert set(gateway.entities) == {"sensor.n"}
    sensor = gateway.entities["sensor.n"]
    topic = "heyraspi/v1/nodes/n/telemetry/sensor"
    sample = {"temperature": 21.3, "humidity": 53, "ts": now()}
    gateway.receive_packet("heyraspi/v1/nodes/n/availability", b"online", False)
    gateway.receive_packet(topic, json.dumps({**sample, "simulated": True}).encode(), False)
    gateway.receive_packet(topic, json.dumps(sample).encode(), True)
    assert not sensor["state"]
    gateway.receive_packet(topic, json.dumps(sample).encode(), False)
    assert sensor["state"] == sample
    assert sensor["simulated"] is False
    gateway.receive_packet("heyraspi/v1/nodes/n/availability", b"offline", False)
    assert not sensor["state"]


@pytest.mark.asyncio
async def test_real_light_accepts_only_live_matching_ack():
    gateway = MQTTGateway("127.0.0.1", 1883, "unused")
    gateway.add_physical_node("n", "Módulo", "Estudio", light=True, sensor=False)
    assert set(gateway.entities) == {"light.n"}
    assert "set_brightness" not in gateway.entities["light.n"]["capabilities"]
    ack = asyncio.get_running_loop().create_future()
    gateway.pending["request"] = ("n", "light.n", ack)
    packet = {
        "cmd_id": "request",
        "result": "ok",
        "state": {"on": True, "brightness": 100},
        "ts": now(),
    }
    encoded = json.dumps(packet).encode()
    topic = "heyraspi/v1/nodes/n/ack/light"
    gateway.receive_packet("heyraspi/v1/nodes/n/availability", b"online", False)
    gateway.receive_packet(topic, encoded, True)
    gateway.receive_packet(topic, json.dumps({**packet, "cmd_id": "other"}).encode(), False)
    assert not ack.done()
    gateway.receive_packet(topic, encoded, False)
    assert (await ack)["simulated"] is False


@pytest.mark.asyncio
async def test_enrollment_admin_only_and_persists_exact_capabilities(tmp_path, monkeypatch):
    from heyraspi.core.engine import Engine
    from heyraspi.core.models import Identity, PolicyError, Proposal
    from heyraspi.core.rpc import CoreServer
    from heyraspi.gateway.physical import PhysicalNode
    from heyraspi.gateway.runtime import BrokerRuntime
    from heyraspi.memory.store import Store

    store = Store(tmp_path / "home.sqlite")
    gateway = MQTTGateway("127.0.0.1", 1883, "unused")
    runtime = BrokerRuntime(tmp_path, tmp_path, "192.168.10.11")
    runtime.gateway = gateway
    runtime.port = 1883
    runtime.credentials = {}

    async def reload():
        return None

    monkeypatch.setattr(runtime, "reload_credentials", reload)
    engine = Engine(store, gateway)
    service = CoreServer(engine, "test")
    service.physical_runtime = runtime
    light = PhysicalNode(node_id="lamp", name="Luz", area="Estudio", light=True)
    sensor = PhysicalNode(node_id="dht", name="Sensor", area="Estudio", sensor=True)
    admin = Identity("owner", "admin", "web")
    try:
        with pytest.raises(PolicyError):
            await service.enroll_physical(Identity("mem", "member", "web"), light)
        first = await service.enroll_physical(admin, light)
        assert await service.enroll_physical(admin, light) == first
        second = await service.enroll_physical(admin, sensor)
        assert first["password"] != second["password"]
        assert {row["id"] for row in store.rows("SELECT id FROM entity")} == {
            "light.lamp",
            "sensor.dht",
        }
        assert {row["adapter"] for row in store.rows("SELECT adapter FROM device")} == {
            "mqtt_physical"
        }
        with pytest.raises(PolicyError, match="solo admite"):
            engine.validate_call(
                admin,
                Proposal(
                    "device.set_state",
                    {
                        "entity_id": "light.lamp",
                        "action": "set_brightness",
                        "value": 20,
                    },
                ),
            )
        result = await engine.execute(admin, Proposal("sensor.read", {"entity_id": "sensor.dht"}))
        assert result["error"] == "OFFLINE"
    finally:
        store.close()
