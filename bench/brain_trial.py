"""Consola para la auditoría humana con una vivienda desechable y el motor local opcional."""

import argparse
import asyncio
import json
import os
import sys
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from heyraspi.core.engine import Engine
from heyraspi.core.knowledge import index_project_knowledge
from heyraspi.core.models import Identity
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.llm.backends import LlamaCppModel
from heyraspi.llm.runtime import LlamaRuntime
from heyraspi.memory.store import Store, now
from heyraspi.preferences import save_value


def resident(directory: Path):
    """Conecta únicamente con el proceso hijo llama-server de esta vivienda en Linux."""
    directory = directory.resolve(strict=True)
    pid = int(json.loads((directory / "core.active.json").read_text())["pid"])
    parent = Path("/proc") / str(pid)
    if not any(
        path.endswith(b"scripts/core_service.py")
        for path in (parent / "cmdline").read_bytes().split(b"\0")
    ):
        raise ValueError("El núcleo indicado ya no está en marcha.")
    for child in (parent / "task" / str(pid) / "children").read_text().split():
        process = Path("/proc") / child
        try:
            args = (process / "cmdline").read_bytes().decode().rstrip("\0").split("\0")
            if (
                Path(args[0]).name != "llama-server"
                or args[args.index("--host") + 1] != "127.0.0.1"
            ):
                continue
            keyfile = Path(args[args.index("--api-key-file") + 1]).resolve(strict=True)
            if keyfile.parent != directory or not keyfile.match("llama-*.key"):
                continue
            port = int(args[args.index("--port") + 1])
            return LlamaCppModel(f"http://127.0.0.1:{port}", keyfile.read_text().strip())
        except (FileNotFoundError, ValueError, IndexError):
            continue
    raise ValueError("La vivienda indicada no tiene un llama-server residente disponible.")


async def trial(options):
    os.environ["HEYRASPI_BRAIN"] = "v2"
    os.environ.pop("HEYRASPI_TIMER_SOCKET", None)
    model = resident(options.resident_house) if options.resident_house else None
    async with AsyncExitStack() as stack:
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        if options.weights:
            model = LlamaRuntime(
                options.llama_server, options.weights, folder, threads=options.threads
            )
            stack.push_async_callback(model.close)
            await model.start()
        if options.model_routing:
            os.environ["HEYRASPI_MODEL_ROUTING"] = "1"
        store = Store(folder / "trial.sqlite")
        try:
            save_value(
                store,
                "app.preferences",
                {"internet_enabled": options.online, "weather_provider": "open_meteo"},
            )
            index_project_knowledge(store, ROOT, Path(folder) / "knowledge")
            user = Identity("auditoria", "member", "web")
            store.execute(
                "INSERT INTO person VALUES(?,?,'member',NULL,NULL,?)",
                (user.person_id, "auditoria", now()),
            )
            gateway = SimulatedGateway()
            for key, room in [
                ("living", "Salón"),
                ("bed", "Dormitorio"),
                ("shop", "Taller"),
                ("kitchen", "Cocina"),
            ]:
                gateway.add_node(key, room, room)
            engine = Engine(store, gateway)
            engine.model = model
            print(
                "Vivienda simulada. Escribe :salir para terminar, :medir para refrescar las lecturas o :nuevo para borrar el contexto."
            )
            while True:
                try:
                    query = input("> ").strip()
                except EOFError:
                    break
                if query == ":salir":
                    break
                if query == ":medir":
                    for device in gateway.entities.values():
                        device["state"]["ts"] = now()
                    print("Lecturas simuladas actualizadas.")
                elif query == ":nuevo":
                    await engine.reset_conversation(user)
                elif query:
                    result = await engine.handle(user, query)
                    names = [item["name"] for item in result.get("results", [])]
                    print(result["text"])
                    print(
                        json.dumps(
                            {
                                "routing": result["routing"],
                                "state": result["state"],
                                "tools": names,
                                "llm": result["model_turns"],
                                "ms": result["elapsed_ms"],
                            },
                            ensure_ascii=False,
                        )
                    )
        finally:
            store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--resident-house",
        type=Path,
        help="Directorio de datos de una vivienda activa en Linux. Reutiliza su modelo.",
    )
    parser.add_argument(
        "--online",
        action="store_true",
        help="Habilita las consultas a proveedores públicos desde la vivienda temporal.",
    )
    parser.add_argument("--model-routing", action="store_true")
    parser.add_argument("--llama-server", type=Path)
    parser.add_argument("--weights", type=Path)
    parser.add_argument("--threads", type=int, default=4)
    options = parser.parse_args()
    if bool(options.llama_server) != bool(options.weights) or (
        options.weights and options.resident_house
    ):
        parser.error("Indica un servidor y un GGUF, o reutiliza el modelo residente.")
    if options.model_routing and not (options.weights or options.resident_house):
        parser.error("El enrutamiento requiere un modelo local.")
    try:
        asyncio.run(trial(options))
    except (OSError, ValueError) as exc:
        sys.exit(f"No se pudo iniciar la sesión de prueba. {exc}")
