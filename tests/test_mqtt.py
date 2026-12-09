import asyncio
import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from heyraspi.gateway.mqtt import MQTTGateway, MQTTNode, prepare_broker
from heyraspi.gateway.runtime import BrokerRuntime


@pytest.mark.asyncio
async def test_real_mosquitto_applied_and_timeout_and_acl(tmp_path, unused_tcp_port):
    executable = Path(".local/mosquitto/mosquitto.exe")
    if not executable.exists():
        found = shutil.which("mosquitto")
        if not found:
            pytest.skip("Mosquitto no está instalado")
        executable = Path(found)
    config, credentials = prepare_broker(tmp_path, executable.parent, port=unused_tcp_port)
    with (tmp_path / "broker.log").open("w") as log:
        broker = subprocess.Popen(
            [str(executable.resolve()), "-c", str(config)], stdout=log, stderr=log
        )
        gateway = None
        node = None
        try:
            await asyncio.sleep(0.3)
            gateway = MQTTGateway("127.0.0.1", unused_tcp_port, credentials["gateway"])
            gateway.add_node("desk", "Escritorio", "Estudio")
            await gateway.start()
            node = MQTTNode(
                "desk", "127.0.0.1", unused_tcp_port, credentials["desk"], telemetry_interval=0.15
            )
            await asyncio.to_thread(node.start)
            for _ in range(30):
                if gateway.entities["light.desk"]["availability"] == "online":
                    break
                await asyncio.sleep(0.05)
            assert gateway.entities["light.desk"]["availability"] == "online"
            async with asyncio.timeout(2):
                while not gateway.entities["sensor.desk"]["state"]:
                    await asyncio.sleep(0.025)
                initial = gateway.entities["sensor.desk"]["state"]["ts"]
                while gateway.entities["sensor.desk"]["state"]["ts"] == initial:
                    await asyncio.sleep(0.025)
            result = await asyncio.wait_for(gateway.command("light.desk", "on", None, "a" * 32), 2)
            assert result["state"]["on"] is True
            assert result["cmd_id"] == "a" * 32
            node.drop_ack = True
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(gateway.command("light.desk", "off", None, "b" * 32), 0.2)
            assert node.state["on"] is False
            node.drop_ack = False
            expired = (datetime.now(UTC) - timedelta(minutes=2)).isoformat()
            gateway.client.publish(
                "heyraspi/v1/nodes/desk/cmd/light",
                json.dumps({"cmd_id": "c" * 32, "action": "on", "value": None, "ts": expired}),
                qos=1,
            )
            readback = await asyncio.wait_for(
                gateway.command("light.desk", "get", None, "d" * 32), 2
            )
            assert readback["state"]["on"] is False
            gateway.add_node("other", "Otra luz", "Otra habitación")
            node.client.publish(
                "heyraspi/v1/nodes/other/state/light",
                json.dumps({"on": True, "brightness": 100, "ts": datetime.now(UTC).isoformat()}),
                qos=1,
            )
            await asyncio.sleep(0.1)
            assert gateway.entities["light.other"]["state"] == {}
        finally:
            if node:
                node.close()
            if gateway:
                await gateway.close()
            broker.terminate()
            await asyncio.to_thread(broker.wait, 3)


def test_disconnected_node_can_close_safely():
    node = MQTTNode("desk", "127.0.0.1", 9, "test-only")
    node.close()
    node.close()


async def test_broker_publishes_last_will_when_node_process_dies(tmp_path):
    runtime = BrokerRuntime(Path.cwd(), tmp_path)
    if not runtime.executable.exists():
        pytest.skip("Mosquitto no está instalado")
    try:
        gateway = await runtime.start()
        gateway.add_node("desk", "Escritorio", "Estudio")
        await runtime.provision("desk")
        assert gateway.entities["light.desk"]["availability"] == "online"
        node = runtime.nodes["desk"]
        node.kill()
        await asyncio.to_thread(node.wait, 3)
        async with asyncio.timeout(3):
            while gateway.entities["light.desk"]["availability"] != "offline":
                await asyncio.sleep(0.05)
    finally:
        await runtime.close()
