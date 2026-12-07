import asyncio
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from heyraspi.gateway.mqtt import MQTTGateway, prepare_broker

if TYPE_CHECKING:
    from heyraspi.memory.store import Store


class BrokerRuntime:
    """Broker del proyecto con escucha en LAN opcional para nodos físicos."""

    def __init__(self, root: Path, data: Path, lan_host: str | None = None):
        self.lan_host = lan_host
        self.root, self.data = root, data / "mqtt"
        self.binaries = (
            root / ".local/mosquitto"
            if os.name == "nt"
            else Path(shutil.which("mosquitto") or "/usr/sbin/mosquitto").parent
        )
        self.executable = self.binaries / ("mosquitto.exe" if os.name == "nt" else "mosquitto")
        self.nodes: dict[str, subprocess.Popen] = {}
        self.broker: subprocess.Popen | None = None
        self.gateway: MQTTGateway | None = None
        self.log: TextIO | None = None

    async def start(self, store: "Store | None" = None) -> MQTTGateway:
        if not self.executable.exists():
            raise RuntimeError(
                "Instala Mosquitto para el entorno de desarrollo o elige explícitamente HEYRASPI_TRANSPORT=memory para pruebas con doble"
            )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = 1883 if self.lan_host else sock.getsockname()[1]
        config, self.credentials = await asyncio.to_thread(
            prepare_broker, self.data, self.binaries, self.port, self.lan_host
        )
        self.log = (self.data / "broker.log").open("a", encoding="utf-8")
        self.broker = subprocess.Popen(  # noqa: S603 -- Ejecutable local configurado, argumentos separados y sin shell.
            [str(self.executable), "-c", str(config)],
            stdout=self.log,
            stderr=self.log,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        await asyncio.sleep(0.3)
        self.gateway = MQTTGateway("127.0.0.1", self.port, self.credentials["gateway"])
        if self.lan_host and store is not None:
            for row in store.rows(
                """SELECT d.id,d.name,d.area,e.class FROM device d JOIN entity e
                   ON e.device_id=d.id WHERE d.revoked_at IS NULL AND d.adapter='mqtt_physical'"""
            ):
                self.gateway.add_physical_node(
                    row["id"],
                    row["name"],
                    row["area"],
                    light=row["class"] == "light",
                    sensor=row["class"] == "sensor",
                )
        await self.gateway.start()
        return self.gateway

    async def provision(self, node_id: str) -> None:
        if self.broker is None or self.gateway is None:
            raise RuntimeError("El broker no está iniciado")
        if node_id in self.nodes and self.nodes[node_id].poll() is None:
            return
        self.credentials[node_id] = self.credentials.get(node_id) or secrets.token_urlsafe(32)
        await self.reload_credentials()
        await asyncio.sleep(0.1)
        config = self.data / (node_id + ".json")
        config.write_text(
            json.dumps(
                {
                    "node_id": node_id,
                    "host": "127.0.0.1",
                    "port": self.port,
                    "password": self.credentials[node_id],
                }
            ),
            encoding="utf-8",
        )
        config.chmod(0o600)
        process = subprocess.Popen(  # noqa: S603 -- Ejecutable local configurado, argumentos separados y sin shell.
            [
                sys.executable,
                str(self.root / "simulators/node_sim/run.py"),
                "--config",
                str(config),
            ],
            stdout=self.log,
            stderr=self.log,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        self.nodes[node_id] = process
        entities = [
            entity for entity in self.gateway.entities.values() if entity["device_id"] == node_id
        ]
        for _ in range(60):
            if entities and all(
                entity["availability"] == "online"
                and (entity["class_"] != "sensor" or entity["state"])
                for entity in entities
            ):
                return
            if process.poll() is not None:
                break
            await asyncio.sleep(0.05)
        raise ConnectionError("El nodo simulado no pudo conectarse al broker")

    async def physical_credentials(self, node_id: str) -> dict:
        if not self.lan_host:
            raise ValueError("Arranca la vivienda con la opción --hardware")
        if node_id not in self.credentials:
            self.credentials[node_id] = secrets.token_urlsafe(24)
            try:
                await self.reload_credentials()
            except Exception:
                self.credentials.pop(node_id, None)
                raise
        return {
            "host": self.lan_host,
            "port": self.port,
            "username": node_id,
            "password": self.credentials[node_id],
        }

    async def reload_credentials(self) -> None:
        broker = self.broker
        if broker is None or broker.poll() is not None:
            raise ConnectionError("El broker no está en marcha")
        await asyncio.to_thread(
            prepare_broker,
            self.data,
            self.binaries,
            self.port,
            self.lan_host,
            credentials=self.credentials.copy(),
        )
        if sys.platform == "win32":
            await asyncio.to_thread(
                subprocess.run,
                [
                    str(self.binaries / "mosquitto_signal.exe"),
                    "-p",
                    str(broker.pid),
                    "config-reload",
                ],
                check=True,
                capture_output=True,
                timeout=3,
            )
        else:
            broker.send_signal(signal.SIGHUP)

    async def retire(self, node_id: str) -> None:
        if node_id not in self.nodes and node_id not in self.credentials:
            return
        process = self.nodes.get(node_id)
        if process is not None and process.poll() is None:
            process.terminate()
            await asyncio.to_thread(process.wait, 3)
        if node_id in self.credentials:
            password = self.credentials.pop(node_id)
            try:
                await self.reload_credentials()
            except Exception:
                self.credentials[node_id] = password
                raise
        self.nodes.pop(node_id, None)
        (self.data / (node_id + ".json")).unlink(missing_ok=True)

    async def close(self) -> None:
        for process in self.nodes.values():
            if process.poll() is None:
                process.terminate()
                await asyncio.to_thread(process.wait, 3)
        if self.gateway:
            await self.gateway.close()
        if self.broker and self.broker.poll() is None:
            self.broker.terminate()
            await asyncio.to_thread(self.broker.wait, 3)
        if self.log:
            self.log.close()
