import asyncio
import contextlib
import json
import queue
import re
import secrets
import shutil
import subprocess
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt

from heyraspi.gateway.protocol import COMMAND_MAX_AGE_S, fresh, timestamp, valid_state
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import now


def prepare_broker(
    directory: Path,
    binaries: Path,
    port: int = 18883,
    lan_host: str | None = None,
    *,
    credentials: dict[str, str] | None = None,
) -> tuple[Path, dict[str, str]]:
    listeners = f"listener {port} 127.0.0.1\n"
    if lan_host is not None:
        address = IPv4Address(lan_host)
        if not any(
            address in IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        ):
            raise ValueError("MQTT físico requiere una IPv4 privada de la Raspberry")
        listeners += f"listener {port} {address}\n"
    directory.mkdir(parents=True, exist_ok=True)
    secrets_file = directory / "credentials.json"
    if credentials is None:
        credentials = (
            json.loads(secrets_file.read_text(encoding="utf-8"))
            if secrets_file.exists()
            else {u: secrets.token_urlsafe(32) for u in ["gateway", "desk"]}
        )
    passwords = directory / "passwords.pending"
    suffix = ".exe" if (binaries / "mosquitto_passwd.exe").exists() else ""
    password_tool = binaries / ("mosquitto_passwd" + suffix)
    if not password_tool.is_file():
        located = shutil.which("mosquitto_passwd")
        if located:
            password_tool = Path(located)
    if not password_tool.is_file():
        raise FileNotFoundError("No se encuentra mosquitto_passwd junto a Mosquitto ni en PATH")
    secrets_pending = directory / "credentials.pending"
    try:
        passwords.touch(mode=0o600, exist_ok=True)
        passwords.chmod(0o600)
        passwords.write_text(
            "".join(f"{user}:{pw}\n" for user, pw in credentials.items()), encoding="utf-8"
        )
        subprocess.run(  # noqa: S603 -- Ejecutable local configurado, sin shell.
            [str(password_tool.resolve()), "-U", str(passwords.resolve())],
            check=True,
            capture_output=True,
            timeout=10,
        )
        secrets_pending.touch(mode=0o600, exist_ok=True)
        secrets_pending.chmod(0o600)
        secrets_pending.write_text(json.dumps(credentials), encoding="utf-8")
        secrets_pending.replace(secrets_file)
        passwords.replace(directory / "passwords")
    finally:
        passwords.unlink(missing_ok=True)
        secrets_pending.unlink(missing_ok=True)
    passwords = directory / "passwords"
    acl = directory / "acl"
    acl.write_text(
        "user gateway\ntopic read heyraspi/v1/nodes/#\ntopic write heyraspi/v1/nodes/+/cmd/#\n\npattern read heyraspi/v1/nodes/%u/cmd/#\npattern write heyraspi/v1/nodes/%u/state/#\npattern write heyraspi/v1/nodes/%u/ack/#\npattern write heyraspi/v1/nodes/%u/telemetry/#\npattern write heyraspi/v1/nodes/%u/availability\n",
        encoding="utf-8",
    )
    config = directory / "mosquitto.conf"
    config.write_text(
        f"{listeners}allow_anonymous false\npassword_file {passwords.resolve().as_posix()}\nacl_file {acl.resolve().as_posix()}\npersistence false\nmax_packet_size 16384\n",
        encoding="utf-8",
    )
    return config, credentials


class MQTTGateway(SimulatedGateway):
    def __init__(self, host: str, port: int, password: str):
        super().__init__()
        self.host, self.port = host, port
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id="heyraspi-gw-" + secrets.token_hex(4)
        )
        self.client.username_pw_set("gateway", password)
        self.client.reconnect_delay_set(1, 30)
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message
        self.pending: dict[str, tuple[str, str, asyncio.Future[dict[str, Any]]]] = {}
        self.loop: Any = None
        self.connected: Any = None
        self.state_observer: Callable[[dict[str, Any]], None] | None = None

    def add_physical_node(
        self, node_id: str, name: str, area: str, *, light: bool, sensor: bool
    ) -> None:
        for enabled, kind, capabilities in (
            (light, "light", ["on_off"]),
            (sensor, "sensor", ["temperature", "humidity"]),
        ):
            if enabled:
                key = f"{kind}.{node_id}"
                self.entities.setdefault(
                    key,
                    {
                        "entity_id": key,
                        "device_id": node_id,
                        "class_": kind,
                        "name": name,
                        "area": area,
                        "capabilities": capabilities,
                        "simulated": False,
                        "availability": "offline",
                        "state": {},
                    },
                )

    def publish_change(self, entity: dict[str, Any]) -> None:
        if self.state_observer and not entity["simulated"]:
            self.state_observer(
                {
                    "entity_id": entity["entity_id"],
                    "state": dict(entity["state"]),
                    "availability": entity["availability"],
                }
            )

    def set_availability(self, entity: dict[str, Any], status: str) -> None:
        if entity["availability"] != status:
            entity["availability"] = status
            if status == "offline" and not entity["simulated"]:
                entity["state"] = {}
            self.publish_change(entity)

    def set_snapshot(self, entity: dict[str, Any], data: dict[str, Any]) -> None:
        previous = timestamp(entity["state"].get("ts"))
        observed = timestamp(data.get("ts"))
        if (
            observed is not None
            and (previous is None or observed >= previous)
            and data != entity["state"]
        ):
            entity["state"] = data
            self.publish_change(entity)

    def add_node(
        self, node_id: str, name: str, area: str, *, kinds: set[str] | None = None
    ) -> None:
        super().add_node(node_id, name, area, kinds=kinds)
        for entity in self.entities.values():
            if entity["device_id"] == node_id:
                entity["availability"] = "offline"
                entity["state"] = {}

    def on_connect(self, client, userdata, flags, reason, properties):
        if reason == 0:
            client.subscribe("heyraspi/v1/nodes/#", qos=1)

            def connected():
                if not self.connected.done():
                    self.connected.set_result(True)

            self.loop.call_soon_threadsafe(connected)

    def on_disconnect(self, client, userdata, flags, reason, properties):
        self.loop.call_soon_threadsafe(self.mark_offline)

    def mark_offline(self) -> None:
        for entity in self.entities.values():
            self.set_availability(entity, "offline")
        for _, _, future in self.pending.values():
            if not future.done():
                future.set_exception(ConnectionError("El broker MQTT se ha desconectado"))

    def on_message(self, client, userdata, message):
        if len(message.payload) <= 8192:
            self.loop.call_soon_threadsafe(
                self.receive_packet, message.topic, message.payload, message.retain
            )

    def receive_packet(self, topic: str, payload: bytes, retained: bool) -> None:
        parts = topic.split("/")
        if len(parts) not in {5, 6} or parts[:3] != ["heyraspi", "v1", "nodes"]:
            return
        node_id, kind = parts[3:5]
        if kind == "availability" and len(parts) == 5:
            if payload in {b"online", b"offline"}:
                for sibling in self.entities.values():
                    if sibling["device_id"] == node_id:
                        self.set_availability(sibling, payload.decode("ascii"))
                if payload == b"offline":
                    for expected, _, future in self.pending.values():
                        if expected == node_id and not future.done():
                            future.set_exception(ConnectionError("El nodo está desconectado"))
            return
        if len(parts) != 6:
            return
        entity_kind = parts[5]
        entity_id = entity_kind + "." + node_id
        entity = self.entities.get(entity_id)
        if entity is None:
            return
        try:
            data = json.loads(payload)
        except (ValueError, UnicodeError, RecursionError):
            return
        if not isinstance(data, dict):
            return
        simulated = entity["simulated"]
        if not simulated and entity["availability"] != "online":
            return
        if kind in {"state", "telemetry"}:
            expected = "telemetry" if entity_kind == "sensor" else "state"
            if (
                (simulated or kind == expected)
                and valid_state(data, entity_kind, simulated=simulated)
                and (kind != "telemetry" or (not retained and fresh(data.get("ts"), 30)))
                and (simulated or fresh(data.get("ts"), float("inf")))
                and (simulated or entity_kind != "light" or data["brightness"] in {0, 100})
            ):
                self.set_snapshot(entity, data)
            return
        if kind != "ack" or retained or not fresh(data.get("ts"), COMMAND_MAX_AGE_S):
            return
        cmd_id = data.get("cmd_id")
        if not isinstance(cmd_id, str) or cmd_id not in self.pending:
            return
        expected_node, expected_entity, future = self.pending[cmd_id]
        if (
            node_id != expected_node
            or entity_id != expected_entity
            or data.get("result") != "ok"
            or future.done()
        ):
            return
        state = data.get("state")
        if not valid_state(state, entity_kind, require_timestamp=False, simulated=simulated):
            return
        if not simulated and (entity_kind != "light" or state["brightness"] not in {0, 100}):
            return
        state = {**state, "ts": state.get("ts", data["ts"])}
        if not simulated and not fresh(state["ts"], COMMAND_MAX_AGE_S):
            return
        self.set_snapshot(entity, state)
        future.set_result({**data, "state": state, "simulated": simulated})

    async def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.connected = self.loop.create_future()
        await asyncio.to_thread(self.client.connect, self.host, self.port, 10)
        self.client.loop_start()
        await asyncio.wait_for(self.connected, 3)

    async def command(
        self, entity_id: str, action: str, value: int | None, cmd_id: str
    ) -> dict[str, Any]:
        entity = self.entities[entity_id]
        if entity["availability"] != "online":
            raise ConnectionError("Nodo sin conexión")
        if not entity["simulated"] and (
            entity["class_"] != "light" or action not in {"on", "off", "get"}
        ):
            raise ValueError("El nodo físico no admite esta acción")
        future = asyncio.get_running_loop().create_future()
        self.pending[cmd_id] = (entity["device_id"], entity_id, future)
        try:
            payload = {"cmd_id": cmd_id, "action": action, "value": value, "ts": now()}
            result = self.client.publish(
                f"heyraspi/v1/nodes/{entity['device_id']}/cmd/{entity['class_']}",
                json.dumps(payload),
                qos=1,
                retain=False,
            )
            if result.rc != mqtt.MQTT_ERR_SUCCESS:
                raise ConnectionError("No se pudo enviar la orden")
            return await future
        finally:
            self.pending.pop(cmd_id, None)

    async def close(self) -> None:
        self.client.disconnect()
        await asyncio.to_thread(self.client.loop_stop)


class MQTTNode:
    def __init__(
        self,
        node_id: str,
        host: str,
        port: int,
        password: str,
        latency: float = 0.01,
        telemetry_interval: float = 5,
    ):
        if not re.fullmatch(r"[a-z0-9_]{1,40}", node_id):
            raise ValueError("Identificador de nodo no válido")
        self.node_id, self.host, self.port = node_id, host, port
        self.latency = min(max(latency, 0), 5)
        self.telemetry_interval = min(max(telemetry_interval, 0.1), 60)
        self.state: dict[str, Any] = {"on": False, "brightness": 0, "ts": now()}
        self.drop_ack = False
        self.seen: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=16)
        self.stop = threading.Event()
        self.connected = threading.Event()
        self.base = "heyraspi/v1/nodes/" + node_id
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id=node_id + "-" + secrets.token_hex(4)
        )
        self.client.username_pw_set(node_id, password)
        self.client.will_set(self.base + "/availability", "offline", qos=1, retain=True)
        self.client.reconnect_delay_set(1, 30)
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        self.worker = threading.Thread(target=self.work, daemon=True)

    def on_connect(self, client, userdata, flags, reason, properties):
        if reason == 0:
            client.subscribe(self.base + "/cmd/#", qos=1)
            client.publish(self.base + "/availability", "online", qos=1, retain=True)
            client.publish(self.base + "/state/light", json.dumps(self.state), qos=1, retain=True)
            self.publish_sensor()
            self.connected.set()

    def publish_sensor(self) -> None:
        self.client.publish(
            self.base + "/telemetry/sensor",
            json.dumps({"temperature": 21.5, "humidity": 46.0, "ts": now(), "simulated": True}),
            qos=0,
        )

    def on_message(self, client, userdata, message):
        if (
            message.retain
            or message.topic != self.base + "/cmd/light"
            or len(message.payload) > 4096
        ):
            return
        try:
            data = json.loads(message.payload)
            if not isinstance(data, dict) or set(data) - {"cmd_id", "action", "value", "ts"}:
                return
            if not re.fullmatch(r"[a-f0-9]{32}", data.get("cmd_id", "")) or data.get(
                "action"
            ) not in {"on", "off", "set_brightness", "get"}:
                return
            if data["action"] == "set_brightness" and (
                type(data.get("value")) is not int or not 0 <= data["value"] <= 100
            ):
                return
            if data["action"] != "set_brightness" and data.get("value") is not None:
                return
            if not fresh(data.get("ts"), COMMAND_MAX_AGE_S):
                return
            self.queue.put_nowait(data)
        except (ValueError, TypeError, queue.Full, RecursionError):
            return

    def work(self) -> None:
        next_report = time.monotonic() + self.telemetry_interval
        while not self.stop.is_set():
            if time.monotonic() >= next_report:
                if self.client.is_connected():
                    self.publish_sensor()
                next_report = time.monotonic() + self.telemetry_interval
            try:
                data = self.queue.get(timeout=min(0.2, max(0.001, next_report - time.monotonic())))
            except queue.Empty:
                continue
            if not fresh(data.get("ts"), COMMAND_MAX_AGE_S):
                continue
            cmd_id = data["cmd_id"]
            if cmd_id in self.seen:
                ack = self.seen[cmd_id]
            else:
                if self.stop.wait(self.latency):
                    break
                if not fresh(data.get("ts"), COMMAND_MAX_AGE_S):
                    continue
                action = data["action"]
                if action in {"on", "off"}:
                    self.state.update(on=action == "on", brightness=100 if action == "on" else 0)
                elif action == "set_brightness":
                    self.state.update(on=data["value"] > 0, brightness=data["value"])
                self.state["ts"] = now()
                ack = {"cmd_id": cmd_id, "result": "ok", "state": dict(self.state), "ts": now()}
                self.seen[cmd_id] = ack
                if len(self.seen) > 16:
                    self.seen.popitem(last=False)
                self.client.publish(
                    self.base + "/state/light", json.dumps(self.state), qos=1, retain=True
                )
            if not self.drop_ack:
                self.client.publish(self.base + "/ack/light", json.dumps(ack), qos=1)

    def start(self) -> None:
        self.client.connect(self.host, self.port, 10)
        self.client.loop_start()
        self.worker.start()
        if not self.connected.wait(3):
            self.close()
            raise ConnectionError("El nodo no pudo autenticarse")

    def close(self) -> None:
        self.stop.set()
        if self.client.is_connected():
            with contextlib.suppress(RuntimeError, ValueError):
                self.client.publish(
                    self.base + "/availability", "offline", qos=1, retain=True
                ).wait_for_publish(timeout=1)
        self.client.disconnect()
        self.client.loop_stop()
        if self.worker.is_alive():
            self.worker.join(1)
