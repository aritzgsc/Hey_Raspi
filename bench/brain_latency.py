"""Mide conversaciones en una vivienda temporal con inventario simulado."""

import argparse
import asyncio
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.llm.backends import LlamaCppModel
from heyraspi.memory.store import Store

CASES = [
    ("social", "¿Cómo estás?"),
    ("concepto", "¿Qué diferencia hay entre un sensor y un actuador?"),
    ("porcentaje", "¿Cuánto es el veintiuno por ciento de doscientos cincuenta euros?"),
    ("total", "¿Y el total?"),
    ("lectura", "¿Está encendida la luz del salón?"),
    ("orden", "Enciende la luz del salón"),
    ("condición", "Si la temperatura del dormitorio supera veinte grados, apaga la luz del salón"),
    ("secuencia", "Enciende la luz del salón y luego dime la temperatura del dormitorio"),
    ("paralelo", "Dime la temperatura del dormitorio y el tiempo de mañana en Bilbao"),
    ("temporizador", "Pon un temporizador de cinco minutos"),
    ("cancelar", "Cancela el temporizador de cinco minutos"),
]


class TestModel:
    async def turn(self, messages, tools):
        return {"role": "assistant", "content": "Respuesta de prueba."}


def host_sample():
    if not Path("/proc/meminfo").is_file():
        return {}
    values = {}
    for fname, wanted in [
        ("/proc/meminfo", {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}),
        ("/proc/self/status", {"VmHWM"}),
    ]:
        for row in Path(fname).read_text().splitlines():
            field, _, value = row.partition(":")
            if field in wanted:
                values[field + "_KiB"] = int(value.split()[0])
    thermal = Path("/sys/class/thermal/thermal_zone0/temp")
    if thermal.is_file():
        values["temperature_c"] = int(thermal.read_text()) / 1000
    if executable := shutil.which("vcgencmd"):
        try:
            values["throttled"] = subprocess.run(
                [executable, "get_throttled"], capture_output=True, text=True, timeout=2
            ).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    return values


def percentiles(samples):
    return {
        "median_ms": statistics.median(samples),
        "p95_ms": sorted(samples)[math.ceil(0.95 * len(samples)) - 1],
    }


async def measure(args):
    with tempfile.TemporaryDirectory() as folder:
        os.environ["HEYRASPI_BRAIN"] = args.mode
        store = Store(Path(folder) / "audit.sqlite")
        try:
            gateway = SimulatedGateway()
            gateway.add_node("living", "Salón", "Salón")
            gateway.add_node("bed", "Dormitorio", "Dormitorio")
            engine = Engine(store, gateway)
            if args.url:
                if not args.key_file:
                    raise ValueError("Indica el archivo de autenticación del servidor local")
                engine.model = LlamaCppModel(args.url, args.key_file.read_text().strip())
            else:
                engine.model = TestModel()

            async def provider(tool, arguments, identity):
                if tool == "weather.current":
                    day = datetime.now(UTC).date()
                    return {
                        "state": "APPLIED",
                        "text": "Previsión simulada para Bilbao.",
                        "forecast": {
                            **arguments,
                            "base_date": day.isoformat(),
                            "for_date": (day + timedelta(days=1)).isoformat(),
                        },
                    }
                return {
                    "state": "UNAVAILABLE",
                    "text": "Proveedor desactivado durante esta medición.",
                }

            engine.internet.call = provider
            user = Identity("bench", "member", "web")
            output = {}
            cases = (
                [("modelo", "Explica brevemente cómo se forma un arcoíris")]
                if args.chat_only
                else CASES
            )
            before = host_sample()
            total_started = time.monotonic()
            cpu_started = time.process_time()
            for _ in range(args.repeat):
                await engine.reset_conversation(user)
                for label, text in cases:
                    start = time.perf_counter()
                    r = await engine.handle(user, text)
                    record = output.setdefault(
                        label, {"ms": [], "states": [], "tools": [], "turns": []}
                    )
                    record["ms"].append(round(1000 * (time.perf_counter() - start), 2))
                    record["states"].append(r["state"])
                    record["tools"].append([v["name"] for v in r.get("results", [])])
                    record["turns"].append(r.get("model_turns"))
                    timings = r.get("timings_ms", {})
                    spans = record.setdefault("timings_ms", {})
                    for name, value in timings.items():
                        if isinstance(value, (int, float)):
                            spans.setdefault(name, []).append(value)
                        elif name == "tools":
                            for node, elapsed in value.items():
                                spans.setdefault("tool." + node, []).append(elapsed)
                    if args.chat_only:
                        record["response"] = r["text"]
                        record["inference"] = r.get("inference", {})
            for row in output.values():
                ms = row["ms"]
                row.update(percentiles(ms))
                row["timings_ms"] = {
                    name: percentiles(samples) for name, samples in row["timings_ms"].items()
                }
            return {
                "host_before": before,
                "host_after": host_sample(),
                "cpu_seconds": round(time.process_time() - cpu_started, 3),
                "mode": args.mode,
                "model": "llama.cpp" if args.url else "test double",
                "gateway": "simulated",
                "providers": "simulated",
                "repeat": args.repeat,
                "total_s": round(time.monotonic() - total_started, 2),
                "cases": output,
            }
        finally:
            store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("legacy", "v2"), default="v2")
    parser.add_argument("--repeat", type=int, choices=range(1, 21), default=5)
    parser.add_argument("--url")
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--chat-only", action="store_true")
    print(json.dumps(asyncio.run(measure(parser.parse_args())), ensure_ascii=False, indent=2))
