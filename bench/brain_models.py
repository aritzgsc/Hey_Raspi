"""Compara pesos locales de uno en uno en una ventana de mantenimiento."""

import argparse
import asyncio
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from heyraspi.brain.conversation import PROMPT
from heyraspi.llm.runtime import LlamaRuntime

READS = [
    ("¿Tendré que coger el paraguas en Donostia mañana?", "weather.current", "Donostia"),
    ("¿Qué reuniones tengo con Elena el viernes?", "calendar.agenda", "Elena"),
    ("¿Cómo estás?", "conversation", ""),
]


async def benchmark(args):
    os.environ["HEYRASPI_LLM_CTX"] = "4096"
    for weights in args.weights:
        with tempfile.TemporaryDirectory() as folder:
            runtime = LlamaRuntime(
                args.server, weights, Path(folder), threads=3, gpu_layers=0, cache_mb=0
            )
            report = {
                "weights": weights.name,
                "threads": 3,
                "context": 4096,
                "cases": [],
                "errors": [],
            }
            try:
                start = time.monotonic()
                await runtime.start()
                report["start_seconds"] = round(time.monotonic() - start, 2)
                for _ in range(args.repeat):
                    for question, expected, slot in READS:
                        start = time.monotonic()
                        try:
                            result = await runtime.extract_read(question, None)
                            correct = (
                                result.get("kind") == expected
                                and result.get("value", "").casefold() == slot.casefold()
                            )
                            report["cases"].append(
                                {
                                    "question": question,
                                    "result": result,
                                    "exact": correct,
                                    "seconds": round(time.monotonic() - start, 2),
                                }
                            )
                        except (TimeoutError, ValueError, OSError) as exc:
                            report["errors"].append(
                                {"question": question, "error": type(exc).__name__}
                            )
                    question = "Explica brevemente cómo se forma un arcoíris."
                    message = await runtime.chat(
                        [
                            {"role": "system", "content": PROMPT},
                            {"role": "user", "content": question},
                        ]
                    )
                    out = json.loads(message["content"])["out"]
                    report["cases"].append(
                        {
                            "question": question,
                            "answer": out,
                            "metrics": message.get("_metrics", {}),
                        }
                    )
                report["rss_high_water"] = (
                    next(
                        (
                            line.strip()
                            for line in Path(f"/proc/{runtime.process.pid}/status")
                            .read_text()
                            .splitlines()
                            if line.startswith("VmHWM:")
                        ),
                        None,
                    )
                    if runtime.process and sys.platform == "linux"
                    else None
                )
                times = [c["seconds"] for c in report["cases"] if "seconds" in c]
                report["median_extraction_seconds"] = statistics.median(times) if times else None
            except (TimeoutError, ValueError, OSError, KeyError) as exc:
                report["errors"].append({"error": type(exc).__name__})
            finally:
                await runtime.close()
            print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", type=Path, required=True)
    parser.add_argument("--weights", type=Path, nargs="+", required=True)
    parser.add_argument("--repeat", type=int, choices=range(1, 11), default=3)
    asyncio.run(benchmark(parser.parse_args()))
