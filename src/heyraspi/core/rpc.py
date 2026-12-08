import asyncio
import json
import os
import secrets
import subprocess
import sys
from collections import deque
from pathlib import Path
from typing import Any

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity, PolicyError, Proposal
from heyraspi.gateway.physical import PhysicalNode
from heyraspi.gateway.runtime import BrokerRuntime
from heyraspi.gateway.simulated import registered_simulators
from heyraspi.memory.store import canonical, now


class CoreServer:
    def __init__(self, engine: Engine, token: str):
        self.engine, self.token = engine, token
        self.events: deque[dict[str, Any]] = deque(maxlen=512)
        self.sequence = 0
        self.provision = None
        self.retire = None
        self.physical_runtime: BrokerRuntime | None = None
        self.device_lock = asyncio.Lock()
        self.model_lock = asyncio.Lock()

        def emit(owner: str, event: str, data: dict[str, Any]) -> None:
            self.sequence += 1
            self.events.append({"seq": self.sequence, "owner": owner, "type": event, "data": data})

        engine.observers.append(emit)

    async def listen_tcp(self, port: int):
        return await asyncio.start_server(self.receive, "127.0.0.1", port, limit=16384)

    async def listen_unix(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        start_unix = getattr(asyncio, "start_unix_server", None)
        if start_unix is None:
            raise RuntimeError("Los sockets Unix requieren Linux")
        server = await start_unix(self.receive, str(path), limit=16384)
        path.chmod(0o660)
        return server

    async def refresh_devices(self) -> None:
        async with self.device_lock:
            await self._refresh_devices()

    async def _refresh_devices(self) -> None:
        for row in self.engine.store.rows("SELECT id FROM device WHERE revoked_at IS NOT NULL"):
            node_id = row["id"]
            self.engine.gateway.entities.pop("light." + node_id, None)
            self.engine.gateway.entities.pop("sensor." + node_id, None)
            if self.retire is not None:
                await self.retire(node_id)
        replaced = self.engine.store.rows(
            """SELECT r.entity_id, e.device_id FROM simulated_replacement r
               JOIN entity e ON e.id=r.entity_id"""
        )
        for row in replaced:
            self.engine.gateway.entities.pop(row["entity_id"], None)
        simulated = registered_simulators(self.engine.store)
        if self.retire is not None:
            for node_id in {row["device_id"] for row in replaced} - {
                row["id"] for row in simulated
            }:
                await self.retire(node_id)
        for row in simulated:
            kinds = set(row["kinds"].split(","))
            if not any(f"{kind}.{row['id']}" in self.engine.gateway.entities for kind in kinds):
                self.engine.gateway.add_node(row["id"], row["name"], row["area"], kinds=kinds)
                if self.provision is not None:
                    await self.provision(row["id"])
        for row in self.engine.store.rows("SELECT id,policy FROM entity WHERE policy IS NOT NULL"):
            if row["id"] in self.engine.gateway.entities:
                self.engine.gateway.entities[row["id"]]["risk"] = json.loads(row["policy"]).get(
                    "risk", 0
                )

    def identity(self, raw: dict[str, Any]) -> Identity:
        if not isinstance(raw, dict):
            raise PolicyError("Identidad no válida")
        owner, channel = raw.get("person_id"), raw.get("channel")
        if not isinstance(owner, str) or len(owner) > 80:
            raise PolicyError("Persona no válida")
        if channel == "voice" and owner == "voice_local":
            return Identity("voice_local", "voice_local", "voice")
        if channel not in {"web", "voice", "telegram_direct", "telegram_group"}:
            raise PolicyError("Canal no válido")
        rows = self.engine.store.rows("SELECT role FROM person WHERE id=?", (owner,))
        if not rows:
            raise PolicyError("Persona no registrada")
        return Identity(owner, rows[0]["role"], channel)

    async def change_profile(self, identity: Identity, params: dict[str, Any]) -> dict:
        async with self.model_lock:
            if identity.role != "admin" or params.get("name") not in {
                "assistant",
                "responsive",
                "fast",
                "previous",
            }:
                raise PolicyError("Perfil no autorizado")
            if self.engine.busy:
                raise ValueError("Espera a que Raspi termine la petición actual")
            root = Path(__file__).resolve().parents[3]
            name = params["name"]
            profiles = json.loads(
                (root / ".local/voice-profiles/profiles.json").read_text(encoding="utf-8")
            )
            selected = profiles[name]
            from heyraspi.llm.runtime import LlamaRuntime

            runtime = LlamaRuntime(
                root / selected.get("HEYRASPI_LLM_SERVER", os.environ["HEYRASPI_LLM_SERVER"]),
                root / selected["HEYRASPI_LLM_WEIGHTS"],
                self.engine.store.path.parent,
                gpu_layers=int(selected.get("HEYRASPI_LLM_GPU_LAYERS", "0")),
                threads=int(selected.get("HEYRASPI_LLM_THREADS", "2")),
                cache_mb=int(selected.get("HEYRASPI_LLM_CACHE_MB", "0")),
                swa_full=selected.get("HEYRASPI_LLM_SWA_FULL", "false") == "true",
            )
            result = await asyncio.to_thread(
                subprocess.run,
                [sys.executable, str(root / "scripts/voice_profile.py"), name],
                cwd=root,
                capture_output=True,
                timeout=4,
            )
            if result.returncode != 0:
                raise ValueError("El perfil no se pudo guardar")
            if hasattr(self.engine.model, "close"):
                await self.engine.model.close()
            self.engine.model = runtime
            runtime.warm()
            from heyraspi.core.preparation import AssistantPreparation

            self.engine.preparation = AssistantPreparation(self.engine)
            self.engine.preparation.start(
                [Identity("voice_local", "voice_local", "voice"), identity]
            )
            self.engine.store.execute(
                "INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("voice.profile", name),
            )
            self.engine.store.audit(
                identity.person_id, identity.channel, "model.profile.changed", {"profile": name}
            )
            return {"saved": True, "model_status": "warming"}

    async def enroll_physical(self, identity: Identity, node: PhysicalNode) -> dict:
        if identity.role != "admin" or identity.channel != "web":
            raise PolicyError("Se requiere una cuenta de administración del panel")
        runtime = self.physical_runtime
        if runtime is None or runtime.gateway is None:
            raise ValueError("Arranca la vivienda con la opción --hardware")
        store = self.engine.store
        kinds = ({"light"} if node.light else set()) | ({"sensor"} if node.sensor else set())
        async with self.device_lock:
            existing = store.rows("SELECT * FROM device WHERE id=?", (node.node_id,))
            if existing:
                row = existing[0]
                registered = store.rows(
                    "SELECT class FROM entity WHERE device_id=?", (node.node_id,)
                )
                if (
                    row["revoked_at"] is not None
                    or row["adapter"] != "mqtt_physical"
                    or row["name"] != node.name
                    or row["area"] != node.area
                    or {e["class"] for e in registered} != kinds
                ):
                    raise ValueError("Ese identificador de nodo ya está reservado")
            else:
                if store.rows(
                    "SELECT 1 FROM device WHERE name=? AND revoked_at IS NULL", (node.name,)
                ):
                    raise ValueError("Ese nombre de dispositivo ya está en uso")
                if any(e["device_id"] == node.node_id for e in runtime.gateway.entities.values()):
                    raise ValueError("Ese identificador de nodo ya está en uso")
            credentials = await runtime.physical_credentials(node.node_id)
            runtime.gateway.add_physical_node(
                node.node_id, node.name, node.area, light=node.light, sensor=node.sensor
            )
            if not existing:
                try:
                    with store.lock, store.db:
                        store.db.execute(
                            "INSERT INTO device VALUES(?,?,?,?,?,?)",
                            (node.node_id, "mqtt_physical", node.name, node.area, now(), None),
                        )
                        for kind in sorted(kinds):
                            entity_id = f"{kind}.{node.node_id}"
                            entity = runtime.gateway.entities[entity_id]
                            entity["risk"] = 2 if kind == "light" else 0
                            store.db.execute(
                                "INSERT INTO entity VALUES(?,?,?,?,?,?,?,?,?)",
                                (
                                    entity_id,
                                    node.node_id,
                                    kind,
                                    node.name,
                                    node.area,
                                    canonical(entity["capabilities"]),
                                    canonical({"risk": entity["risk"]}),
                                    None,
                                    None,
                                ),
                            )
                except Exception:
                    for kind in kinds:
                        runtime.gateway.entities.pop(f"{kind}.{node.node_id}", None)
                    await runtime.retire(node.node_id)
                    raise
                store.audit(
                    identity.person_id,
                    "web",
                    "node.enrolled",
                    {
                        "node_id": node.node_id,
                        "simulated": False,
                        "capabilities": sorted(kinds),
                    },
                )
            return {**credentials, "node_id": node.node_id, "simulated": False}

    async def dispatch(self, method: str, params: dict[str, Any]) -> Any:
        identity = self.identity(params.get("identity", {}))
        if method == "device.physical.enroll":
            try:
                return await self.enroll_physical(
                    identity, PhysicalNode.model_validate(params["node"])
                )
            except ValueError as exc:
                return {"error": "CONFLICT", "text": str(exc)}
        if method == "model.profile":
            return await self.change_profile(identity, params)
        if method == "assistant.prepare":
            if identity.role != "admin":
                raise PolicyError("Se requiere una cuenta de administración")
            self.engine.preparation.start(
                [Identity("voice_local", "voice_local", "voice"), identity]
            )
            return {"started": True}
        if method == "assistant.preparation":
            return self.engine.preparation.status()
        if method == "system.health":
            if identity.role != "admin":
                raise PolicyError("Se requiere una cuenta de administración")
            return {
                "model": self.engine.model_status(),
                "selector": self.engine.decision_status(),
                "pending": self.engine.busy,
            }
        if method == "plugin.installation":
            installed = params.get("installed")
            if type(installed) is not bool:
                raise ValueError("Estado de instalación no válido")
            return self.engine.install_timer(identity, installed)
        if method == "assistant.conversation.reset":
            return await self.engine.reset_conversation(identity)
        await self.refresh_devices()
        if method == "voice.state":
            if identity.channel != "voice":
                raise PolicyError("Canal de voz requerido")
            state = params.get("state")
            if state not in {
                "MUTED",
                "WAKE_LISTENING",
                "IDLE",
                "ACTIVATED",
                "CAPTURING",
                "TRANSCRIBING",
                "THINKING",
                "SPEAKING",
                "ERROR",
            }:
                raise ValueError("Estado de voz no válido")
            self.engine.emit("voice_local", "voice.state", {"state": state})
            return {"ok": True}
        if method == "media.status":
            return {"items": self.engine.media.tracks(), "playing": self.engine.media.playing}
        if method == "handle":
            return await self.engine.handle(
                identity, params["text"], request_id=params.get("request_id")
            )
        if method == "execute":
            return await self.engine.execute(
                identity, Proposal(params["tool"], params["arguments"])
            )
        if method == "confirm":
            accept = params.get("accept", True)
            if type(accept) is not bool:
                raise ValueError("Confirmación no válida")
            return await self.engine.confirm(identity, params["cmd_id"], accept)
        if method == "entities":
            from heyraspi.core.catalog import sync_rooms

            sync_rooms(self.engine)
            return list(self.engine.gateway.entities.values())
        if method == "events":
            since = int(params.get("since", 0))
            return {
                "cursor": self.sequence,
                "events": [
                    e
                    for e in self.events
                    if e["seq"] > since
                    and (
                        e["owner"] == identity.person_id
                        or e["type"] in {"voice.state", "entity.state", "media.state"}
                    )
                ],
            }
        raise ValueError("Método no disponible")

    async def receive(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request_id = None
        try:
            raw = await asyncio.wait_for(reader.readline(), 5)
            if len(raw) > 16384:
                raise ValueError("Petición demasiado grande")
            request = json.loads(raw)
            if not isinstance(request, dict):
                raise ValueError("La petición debe ser un objeto")
            request_id = request.get("id")
            if request.get("jsonrpc") != "2.0" or not secrets.compare_digest(
                request.get("token", ""), self.token
            ):
                raise ValueError("RPC no autorizado")
            params = request.get("params", {})
            if not isinstance(params, dict):
                raise ValueError("Parámetros no válidos")
            maximum = 185000 if request.get("method") in {"handle", "confirm"} else 20000
            deadline = min(max(int(request.get("deadline_ms", 20000)), 1), maximum) / 1000
            try:
                result = await asyncio.wait_for(self.dispatch(request["method"], params), deadline)
            except PolicyError:
                result = {
                    "error": "DENIED",
                    "state": "DENIED",
                    "text": "Esta acción no está permitida.",
                }
            response = {"jsonrpc": "2.0", "id": request_id, "result": result}
        except (ValueError, KeyError, TypeError, TimeoutError):
            response = {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32600, "message": "Petición rechazada"},
            }
        try:
            writer.write(json.dumps(response, ensure_ascii=False).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()


class CoreClient:
    def __init__(self, endpoint: str, token: str):
        self.endpoint, self.token = endpoint, token

    async def call(self, method: str, params: dict[str, Any]) -> Any:
        if self.endpoint.startswith("unix:"):
            open_unix = getattr(asyncio, "open_unix_connection", None)
            if open_unix is None:
                raise RuntimeError("Los sockets Unix requieren Linux")
            reader, writer = await open_unix(self.endpoint[5:], limit=1048576)
        else:
            _, host, port = self.endpoint.split(":")
            if host != "127.0.0.1":
                raise ValueError("El núcleo debe ser local")
            reader, writer = await asyncio.open_connection(host, int(port), limit=1048576)
        request_id = secrets.token_hex(12)
        deadline_ms = 185000 if method in {"handle", "confirm"} else 20000
        try:
            writer.write(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "request_id": request_id,
                        "deadline_ms": deadline_ms,
                        "token": self.token,
                        "method": method,
                        "params": params,
                    }
                ).encode()
                + b"\n"
            )
            await writer.drain()
            raw = await asyncio.wait_for(reader.readline(), deadline_ms / 1000 + 1)
            response = json.loads(raw)
            if response.get("id") != request_id or "error" in response:
                raise ValueError("El núcleo rechazó la petición")
            return response["result"]
        finally:
            writer.close()
            await writer.wait_closed()


class RemoteEngine:
    def __init__(self, store, client: CoreClient):
        self.store, self.client = store, client
        self.listeners: set[asyncio.Queue[dict[str, Any]]] = set()
        self.inference_lock = asyncio.Lock()
        self.busy = 0
        self.pending_requests: dict[str, str] = {}

    @staticmethod
    def actor(identity: Identity) -> dict[str, str]:
        return {"person_id": identity.person_id, "channel": identity.channel}

    def emit(self, owner, event, data):
        for queue in tuple(self.listeners):
            if not queue.full():
                queue.put_nowait({"owner": owner, "type": event, "data": data})

    async def request(self, method, identity, params, request_id, progress=None):
        actor = {"identity": self.actor(identity)}
        cursor = (
            (await self.client.call("events", {**actor, "since": 0}))["cursor"] if progress else 0
        )
        task = asyncio.create_task(
            self.client.call(method, {**actor, **params, "request_id": request_id})
        )
        try:
            if progress:
                while True:
                    await asyncio.wait({task}, timeout=0.03)
                    update = await self.client.call("events", {**actor, "since": cursor})
                    cursor = update["cursor"]
                    for event in update["events"]:
                        data = event["data"]
                        if (
                            event["owner"] == identity.person_id
                            and event["type"] == "assistant.message"
                            and data.get("request_id") == request_id
                        ):
                            self.emit(identity.person_id, event["type"], data)
                            if data.get("out"):
                                await progress(data)
                    if task.done():
                        break
            result = await task
            if result.get("state") == "AWAITING_CONFIRMATION":
                self.pending_requests[result["cmd_id"]] = result.get("request_id", request_id)
            return result
        finally:
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    async def reset_conversation(self, identity):
        return await self.client.call(
            "assistant.conversation.reset", {"identity": self.actor(identity)}
        )

    async def handle(self, identity, text, progress=None, request_id=None):
        return await self.request(
            "handle", identity, {"text": text}, request_id or secrets.token_hex(12), progress
        )

    async def execute(self, identity, proposal):
        return await self.client.call(
            "execute",
            {"identity": self.actor(identity), "tool": proposal.tool, "arguments": proposal.args},
        )

    async def confirm(self, identity, cmd_id, accept=True, progress=None):
        request_id = self.pending_requests.get(cmd_id, secrets.token_hex(12))
        result = await self.request(
            "confirm", identity, {"cmd_id": cmd_id, "accept": accept}, request_id, progress
        )
        self.pending_requests.pop(cmd_id, None)
        return result

    def local_tool(self, identity, proposal):
        if proposal.tool == "timer.list":
            return {
                "items": self.store.rows(
                    "SELECT id,due_at_utc,state FROM scheduled WHERE owner=? ORDER BY due_at_utc",
                    (identity.person_id,),
                )
            }
        raise PolicyError("Las escrituras pasan por el núcleo")

    def due_timers(self):
        return []
