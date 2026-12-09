"""Preparación al arrancar frente a primer uso, sin micrófono ni ejecución física."""

import argparse
import asyncio
import json
import os
import platform
import secrets
import sys
import time
from datetime import datetime
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts"), str(ROOT / "bench")]
from manage import load_env
from voice_measurements import WorkingSet

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.llm.runtime import LlamaRuntime
from heyraspi.memory.store import Store


async def measure(args):
    load_env()
    data = ROOT / ".local" / ("preparation-" + secrets.token_hex(5))
    data.mkdir(parents=True)
    store = Store(data / "state.sqlite")
    gateway = SimulatedGateway()
    gateway.add_node("desk", "Escritorio", "Estudio")
    engine = Engine(store, gateway)
    model = LlamaRuntime(
        Path(os.environ["HEYRASPI_LLM_SERVER"]),
        Path(os.environ["HEYRASPI_LLM_WEIGHTS"]),
        data,
        threads=4,
        gpu_layers=0,
        cache_mb=0 if args.baseline else 256,
        swa_full=not args.baseline,
        log_path=data / "llama.log",
    )
    engine.model = model
    identity = Identity("voice_local", "voice_local", "voice")
    metrics = []
    original = model.turn

    async def turn(messages, tools):
        response = await original(messages, tools)
        metrics.append(response.get("_metrics", {}))
        return response

    model.turn = turn
    memory = WorkingSet() if os.name == "nt" else None
    if memory:
        memory.__enter__()
    report = {
        "date": datetime.now().astimezone().isoformat(),
        "machine": platform.node(),
        "os": platform.platform(),
        "command": sys.argv,
        "weights": model.weights.name,
        "threads": 4,
        "gpu_layers": 0,
        "cache_mb": model.cache_mb,
        "swa_full": model.swa_full,
        "scope": "Texto en portátil; estado de nodo doble, sin audio ni Internet",
        "pi_verified": False,
        "rows": [],
    }
    try:
        started = time.perf_counter()
        await model.start()
        report["load_seconds"] = time.perf_counter() - started
        if memory and model.process:
            memory.track("llama", model.process.pid)
        if not args.baseline:
            await engine.preparation.prepare([identity])
            report["preparation"] = engine.preparation.status()
            if report["preparation"]["state"] != "ready":
                raise ValueError("No se pudo preparar")
        prompts = [
            "¿Cuánto son siete más cinco? Responde solo el número.",
            "¿Para qué sirve un termómetro? Responde en una frase.",
        ]
        phases = ["first", "warmup", "warmup", *["measure"] * 10]
        for index, phase in enumerate(phases):
            text = prompts[index % 2]
            metrics.clear()
            started = time.perf_counter()
            answer = await engine.handle(identity, text)
            expected = "12" if index % 2 == 0 else "temperatura"
            row = {
                "phase": phase,
                "text": text,
                "seconds": time.perf_counter() - started,
                "state": answer["state"],
                "out": answer["out"],
                "passed": answer["state"] == "REPLY" and expected in answer["out"].lower(),
                "metrics": list(metrics),
            }
            report["rows"].append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
        for text in ["Enciende la luz del escritorio.", "Apaga la luz del escritorio."]:
            metrics.clear()
            started = time.perf_counter()
            answer = await engine.handle(identity, text)
            expected = text.startswith("Enciende")
            row = {
                "phase": "command",
                "text": text,
                "seconds": time.perf_counter() - started,
                "out": answer["out"],
                "state": answer["state"],
                "passed": answer["state"] == "APPLIED"
                and gateway.entities["light.desk"]["state"]["on"] is expected,
                "metrics": list(metrics),
            }
            report["rows"].append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
        values = [r["seconds"] for r in report["rows"] if r["phase"] == "measure"]
        report["warm"] = {
            "n": len(values),
            "median": median(values),
            "min": min(values),
            "max": max(values),
        }
        report["passed"] = all(row["passed"] for row in report["rows"]) and store.verify_audit()
    finally:
        if memory:
            memory.__exit__()
            report["memory"] = memory.report()
        await model.close()
        store.close()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "reports/preparation-warm.json")
    raise SystemExit(asyncio.run(measure(parser.parse_args())))
