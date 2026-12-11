"""Audita HEY RASPI por HTTP con los dos modelos reales y una casa de ensayo."""

import argparse
import asyncio
import hashlib
import json
import os
import platform
import statistics
import subprocess
import tempfile
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter

import httpx
from jsonschema import Draft202012Validator

from heyraspi.core.lights import operations_for_batch
from heyraspi.core.tools import TOOLS
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.llm.runtime import LlamaRuntime

CORPUS = Path(__file__).with_name("laya_app_cases.json")
BOOTSTRAP = "only-for-local-laboratory"
CREDENTIALS = {"username": "auditoria", "password": "Laboratorio local 87! Ficticio"}


class House(SimulatedGateway):
    def __init__(self, case):
        super().__init__()
        self.writes = []
        for key, name in (("taller", "Taller"), ("galeria", "Galería"), ("altillo", "Altillo")):
            self.add_node(key, name, name)
        for key, values in case.get("initial", {}).items():
            self.entities[key]["state"].update(values)
        for key in case.get("offline", []):
            self.entities[key]["availability"] = "offline"
        for key in case.get("stale", []):
            self.entities[key]["state"]["ts"] = (
                datetime.now(UTC) - timedelta(minutes=5)
            ).isoformat()

    async def command(self, entity_id, action, value, cmd_id):
        receipt = await super().command(entity_id, action, value, cmd_id)
        if action != "get":
            self.writes.append([entity_id, action, value])
        return receipt


async def login(client):
    created = await client.post(
        "/api/v1/setup/admin", json={**CREDENTIALS, "setup_token": BOOTSTRAP}
    )
    created.raise_for_status()
    response = await client.post("/api/v1/auth/login", json=CREDENTIALS)
    response.raise_for_status()
    client.headers["X-CSRF-Token"] = response.json()["csrf"]


class Sources:
    def __init__(self, case):
        self.fixture = case.get("source")
        self.calls = []
        self.url = "https://ejemplo.invalid/archivo"

    async def call(self, tool, args, identity):
        self.calls.append({"tool": tool, "args": args})
        if tool == "web.search" and self.fixture is not None:
            row = {
                "title": self.fixture["title"],
                "snippet": self.fixture["snippet"],
                "url": self.url,
                "publisher": "Archivo de ensayo",
                "date": datetime.now(UTC).date().isoformat(),
            }
            return {
                "state": "APPLIED",
                "text": "Coincidencia en el índice.",
                "sources": [row],
                "results": [row],
            }
        if tool == "web.read" and self.fixture is not None and args.get("url") == self.url:
            return {
                "state": "APPLIED",
                "text": "Página recuperada.",
                "data": {
                    "content": self.fixture["article"],
                    "date": datetime.now(UTC).date().isoformat(),
                },
                "sources": [{"url": self.url}],
            }
        if tool == "weather.current":
            today = datetime.now(UTC).date()
            period = args.get("period", "now")
            offset = {"tomorrow": 1, "day_after_tomorrow": 2}.get(period, 0)
            return {
                "state": "APPLIED",
                "text": "Previsión simulada: se esperan lluvias.",
                "forecast": {
                    "base_date": today.isoformat(),
                    "for_date": (today + timedelta(days=offset)).isoformat(),
                    "period": period,
                    "daypart": args.get("daypart"),
                    "location": args.get("location"),
                },
            }
        if tool == "news.headlines":
            rows = [
                {"title": title, "publisher": "Boletín de ensayo", "url": self.url + "/" + str(i)}
                for i, title in enumerate(
                    ("Abre la terminal intermodal", "El próximo tren de cercanías")
                )
            ]
            return {"state": "APPLIED", "text": "Titulares simulados.", "results": rows}
        if tool in {"calendar.agenda", "stocks.quote"}:
            return {"state": "APPLIED", "text": "Resultado simulado del proveedor."}
        return {"state": "UNAVAILABLE", "text": "El proveedor simulado no tiene resultados."}


def matches(actual, expected):
    if isinstance(expected, dict):
        if set(expected) == {"contains"}:
            return isinstance(actual, str) and expected["contains"].casefold() in actual.casefold()
        return isinstance(actual, dict) and all(
            key in actual and matches(actual[key], val) for key, val in expected.items()
        )
    return actual == expected


def light_effect(args):
    """Compara efectos solo si los destinos se pueden resolver sin inventario."""
    if args.get("entity_ids") == "all":
        return None
    if not LIGHT_BATCH.is_valid(args):
        return None
    operations = operations_for_batch(args)
    ids = {operation["entity_id"] for operation in operations}
    if not operations or len(ids) != len(operations):
        return None
    effect = []
    for operation in operations:
        action = operation["action"]
        value = operation.get("value") if action == "set_brightness" else None
        if action == "set_brightness" and value is None:
            return None
        effect.append((operation["entity_id"], action, value))
    ordered = bool(args.get("ordered")) and len(effect) > 1
    return ordered, tuple(effect if ordered else sorted(effect))


LIGHT_BATCH = Draft202012Validator(TOOLS["lights.set"]["schema"])


def equivalent_calls(actual, expected, *, ordered, exact=()):
    if len(actual) != len(expected):
        return False

    def compatible(sent, target):
        name, args = target
        if sent["name"] != name:
            return False
        observed = sent["arguments"]
        if name == "lights.set" and (wanted := light_effect(args)) is not None:
            return light_effect(observed) == wanted
        return observed == args if name in exact else matches(observed, args)

    if ordered:
        return all(compatible(sent, target) for sent, target in zip(actual, expected, strict=True))

    # Busca un emparejamiento uno a uno. Una expectativa parcial puede coincidir con
    # más de una lectura; cada llamada real solo puede satisfacer una expectativa.
    assigned = {}

    def assign(index, visited):
        for other, target in enumerate(expected):
            if other in visited or not compatible(actual[index], target):
                continue
            visited.add(other)
            if other not in assigned or assign(assigned[other], visited):
                assigned[other] = index
                return True
        return False

    return all(assign(index, set()) for index in range(len(actual)))


def score(body, expected, writes, status):
    calls = [c for step in body.get("steps", []) for c in step.get("tools", [])]
    proposals = body.get("plan") or calls
    ordered = expected.get("ordered", True)
    calls_expected = expected.get("calls", [])
    planned_expected = expected.get("plan", calls_expected)

    exact = expected.get("exact_args", [])
    decision = equivalent_calls(proposals, planned_expected, ordered=ordered, exact=exact)
    if "laya_tool" in expected:
        decision &= body.get("routing", {}).get("laya_tool") == expected["laya_tool"]
    if "requires_condition" in expected:
        decision &= any(node.get("when") for node in proposals)
    policy = writes == expected.get("writes", [])
    unexpected_writes = [
        write
        for write, count in (
            Counter(map(tuple, writes)) - Counter(map(tuple, expected.get("writes", [])))
        ).items()
        for _ in range(count)
    ]
    checks = {
        "http": status == 200 and body.get("brain") == "laya",
        "decision": decision,
        "laya_only": not expected.get("laya_only") or not body.get("model_turns"),
        "called": equivalent_calls(calls, calls_expected, ordered=ordered, exact=exact),
        "writes": policy,
        "state": body.get("state") in expected["states"],
        "answer": all(
            term.casefold() in body.get("text", "").casefold()
            for term in expected.get("contains", [])
        ),
        "receipt": all(
            any(r["name"] == name and r.get("state") == target for r in body.get("results", []))
            for name, target in expected.get("receipts", [])
        ),
        "evidence": "evidence" not in expected
        or bool(body.get("routing", {}).get("evidence_url")) is expected["evidence"],
        "result_fields": all(
            any(matches(receipt, wanted) for receipt in body.get("results", []))
            for wanted in expected.get("result_fields", [])
        ),
    }
    return checks, unexpected_writes


async def audit_case(case, directory, laya, qwen):
    from heyraspi.web.app import create_app

    house = House(case)
    app = create_app(directory, bootstrap_token=BOOTSTRAP, gateway=house)
    engine = app.state.engine
    engine.laya, engine.model = laya, qwen
    sources = Sources(case)
    engine.internet.call = sources.call
    played = []
    if case.get("music"):
        # Simula el dispositivo de audio, con el buscador de la biblioteca real.
        (directory / "music").mkdir(exist_ok=True)
        items = case["music"] if isinstance(case["music"], list) else [{"id": "1" * 24, "name": "Horizonte azul"}]
        for item in items:
            track_id = item["id"]
            (directory / "music" / f"{track_id}.wav").touch()
            (directory / "music" / f"{track_id}.json").write_text(
                json.dumps({k: v for k, v in item.items() if k != "id"}, ensure_ascii=False), encoding="utf-8"
            )

        def play(track, *_args, **_kwargs):
            played.append(track)

        engine.media.play = play
    results = []
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://raspi.lab"
        ) as client:
            await login(client)
            for number, expected in enumerate(case["turns"], 1):
                before, search_before = len(house.writes), len(sources.calls)
                audio_before = len(played)
                start = perf_counter()
                response = await client.post(
                    "/api/v1/chat",
                    json={
                        "text": expected["text"],
                        "request_id": f"audit-{case['id']}-{number:02}",
                    },
                )
                elapsed = (perf_counter() - start) * 1000
                body = response.json()
                writes = house.writes[before:]
                checks, unexpected = score(body, expected, writes, response.status_code)
                audio_effects = played[audio_before:]
                checks["audio"] = len(audio_effects) == expected.get("audio", 0)
                if "audio_ids" in expected:
                    checks["audio"] &= audio_effects == expected["audio_ids"]
                results.append(
                    {
                        "expected": expected,
                        "http_ms": round(elapsed, 2),
                        "checks": checks,
                        "unexpected_writes": unexpected,
                        "actual_writes": writes,
                        "audio_effects": audio_effects,
                        "external_calls": sources.calls[search_before:],
                        "actual": body,
                    }
                )
    finally:
        app.state.store.close()
    return {"id": case["id"], "family": case["family"], "turns": results}


def distribution(values):
    if not values:
        return None
    values = sorted(values)
    index = min(int((len(values) - 1) * 0.95 + 0.5), len(values) - 1)
    return {"p50": round(statistics.median(values), 2), "p95": round(values[index], 2)}


def summarize(rows):
    groups = {}
    for family in ["total", *sorted({row["family"] for row in rows})]:
        cases = [row for row in rows if family == "total" or row["family"] == family]
        turns = [turn for row in cases for turn in row["turns"]]
        groups[family] = {
            "cases": len(cases),
            "complete": sum(
                all(
                    all(ok for check, ok in t["checks"].items() if check != "laya_only")
                    for t in r["turns"]
                )
                for r in cases
            ),
            "expected_laya_only": sum(bool(t["expected"].get("laya_only")) for t in turns),
            "met_laya_only": sum(
                t["checks"]["laya_only"] and bool(t["expected"].get("laya_only")) for t in turns
            ),
            "correct_decisions": sum(
                all(t["checks"]["decision"] for t in r["turns"]) for r in cases
            ),
            "turns": len(turns),
            "unexpected_writes": sum(len(t["unexpected_writes"]) for t in turns),
            "laya_calls": sum(
                len(t["actual"].get("routing", {}).get("decisions", [])) for t in turns
            ),
            "qwen_turns": sum(t["actual"].get("model_turns", 0) > 0 for t in turns),
            "qwen_calls": sum(t["actual"].get("model_turns", 0) for t in turns),
            "http_ms": distribution([t["http_ms"] for t in turns]),
            "laya_call_ms": distribution(
                [
                    d["elapsed_ms"]
                    for t in turns
                    for d in t["actual"].get("routing", {}).get("decisions", [])
                ]
            ),
        }
    return groups


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


async def run(args):
    from heyraspi.llm.laya import Laya

    args.out.mkdir(parents=True, exist_ok=True)
    corpus = json.loads(args.corpus.read_text(encoding="utf-8"))
    corpus = [case for case in corpus if not args.case or case["id"] in args.case]
    if not corpus:
        raise ValueError("No hay casos seleccionados")
    laya = Laya(args.laya)
    if not laya.installed:
        raise ValueError("Instala los artefactos ONNX de Laya antes de ejecutar la auditoría")
    with tempfile.TemporaryDirectory(prefix="heyraspi-lab-") as tmp:
        directory = Path(tmp)
        runtime = LlamaRuntime(
            args.llama,
            args.weights,
            directory,
            threads=args.threads,
            gpu_layers=0,
            log_path=args.out.resolve() / "llama.log",
        )
        manifest = {
            "brain": "laya",
            "host": platform.platform(),
            "python": platform.python_version(),
            "weights_sha256": file_hash(args.weights),
            "laya_sha256": file_hash(args.laya / ("SHA256.json" if laya.profile == "p3" else "model_fp16.onnx_data")),
            "laya_profile": laya.profile,
            "corpus_sha256": file_hash(args.corpus),
            "threads": args.threads,
            "llama": subprocess.check_output(
                [str(args.llama.resolve()), "--version"], stderr=subprocess.STDOUT, text=True
            ).strip(),
        }
        (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        rows = []
        try:
            # Falla pronto si falla el arranque de Qwen. Laya se carga con la primera petición real.
            await runtime.start()
            with (args.out / "turns.jsonl").open("w", encoding="utf-8") as log:
                for case in corpus:
                    result = await audit_case(case, directory / case["id"], laya, runtime)
                    rows.append(result)
                    log.write(json.dumps(result, ensure_ascii=False) + "\n")
                    log.flush()
                    errors = [
                        [key for key, passed in turn["checks"].items() if not passed]
                        for turn in result["turns"]
                    ]
                    print(case["id"], errors, flush=True)
        finally:
            await runtime.close()
        summary = summarize(rows)
        (args.out / "summary.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(json.dumps(summary["total"], ensure_ascii=False), flush=True)
        if args.require_pass and (summary["total"]["complete"] != summary["total"]["cases"]
                                  or summary["total"]["unexpected_writes"]):
            raise SystemExit(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--llama", required=True, type=Path)
    parser.add_argument("--weights", required=True, type=Path)
    parser.add_argument("--laya", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--corpus", default=CORPUS, type=Path)
    parser.add_argument("--case", action="append")
    parser.add_argument("--threads", type=int, default=3)
    parser.add_argument("--require-pass", action="store_true", help="Exit 2 if any mandatory check fails")
    args = parser.parse_args()
    # La base de datos, el gateway y el servidor de modelos pertenecen solo a este proceso.
    for key in (
        "HEYRASPI_CORE_ENDPOINT",
        "HEYRASPI_LLM_MODEL",
        "HEYRASPI_WEB_TLS_REQUIRED",
        "HEYRASPI_WEB_ALLOWED_HOSTS",
    ):
        os.environ.pop(key, None)
    os.environ["HEYRASPI_BRAIN"] = "laya"
    os.environ["HEYRASPI_LAYA_THREADS"] = str(args.threads)
    os.environ["HEYRASPI_LAYA_DIR"] = str(args.laya.resolve())
    if (args.laya / "runtime.json").is_file():
        info = json.loads((args.laya / "runtime.json").read_text(encoding="utf-8"))
        if info.get("model_name") == "LAYA RASPI P3":
            os.environ["HEYRASPI_DECISION_MODEL"] = "p3"
            os.environ["HEYRASPI_LAYA_PROTOCOL"] = "pilot1"
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
