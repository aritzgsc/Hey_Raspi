"""Mide por separado el enrutamiento ONNX de Laya y la inferencia local de Qwen."""

import argparse
import asyncio
import json
import os
import platform
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from manage import load_env

from heyraspi.llm.laya import Laya
from heyraspi.llm.runtime import LlamaRuntime

ROUTES = {
    "conversation": "saludo, agradecimiento o conversación sin necesidad de herramientas",
    "knowledge": "explicar un concepto o responder una pregunta general",
    "calculation": "resolver una operación matemática o aritmética exacta",
    "home_action": "dar una orden para controlar luces o dispositivos de casa",
    "home_read": "consultar el estado de un dispositivo o un sensor de casa",
    "weather": "consultar el tiempo meteorológico de un lugar y una fecha",
    "personal": "consultar la agenda o recuperar recuerdos personales",
    "research": "buscar información pública actual o investigar en Internet",
    "shopping": "añadir, consultar o marcar productos de la lista de la compra",
    "composite": "resolver una petición con varias tareas o herramientas independientes",
}

CASES = [
    ("conversation", "Hola Raspi, ¿qué tal?"),
    ("knowledge", "¿Cómo funciona un termómetro?"),
    ("calculation", "¿Cuánto es 25 por 12?"),
    ("home_action", "Apaga la luz del salón"),
    ("home_read", "¿Qué temperatura hay en el salón?"),
    ("weather", "¿Qué tiempo hará mañana en Bilbao?"),
    ("personal", "¿Tengo algo previsto para mañana?"),
    ("research", "Busca la versión más reciente de Python"),
    ("composite", "Apaga la luz del salón y dime qué tiempo hará mañana"),
    ("knowledge", "Explícame lo que es una Raspberry Pi en tres frases"),
    ("knowledge", "¿Qué es un ESP32?"),
    ("calculation", "¿Cuánto es veinticinco por doce?"),
    ("conversation", "Hola Raspi, ¿cómo estás?"),
    ("shopping", "Añade leche y pan a la lista de la compra"),
    ("shopping", "¿Qué tengo en la lista de la compra?"),
    ("home_action", "Pon un temporizador de dos minutos"),
    ("home_read", "¿Qué temporizadores tengo activos?"),
    ("personal", "Recuerda que mi color favorito es el azul"),
    ("personal", "¿Cuál es mi color favorito?"),
]


def percentile95(values: list[float]) -> float:
    return statistics.quantiles(values, n=20)[18] if len(values) > 1 else values[0]


async def measure(args) -> dict:
    load_env()
    data = Path(os.getenv("HEYRASPI_DATA_DIR") or ROOT / ".local/state")
    output = args.output or ROOT / ".local/repair/routing-latency.json"
    executable = Path(os.environ["HEYRASPI_LLM_SERVER"])
    weights = Path(os.environ["HEYRASPI_LLM_WEIGHTS"])
    laya = Laya.configured(data)
    if not laya.installed:
        raise SystemExit("Laya no está instalado. Prepara primero sus pesos locales.")

    llm_threads = int(os.getenv("HEYRASPI_LLM_THREADS", "4"))
    gpu_layers = int(os.getenv("HEYRASPI_LLM_GPU_LAYERS", "0"))
    runtime = LlamaRuntime(
        executable,
        weights,
        data / "routing-benchmark",
        threads=llm_threads,
        gpu_layers=gpu_layers,
        log_path=data / "routing-benchmark.log",
    )
    report = {
        "machine": platform.node(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "iterations": args.iterations,
        "output": str(output),
        "laya": {
            "model_directory": str(laya.folder),
            "threads": laya.thread_count(),
            "cases": [],
            "raw_scores_are_calibrated": False,
        },
        "qwen": {
            "weights": weights.name,
            "threads": llm_threads,
            "gpu_layers": gpu_layers,
            "samples": [],
        },
        "network_used": False,
        "home_actions_executed": False,
        "runtime_router_changed": False,
    }
    try:
        # Primera decisión separada: incluye la carga inicial de tokenizer y ONNX.
        first_label, first_text = CASES[0]
        started = time.perf_counter()
        first = await laya.choose_with_metrics(
            first_text, "¿Qué tipo de petición es?", ROUTES
        )
        report["laya"]["cold_load_and_first_decision_ms"] = round(
            (time.perf_counter() - started) * 1000, 3
        )
        report["laya"]["cases"].append(
            {
                "expected": first_label,
                "text": first_text,
                "choice": first.choice,
                "status": first.status,
                "elapsed_ms": first.elapsed_ms,
                "top_probability": first.top_probability,
                "margin": first.margin,
            }
        )

        for expected, text in CASES[1:]:
            for iteration in range(args.iterations):
                result = await laya.choose_with_metrics(
                    text, "¿Qué tipo de petición es?", ROUTES
                )
                report["laya"]["cases"].append(
                    {
                        "expected": expected,
                        "text": text,
                        "iteration": iteration + 1,
                        "choice": result.choice,
                        "status": result.status,
                        "elapsed_ms": result.elapsed_ms,
                        "top_probability": result.top_probability,
                        "margin": result.margin,
                    }
                )

        started = time.perf_counter()
        model = await runtime.start()
        report["qwen"]["startup_seconds"] = round(time.perf_counter() - started, 3)
        messages = [
            {
                "role": "system",
                "content": (
                    "Eres Raspi. Responde en español de España, de forma breve y natural. "
                    "No uses herramientas ni afirmes haber ejecutado acciones."
                ),
            },
            {"role": "user", "content": "Explica brevemente para qué sirve un termómetro."},
        ]
        for iteration in range(args.iterations + 1):
            started = time.perf_counter()
            result = await model.turn(messages, [])
            elapsed = (time.perf_counter() - started) * 1000
            metrics = result.get("_metrics", {})
            report["qwen"]["samples"].append(
                {
                    "iteration": iteration,
                    "elapsed_ms": round(elapsed, 3),
                    "usage": metrics.get("usage", {}),
                    "timings": metrics.get("timings", {}),
                    "response_chars": len(str(result.get("content", ""))),
                }
            )

        laya_rows = report["laya"]["cases"]
        selected = [row for row in laya_rows if row["choice"] is not None]
        warm_laya = [
            row["elapsed_ms"]
            for row in laya_rows
            if "iteration" in row and row["elapsed_ms"] > 0
        ]
        qwen_latencies = [row["elapsed_ms"] for row in report["qwen"]["samples"][1:]]
        report["laya"]["summary"] = {
            "n": len(laya_rows),
            "selected": len(selected),
            "abstentions": len(laya_rows) - len(selected),
            "coverage": round(len(selected) / len(laya_rows), 4),
            "accuracy_when_selected": (
                round(
                    sum(row["choice"] == row["expected"] for row in selected) / len(selected),
                    4,
                )
                if selected
                else None
            ),
            "warm_n": len(warm_laya),
            "warm_p50_ms": round(statistics.median(warm_laya), 3) if warm_laya else None,
            "warm_p95_ms": round(percentile95(warm_laya), 3) if warm_laya else None,
        }
        report["qwen"]["summary"] = {
            "n": len(qwen_latencies),
            "p50_ms": round(statistics.median(qwen_latencies), 3),
            "p95_ms": round(percentile95(qwen_latencies), 3),
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
    finally:
        await runtime.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=5, choices=range(1, 21))
    parser.add_argument("--output", type=Path)
    result = asyncio.run(measure(parser.parse_args()))
    print(json.dumps({key: value for key, value in result.items() if key != "laya" and key != "qwen"}, indent=2))
    print(json.dumps({"laya": result["laya"]["summary"], "qwen": result["qwen"]["summary"]}, indent=2))
