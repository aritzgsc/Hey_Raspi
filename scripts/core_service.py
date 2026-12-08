import asyncio
import json
import os
import secrets
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from heyraspi.core.engine import Engine
from heyraspi.core.rpc import CoreServer
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store


async def main():
    data = Path(os.getenv("HEYRASPI_DATA_DIR", str(ROOT / ".local/state")))
    data.mkdir(parents=True, exist_ok=True)
    from heyraspi.processes import ProcessLease

    lease = ProcessLease(data / "core.lock")
    key = data / "ipc.token"
    if not key.exists():
        key.write_text(secrets.token_urlsafe(32))
        key.chmod(0o640)
    store = Store(data / "heyraspi.sqlite")
    from heyraspi.core.knowledge import index_project_knowledge

    knowledge_dir = Path(os.getenv("HEYRASPI_KNOWLEDGE_DIR") or data / "knowledge")
    try:
        index_result = index_project_knowledge(store, ROOT, knowledge_dir)
        if index_result["changed_sources"] or index_result["removed_sources"]:
            print(
                "Base de conocimiento actualizada: "
                f"{index_result['changed_sources']} fuentes modificadas, "
                f"{index_result['removed_sources']} retiradas."
            )
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"No se pudo actualizar la base de conocimiento local: {type(exc).__name__}")
    runtime = None
    if os.getenv("HEYRASPI_TRANSPORT") == "memory":
        gateway = SimulatedGateway()
    else:
        from heyraspi.gateway.runtime import BrokerRuntime

        physical = os.getenv("HEYRASPI_TRANSPORT") == "mqtt-physical"
        lan_host = os.getenv("HEYRASPI_MQTT_LAN_HOST") if physical else None
        if physical and not lan_host:
            raise RuntimeError("Falta la dirección LAN del broker MQTT físico")
        runtime = BrokerRuntime(ROOT, data, lan_host)
        try:
            gateway = await runtime.start(store)
        except BaseException:
            await runtime.close()
            raise
    from heyraspi.llm.laya import Laya

    mode_file = data / "brain-mode"
    if "HEYRASPI_BRAIN" not in os.environ and mode_file.is_file():
        os.environ["HEYRASPI_BRAIN"] = mode_file.read_text(encoding="utf-8").strip()
    engine = Engine(store, gateway)
    if engine.brain_mode != "v2" or (
        os.getenv("HEYRASPI_MODEL_ROUTING") == "1" and os.getenv("HEYRASPI_V2_LAYA", "1") != "0"
    ):
        engine.laya = Laya.configured(data, shared=ROOT / ".local" / "models" / "laya")
    llama = None
    if os.getenv("HEYRASPI_LLM_MODEL"):
        if os.getenv("HEYRASPI_LLM_BACKEND") == "llamacpp":
            from heyraspi.llm.runtime import LlamaRuntime

            try:
                llama = LlamaRuntime(
                    Path(os.environ["HEYRASPI_LLM_SERVER"]),
                    Path(os.environ["HEYRASPI_LLM_WEIGHTS"]),
                    data,
                )
            except (KeyError, OSError):
                print("Modelo local no disponible: revisa su configuración.")
            else:
                engine.model = llama
        else:
            from heyraspi.llm.backends import OllamaModel

            engine.model = OllamaModel(os.environ["HEYRASPI_LLM_MODEL"])
    if (
        engine.brain_mode != "v2"
        and os.getenv("HEYRASPI_RESEARCH_WEIGHTS")
        and os.getenv("HEYRASPI_LLM_SERVER")
    ):
        from heyraspi.llm.runtime import LlamaRuntime

        try:
            engine.research_model = LlamaRuntime(
                Path(os.environ["HEYRASPI_LLM_SERVER"]),
                Path(os.environ["HEYRASPI_RESEARCH_WEIGHTS"]),
                data,
                threads=4,
                gpu_layers=0,
            )
        except (OSError, ValueError):
            print("Modelo de síntesis rápida no disponible.")
    service = CoreServer(engine, key.read_text().strip())
    if runtime:
        service.provision = runtime.provision
        service.retire = runtime.retire
        if runtime.lan_host and runtime.gateway:
            service.physical_runtime = runtime
            runtime.gateway.state_observer = lambda data: engine.emit("", "entity.state", data)
    if os.name == "nt":
        server = await service.listen_tcp(0)
        endpoint = "tcp:127.0.0.1:" + str(server.sockets[0].getsockname()[1])
    else:
        socket = data / "core.sock"
        if socket.exists():
            socket.unlink()
        server = await service.listen_unix(socket)
        endpoint = "unix:" + str(socket)
    Path(os.getenv("HEYRASPI_CORE_READY", str(data / "core.ready.json"))).write_text(
        json.dumps({"endpoint": endpoint, "pid": os.getpid()})
    )
    (data / "core.active.json").write_text(json.dumps({"endpoint": endpoint, "pid": os.getpid()}))
    from heyraspi.core.models import Identity
    from heyraspi.preferences import preferences

    async def prepare_at_start():
        if not preferences(store).prepare_on_start:
            return
        if engine.laya and engine.laya.installed:
            await engine.laya.choose(
                "Hola", "¿Qué pide la persona?", {"greeting": "saludar", "other": "otra tarea"}
            )
        await service.refresh_devices()
        identities = [Identity("voice_local", "voice_local", "voice")]
        admins = store.rows("SELECT id,role FROM person WHERE role='admin' LIMIT 1")
        if admins:
            identities.append(Identity(admins[0]["id"], "admin", "web"))
        await engine.preparation.prepare(identities)

    preparation_task = asyncio.create_task(prepare_at_start())
    try:
        async with server:
            while True:
                engine.due_timers()
                await asyncio.sleep(0.5)
    finally:
        preparation_task.cancel()
        import contextlib

        with contextlib.suppress(asyncio.CancelledError):
            await preparation_task
        await engine.preparation.close()
        if engine.model is not None and hasattr(engine.model, "close"):
            await engine.model.close()
        if engine.research_model is not None:
            await engine.research_model.close()
        if runtime:
            await runtime.close()
        store.close()
        lease.close()


if __name__ == "__main__":
    asyncio.run(main())
