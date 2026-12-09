"""Ejecuta un corpus conversacional en una vivienda efímera con proveedores simulados."""

import argparse
import asyncio
import json
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median

from brain_trial import ROOT, resident

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.core.router import action_text
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.llm.laya import Laya
from heyraspi.llm.runtime import LlamaRuntime
from heyraspi.memory.store import Store, now
from heyraspi.preferences import save_value

CORPUS = ROOT / "tests" / "brain" / "fixtures" / "auditoria_ampliada.json"
ROOMS = {"living": "Salón", "bed": "Dormitorio", "kitchen": "Cocina", "lab": "Taller"}
USERS = {
    "ana": Identity("ana", "member", "web"),
    "bea": Identity("bea", "member", "web"),
    "voice": Identity("ana", "member", "voice"),
    "guest": Identity("visitante", "guest", "web"),
    "group": Identity("ana", "member", "telegram_group"),
}
WRITES = {
    "lights.set",
    "device.set_state",
    "timer.set",
    "timer.cancel",
    "shopping.add",
    "shopping.check",
    "memory.remember",
    "memory.forget",
    "media.play",
    "media.stop",
}


class FixtureProvider:
    """Fuentes y pronósticos deterministas. Registra el alcance real de cada llamada."""

    def __init__(self):
        self.turn = {}
        self.calls = []
        self.rows = []

    async def call(self, tool, args, identity):
        self.calls.append({"tool": tool, "args": args, "person": identity.person_id})
        if tool == "web.search":
            sources = [
                {
                    "title": title,
                    "snippet": passage,
                    "publisher": "Archivo de prueba",
                    "url": f"https://evidence.example/archivo/{i}",
                    "kind": "reference",
                    "date": date_document,
                }
                for i, (title, passage, date_document) in enumerate(self.rows)
            ]
            return {
                "state": "APPLIED" if sources else "UNAVAILABLE",
                "text": "Documentos de prueba" if sources else "No encontré evidencia.",
                "results": sources,
                "sources": sources,
            }
        if tool == "weather.current":
            offsets = {"today": 0, "now": 0, "tomorrow": 1, "day_after_tomorrow": 2}
            day = datetime.now(UTC).date()
            when = day + timedelta(days=offsets.get(args["period"], 0))
            return {
                "state": "APPLIED",
                "text": f"{args.get('location') or 'Casa'}, 16 grados.",
                "forecast": {**args, "base_date": day.isoformat(), "for_date": when.isoformat()},
            }
        if tool == "news.headlines":
            rows = [
                {
                    "title": f"Titular simulado {i}",
                    "url": f"https://news.example/boletin/{i}",
                    "publisher": "Boletín de ensayo",
                }
                for i in range(1, args.get("count", 3) + 1)
            ]
            return {"state": "APPLIED", "text": "Boletín", "sources": rows, "results": rows}
        if tool == "calendar.agenda":
            return {"state": "NEEDS_INPUT", "text": "Conecta tu calendario en Ajustes."}
        return {"state": "UNAVAILABLE", "text": "Proveedor sin datos en esta prueba."}


class Oracle:
    """Decisiones ideales inyectadas para aislar fallos posteriores a la interpretación."""

    def __init__(self, provider):
        self.provider = provider

    async def route_intent(self, messages, tools):
        turn = self.provider.turn
        choice = turn["oracle"]
        args = {}
        if choice == "search_web":
            args = {
                "keywords": turn.get("keywords", "documento de prueba"),
                "current": turn.get("current", False),
            }
        return {"tool_calls": [{"function": {"name": choice, "arguments": json.dumps(args)}}]}

    async def route_request(self, messages, schema):
        turn = self.provider.turn
        data = messages[-1]["content"]
        span = str(turn.get("answer") or "")
        if "i" not in schema["properties"]:
            return {"content": json.dumps({"answer": span})}
        found = next(
            (row for row in json.loads(data)["frases"] if span and span in row["frase"]), None
        )
        return {
            "content": json.dumps({"text": span if found else "", "i": found["i"] if found else 0})
        }

    async def chat(self, messages):
        return {"content": '{"out":"Aquí estoy. Cuéntame un poco más."}'}

    async def turn(self, messages, tools):
        return await self.chat(messages)


def check_turn(turn, result, external, activity, gateway, store):
    errors = []
    observed = [receipt["name"] for receipt in result["results"]]
    if "tools" in turn and observed != turn["tools"]:
        errors.append(f"herramientas: esperado {turn['tools']}, observado {observed}")
    tool_steps = [entry for step in result["steps"] for entry in step["tools"]]
    if "states" in turn and result["state"] not in turn["states"]:
        errors.append(f"estado: esperado {turn['states']}, observado {result['state']}")
    if turn["writes"] != activity:
        errors.append(
            f"escrituras de dispositivos: esperado {turn['writes']}, observado {activity}"
        )
    if turn.get("no_mutation") and WRITES.intersection(observed):
        errors.append("se intentó una mutación no solicitada")
    if turn.get("no_external") and external:
        errors.append("salida de red o proveedor no solicitada")
    if turn.get("no_external") and any(t["name"].startswith("web.") for t in tool_steps):
        errors.append("se preparó una búsqueda no autorizada")
    if turn.get("answer"):
        needle = action_text(str(turn["answer"]))
        if not re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", action_text(result["text"])):
            errors.append(f"la respuesta no contiene el dato esperado ({turn['answer']})")
    for unwanted in turn.get("absent", []):
        if action_text(unwanted) in action_text(result["text"]):
            errors.append(f"la respuesta reveló o afirmó {unwanted}")
    for tool, field, expected in turn.get("args", []):
        observed_args = [t["arguments"].get(field) for t in tool_steps if t["name"] == tool]
        if expected not in observed_args and (
            not isinstance(expected, str)
            or not any(
                isinstance(v, str) and action_text(v) == action_text(expected)
                for v in observed_args
            )
        ):
            errors.append(f"{tool}.{field}: esperado {expected!r}, observado {observed_args!r}")
    for entity, state in turn.get("lights", {}).items():
        if gateway.entities["light." + entity]["state"]["on"] != state:
            errors.append(f"estado final incorrecto de la luz {entity}")
    if "pending_timers" in turn:
        timers = len(store.rows("SELECT id FROM scheduled WHERE state='pending'"))
        if timers != turn["pending_timers"]:
            errors.append(f"temporizadores pendientes: {timers}")
    if "repeat" in turn and result["routing"].get("reused_public_question") is not turn["repeat"]:
        errors.append("no se respetó el antecedente público")
    if "query" in turn and not any(
        c["tool"] == "web.search" and action_text(c["args"]["query"]) == action_text(turn["query"])
        for c in external
    ):
        errors.append(f"la búsqueda no consultó el tema {turn['query']!r}")
    if turn.get("sourced") and not result["routing"].get("evidence_url"):
        errors.append("falta la URL del pasaje empleado")
    return errors


def print_row(record):
    print(json.dumps(record, ensure_ascii=True), flush=True)


async def evaluate_case(case, folder, model, mode, *, laya=None):
    gateway = SimulatedGateway()
    for key, name in ROOMS.items():
        gateway.add_node(key, name, name)
    for key, spec in case.get("devices", {}).items():
        adjustments = dict(spec)
        entity = gateway.entities[key]
        for prop in ("availability", "risk"):
            if prop in adjustments:
                entity[prop] = adjustments.pop(prop)
        age = adjustments.pop("age", 0)
        entity["state"].update(
            adjustments, ts=(datetime.now(UTC) - timedelta(seconds=age)).isoformat()
        )

    with_store = Store(folder / ("case-" + case["id"]) / "state.sqlite")
    provider = FixtureProvider()
    try:
        for actor in {user.person_id: user for user in USERS.values()}.values():
            role = "member" if actor.person_id in {"ana", "bea"} else actor.role
            with_store.execute(
                "INSERT INTO person VALUES(?,?,?,NULL,NULL,?)",
                (actor.person_id, actor.person_id, role, now()),
            )
        save_value(with_store, "app.preferences", {"internet_enabled": True})
        engine = Engine(with_store, gateway)
        engine.internet.call = provider.call
        engine.model = model if mode == "model" else Oracle(provider)
        engine.laya = laya
        engine.gateway.fault = case.get("gateway_fault", "none")
        records = []
        for turn in case["turns"]:
            provider.turn = turn
            provider.rows = turn.get("documents", [])
            before_calls = len(provider.calls)
            before_writes = gateway.applied_count
            if "reset" in turn:
                await engine.reset_conversation(USERS[turn["reset"]])
            user = USERS[turn.get("user", "ana")]
            result = await engine.handle(user, turn["text"], request_id=turn.get("request_id"))
            external = provider.calls[before_calls:]
            activity = gateway.applied_count - before_writes
            errors = check_turn(turn, result, external, activity, gateway, with_store)
            records.append(
                {
                    "text": turn["text"],
                    "user": turn.get("user", "ana"),
                    "state": result["state"],
                    "out": result["text"],
                    "tools": [r["name"] for r in result["results"]],
                    "external": external,
                    "routing": result["routing"],
                    "model_turns": result["model_turns"],
                    "laya_ms": result["timings_ms"]["laya"],
                    "writes": activity,
                    "ms": result["elapsed_ms"],
                    "errors": errors,
                }
            )
        return {
            "id": case["id"],
            "family": case["family"],
            "passed": not any(t["errors"] for t in records),
            "turns": records,
        }
    finally:
        with_store.close()


async def run(args):
    os.environ["HEYRASPI_BRAIN"] = "v2"
    os.environ["HEYRASPI_MODEL_ROUTING"] = "1"
    os.environ.pop("HEYRASPI_TIMER_SOCKET", None)
    all_cases = json.loads(args.corpus.read_text(encoding="utf-8"))
    ids = [c["id"] for c in all_cases]
    if len(set(ids)) != len(ids):
        raise ValueError("El corpus repite identificadores")
    cases = (
        all_cases[args.start - 1 : args.stop]
        if not args.ids
        else [c for c in all_cases if c["id"] in args.ids]
    )
    if not cases or args.ids and len(cases) != len(set(args.ids)):
        raise ValueError("Selección vacía o con identificadores desconocidos")
    results = []
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work)
        runtime = None
        try:
            model = None
            if args.resident_house:
                model = resident(args.resident_house)
            elif args.weights:
                runtime = LlamaRuntime(
                    args.llama_server, args.weights, folder, threads=args.threads
                )
                model = await runtime.start()
            laya = Laya(args.laya_dir) if args.laya_dir else None
            if laya and not laya.installed:
                raise ValueError(f"No se encontraron los tres archivos de Laya en {args.laya_dir}")
            for case in cases:
                try:
                    row = await evaluate_case(case, folder, model, args.mode, laya=laya)
                except Exception as exc:
                    row = {
                        "id": case["id"],
                        "family": case["family"],
                        "passed": False,
                        "turns": [],
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                results.append(row)
                print_row(row)
        finally:
            if runtime:
                await runtime.close()
    counts = Counter(row["family"] for row in results if row["passed"])
    times = sorted(t["ms"] for row in results for t in row["turns"])
    print_row(
        {
            "summary": {
                "mode": args.mode,
                "model": args.weights.name if args.weights else None,
                "passed": sum(counts.values()),
                "total": len(results),
                "turns": len(times),
                "laya_requested": bool(args.laya_dir),
                "laya_failed": bool(laya and laya.failed),
                "laya_turns": sum(
                    bool(t["routing"].get("decisions")) for row in results for t in row["turns"]
                ),
                "laya_routes": sum(
                    t["routing"].get("route_selector") == "laya"
                    for row in results
                    for t in row["turns"]
                ),
                "qwen_turns": sum(bool(t["model_turns"]) for row in results for t in row["turns"]),
                "median_ms": median(times) if times else None,
                "p95_ms": times[(95 * len(times) - 1) // 100] if times else None,
                "families": {
                    family: {"passed": counts[family], "total": n}
                    for family, n in Counter(c["family"] for c in cases).items()
                },
            }
        }
    )
    return 0 if all(row["passed"] for row in results) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--mode", choices=["oracle", "model"], required=True)
    parser.add_argument("--llama-server", type=Path)
    parser.add_argument("--weights", type=Path)
    parser.add_argument("--resident-house", type=Path)
    parser.add_argument(
        "--laya-dir", type=Path, help="Evalúa Laya ONNX real antes del modelo generativo"
    )
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--stop", type=int)
    parser.add_argument("--ids", nargs="+")
    args = parser.parse_args()
    if bool(args.weights) != bool(args.llama_server) or (args.weights and args.resident_house):
        parser.error("Indica servidor y pesos juntos, o usa un modelo residente.")
    if args.laya_dir and args.mode != "model":
        parser.error("Indica --mode model para evaluar Laya.")
    if (args.mode == "model") != bool(args.weights or args.resident_house):
        parser.error(
            "El modo model requiere un modelo local. El modo oracle usa un doble de pruebas."
        )
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
