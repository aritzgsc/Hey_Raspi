"""Experimentos reproducibles. Nunca atribuir los resultados del PC a la Pi."""

import argparse
import asyncio
import concurrent.futures
import csv
import hashlib
import json
import os
import platform
import secrets
import shutil
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from metrics import scaling


def cpu_job(value):
    index, rounds = value
    return hashlib.pbkdf2_hmac(
        "sha256", b"heyraspi-fixed-input", index.to_bytes(4, "little"), rounds
    ).hex()


def thermal():
    command = shutil.which("vcgencmd")
    if not command:
        return {"temp_c": None, "freq_hz": None, "throttled_flags": None}
    result = {}
    for key, args in [
        ("temp_c", ["measure_temp"]),
        ("freq_hz", ["measure_clock", "arm"]),
        ("throttled_flags", ["get_throttled"]),
    ]:
        raw = subprocess.run(
            [command, *args], capture_output=True, text=True, check=True, timeout=2
        ).stdout.strip()
        result[key] = raw.split("=", 1)[-1].replace("'C", "")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry", action="store_true")
    parser.add_argument("--with-models", action="store_true")
    parser.add_argument("--skip-models", action="store_true")
    parser.add_argument("--output", default="reports/bench")
    parser.add_argument("--thermal-seconds", type=float, default=1800)
    args = parser.parse_args()
    out = ROOT / args.output
    out.mkdir(parents=True, exist_ok=True)
    machine = platform.node()
    system = platform.platform()
    actual_pi = False
    pi_model = Path("/proc/device-tree/model")
    if pi_model.exists():
        actual_pi = "Raspberry Pi 5" in pi_model.read_text(errors="replace")
    target = "Raspberry Pi 5" if actual_pi else "PC de desarrollo; no Raspberry Pi"
    try:
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (subprocess.SubprocessError, FileNotFoundError):
        revision = "sin commit"
    source = hashlib.sha256()
    for folder in ["bench", "src", "simulators"]:
        for item in sorted((ROOT / folder).rglob("*.py")):
            source.update(item.relative_to(ROOT).as_posix().encode() + b"\0" + item.read_bytes())
    revision += "; sha256-fuentes=" + source.hexdigest()
    rows = []
    summary = []

    def record(experiment, variant, operation, workers=1):
        values = []
        for repetition in range(12):
            before = thermal()
            started = time.perf_counter()
            extra = operation() or {}
            elapsed = time.perf_counter() - started
            if repetition < 2:
                continue
            values.append(elapsed)
            rows.append(
                {
                    "experiment": experiment,
                    "variant": variant,
                    "repetition": repetition - 1,
                    "time_s": elapsed,
                    "workers": workers,
                    "machine": machine,
                    "os": system,
                    "target": target,
                    "date": datetime.now(UTC).isoformat(),
                    "code": revision,
                    "mode": "dry" if args.dry else "full",
                    **before,
                    **extra,
                }
            )
        summary.append(
            {
                "experiment": experiment,
                "variant": variant,
                "median_s": statistics.median(values),
                "min_s": min(values),
                "max_s": max(values),
                "status": "measured",
            }
        )
        print(f"{experiment} {variant}: {len(values)} medidas", flush=True)
        return statistics.median(values)

    def skipped(experiment, reason):
        summary.append({"experiment": experiment, "status": "SKIPPED", "reason": reason})

    if args.with_models and not args.skip_models and os.getenv("HEYRASPI_LLM_MODEL"):
        from model_runs import run_models

        run_models(ROOT, args.dry, record, skipped, summary)
    else:
        for experiment in ["E1", "E2", "E3"]:
            skipped(
                experiment,
                "Motores no configurados o excluidos. No se sustituyen por datos simulados.",
            )

    executable = ROOT / ".local/mosquitto/mosquitto.exe"
    if not executable.exists():
        found = shutil.which("mosquitto")
        executable = Path(found) if found else executable
    if executable.exists():
        from heyraspi.gateway.mqtt import MQTTGateway, MQTTNode, prepare_broker

        counts = [1, 2] if args.dry else [1, 10, 50, 100]

        async def io_experiment():
            directory = ROOT / ".local/bench-mqtt"
            directory.mkdir(parents=True, exist_ok=True)
            creds = {
                "gateway": secrets.token_urlsafe(32),
                **{"node" + str(i): secrets.token_urlsafe(32) for i in range(max(counts))},
            }
            (directory / "credentials.json").write_text(json.dumps(creds))
            config, credentials = prepare_broker(directory, executable.parent, 18886)
            log = (directory / "broker.log").open("w")
            broker = subprocess.Popen([str(executable), "-c", str(config)], stdout=log, stderr=log)
            gateway = None
            nodes = []
            try:
                await asyncio.sleep(0.25)
                gateway = MQTTGateway("127.0.0.1", 18886, credentials["gateway"])
                for i in range(max(counts)):
                    gateway.add_node("node" + str(i), "Nodo " + str(i), "Banco")
                await gateway.start()
                for i in range(max(counts)):
                    node = MQTTNode(
                        "node" + str(i), "127.0.0.1", 18886, credentials["node" + str(i)]
                    )
                    await asyncio.to_thread(node.start)
                    nodes.append(node)
                await asyncio.sleep(0.15)
                for count in counts:
                    for concurrent in [False, True]:
                        values = []
                        for repetition in range(12):
                            started = time.perf_counter()
                            requests = [
                                gateway.command(
                                    "light.node" + str(i), "get", None, secrets.token_hex(16)
                                )
                                for i in range(count)
                            ]
                            if concurrent:
                                await asyncio.wait_for(asyncio.gather(*requests), 10)
                            else:
                                for request in requests:
                                    await asyncio.wait_for(request, 3)
                            elapsed = time.perf_counter() - started
                            if repetition < 2:
                                continue
                            values.append(elapsed)
                            rows.append(
                                {
                                    "experiment": "E4",
                                    "variant": ("asyncio" if concurrent else "serial")
                                    + " nodes="
                                    + str(count),
                                    "repetition": repetition - 1,
                                    "time_s": elapsed,
                                    "machine": machine,
                                    "os": system,
                                    "target": target,
                                    "date": datetime.now(UTC).isoformat(),
                                    "code": revision,
                                    "mode": "dry" if args.dry else "full",
                                    "transport": "MQTT/Mosquitto real; nodos simulados",
                                }
                            )
                        summary.append(
                            {
                                "experiment": "E4",
                                "variant": ("asyncio" if concurrent else "serial")
                                + " nodes="
                                + str(count),
                                "status": "measured",
                                "median_s": statistics.median(values),
                                "min_s": min(values),
                                "max_s": max(values),
                            }
                        )
            finally:
                for node in nodes:
                    await asyncio.to_thread(node.close)
                if gateway:
                    await gateway.close()
                broker.terminate()
                await asyncio.to_thread(broker.wait, 5)
                log.close()

        asyncio.run(io_experiment())
    else:
        skipped("E4", "Mosquitto no disponible")

    baseline = None
    for workers in [1, 2, 4]:
        tasks = [(i, 100 if args.dry else 100000) for i in range(16)]
        with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as pool:

            def batch(tasks=tasks, pool=pool):
                list(pool.map(cpu_job, tasks))
                return {}

            measured = record("E5", str(workers) + " processes", batch, workers)
        if baseline is None:
            baseline = measured
        summary[-1].update(scaling(baseline, measured, workers))

    def load():
        end = time.perf_counter() + (0.02 if args.dry else args.thermal_seconds / 10)
        while time.perf_counter() < end:
            cpu_job((1, 1000))
            current = thermal()
            if current["temp_c"] is not None and float(current["temp_c"]) >= 80:
                raise RuntimeError("Prueba térmica detenida al alcanzar 80 °C")
        return thermal()

    record("E6", "carga acotada; refrigeración sin comparar", load)
    fields = sorted(set(k for row in rows for k in row))
    with (out / "results.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    report = [
        "# Banco de pruebas de HEY RASPI",
        "",
        f"[Fuente] Ejecución en **{target}**, {machine}, {system}.",
        "[Diseño] Dos calentamientos y diez medidas. Mediana, mínimo y máximo. Temperatura vacía cuando no existe una lectura real.",
        "[Medir] Estos resultados no validan rendimiento en Raspberry Pi.",
        "",
        "| Experimento | Variante | Estado | Mediana (s) | Rango (s) |",
        "|---|---|---|---:|---|",
    ]
    for item in summary:
        median = item.get("median_s")
        low = item.get("min_s")
        high = item.get("max_s")
        report.append(
            f"| {item['experiment']} | {item.get('variant', item.get('reason', ''))} | {item['status']} | {median if median is not None else '—'} | {str(low) + '–' + str(high) if low is not None else '—'} |"
        )
    report.extend(
        [
            "",
            "E2 mide audio sintetizado disponible, no reproducción física. E6 registra la refrigeración existente; comparar con/sin refrigeración exige dos ejecuciones reales seguras. Los experimentos omitidos siguen pendientes.",
        ]
    )
    (out / "INFORME.md").write_text("\n".join(report), encoding="utf-8")
    print(
        json.dumps(
            {
                "rows": len(rows),
                "report": str(out / "INFORME.md"),
                "skipped": [s["experiment"] for s in summary if s["status"] == "SKIPPED"],
                "target": target,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
