"""Compara perfiles locales en el portátil con decisiones y estados verificables."""

import argparse
import asyncio
import json
import os
import platform
import re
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
from heyraspi.core.models import Identity, Proposal
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.llm.runtime import LlamaRuntime
from heyraspi.memory.store import Store


async def measure(args):
    load_env()
    target = ROOT / ".local/repair" / ("comparison-" + args.weights.stem)
    target.mkdir(parents=True, exist_ok=True)
    store = Store(target / "state.sqlite")
    gateway = SimulatedGateway()
    gateway.add_node("desk", "Escritorio", "Despacho")
    gateway.add_node("living", "Salón", "Salón")
    engine = Engine(store, gateway)
    engine.model = LlamaRuntime(
        Path(os.environ["HEYRASPI_LLM_SERVER"]),
        args.weights,
        target,
        gpu_layers=args.gpu_layers,
        threads=4,
        log_path=target / "llama.log",
    )
    identity = Identity("voice_local", "voice_local", "voice")
    report = {
        "date": datetime.now().astimezone().isoformat(),
        "machine": platform.node(),
        "os": platform.platform(),
        "command": sys.argv,
        "weights": args.weights.name,
        "threads": 4,
        "gpu_layers": args.gpu_layers,
        "pi_verified": False,
        "rows": [],
    }

    async def turn(phase, text):
        engine.agent.history.clear()
        started = time.perf_counter()
        result = await engine.handle(identity, text)
        row = {
            "phase": phase,
            "text": text,
            "seconds": time.perf_counter() - started,
            "state": result["state"],
            "out": result["text"],
            "calls": [call["name"] for step in result.get("steps", []) for call in step["tools"]],
        }
        row["presentation_valid"] = not bool(re.search(r"<\||raspi__|__respond", result["text"]))
        report["rows"].append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        return result, row

    memory = WorkingSet() if os.name == "nt" else None
    if memory:
        memory.__enter__()
    try:
        started = time.perf_counter()
        await engine.model.start()
        report["load_seconds"] = time.perf_counter() - started
        if memory and engine.model.process:
            memory.track("llama", engine.model.process.pid)
        for phase in ["cold", "warmup", "warmup", *["measure"] * args.iterations]:
            result, row = await turn(phase, "¿Para qué sirve un termómetro?")
            row["passed"] = result["state"] == "REPLY" and "temperatura" in result["text"].lower()
            row["passed"] &= not bool(re.search(r"<\||raspi__|__respond", result["text"]))
        result, row = await turn("paraphrase", "Dale luz al despacho.")
        row["passed"] = (
            result["state"] == "APPLIED"
            and gateway.entities["light.desk"]["state"]["on"]
            and not gateway.entities["light.living"]["state"]["on"]
        )
        await engine.execute(
            identity, Proposal("lights.set", {"entity_ids": "all", "action": "on"})
        )
        result, row = await turn("exception", "Apaga todas las luces menos la del salón.")
        row["passed"] = (
            result["state"] == "APPLIED"
            and not gateway.entities["light.desk"]["state"]["on"]
            and gateway.entities["light.living"]["state"]["on"]
        )
        result, row = await turn("negation", "No apagues la luz del salón.")
        row["passed"] = gateway.entities["light.living"]["state"]["on"]
        report["audit_valid"] = store.verify_audit()
        report["passed"] = (
            all(r["passed"] and r["presentation_valid"] for r in report["rows"])
            and report["audit_valid"]
        )
        values = [r["seconds"] for r in report["rows"] if r["phase"] == "measure"]
        report["warm"] = {
            "n": len(values),
            "median": median(values),
            "min": min(values),
            "max": max(values),
        }
    finally:
        if memory:
            memory.__exit__()
            report["memory"] = memory.report()
        await engine.model.close()
        store.close()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--gpu-layers", type=int, default=0)
    parser.add_argument("--iterations", type=int, default=10, choices=range(1, 11))
    parser.add_argument("--output", type=Path, required=True)
    raise SystemExit(asyncio.run(measure(parser.parse_args())))
