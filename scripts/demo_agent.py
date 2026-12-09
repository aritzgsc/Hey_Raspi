"""Modelo nativo, lote real por MQTT y síntesis de búsqueda; datos de prueba separados."""

import argparse
import asyncio
import json
import os
import platform
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
from audio_fixture import synthetic_speech
from manage import load_env
from music_setup import install_samples

from heyraspi.core.agent import repeats_source
from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity, PolicyError, Proposal
from heyraspi.gateway.runtime import BrokerRuntime
from heyraspi.llm.runtime import LlamaRuntime
from heyraspi.memory.store import Store
from heyraspi.preferences import Preferences, save_value
from heyraspi.voice.backends import WhisperSTT
from heyraspi.voice.pipeline import VoicePipeline
from heyraspi.voice.service import configured_tts


def source_answer_ok(out: str, fixture: bool) -> bool:
    if not fixture:
        return "miguel marcos" in out.casefold()
    # La fuente dice expresamente que es inventada: rechazarla es una respuesta válida.
    text = out.casefold()
    return "paquito paco" in text or (
        ("fictici" in text or "inventad" in text)
        and ("no puedo confirmar" in text or "no he podido" in text or "no es real" in text)
    )


async def main(args):
    load_env()
    data = ROOT / ".local" / ("agent-demo-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%S"))
    data.mkdir(parents=True)
    store = Store(data / "state.sqlite")
    broker = BrokerRuntime(ROOT, data)
    model = LlamaRuntime(
        Path(os.environ["HEYRASPI_LLM_SERVER"]),
        Path(args.weights or os.environ["HEYRASPI_LLM_WEIGHTS"]),
        data,
        log_path=data / "llama.log",
    )
    if args.all_tools:
        model.progressive_tools = False
    report = {
        "date": datetime.now(UTC).isoformat(),
        "machine": platform.node(),
        "os": platform.platform(),
        "command": " ".join(sys.argv),
        "model_weights": model.weights.name,
        "threads": model.threads,
        "gpu_layers_requested": model.gpu_layers,
        "catalog": "progressive" if model.progressive_tools else "full",
        "transport": "llama.cpp nativo + Mosquitto real + nodos Python",
        "source_mode": "fuente ficticia sin red" if args.fixture else "búsqueda real en Internet",
        "pi_verified": False,
        "cases": [],
    }
    engine = None
    try:
        gateway = await broker.start()
        for node, name, room in [("desk", "Escritorio", "Estudio"), ("living", "Salón", "Salón")]:
            gateway.add_node(node, name, room)
            await broker.provision(node)
        engine = Engine(store, gateway)
        engine.model = model
        engine.observers.append(
            lambda owner, event, data: (
                print(json.dumps({"event": event, **data}, ensure_ascii=False), flush=True)
                if event == "assistant.message"
                else None
            )
        )
        if args.trace_model:
            original_turn = model.turn

            async def observed_turn(messages, tools):
                started = time.perf_counter()
                try:
                    answer = await original_turn(messages, tools)
                except ValueError as exc:
                    print(
                        json.dumps(
                            {
                                "event": "model.error",
                                "reason": str(exc),
                                "server_error": exc.__cause__.response.text[:2000]
                                if isinstance(exc.__cause__, httpx.HTTPStatusError)
                                and exc.__cause__.response.is_stream_consumed
                                else type(exc.__cause__).__name__,
                                "seconds": time.perf_counter() - started,
                            }
                        ),
                        flush=True,
                    )
                    raise
                print(
                    json.dumps(
                        {
                            "event": "model.decision",
                            "seconds": time.perf_counter() - started,
                            "message": answer,
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
                return answer

            model.turn = observed_turn
        if args.fixture:
            engine.internet.transport = httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    content=b"<rss><channel><item><title>Belen Esteban: biografia FICTICIA para probar herramientas</title><description>En esta fuente de prueba, el marido de Belen Esteban se llama Paquito Paco. Este dato es inventado para la prueba y no debe presentarse como un hecho real.</description><link>https://example.org/fixture</link></item></channel></rss>",
                )
            )
        boot = time.perf_counter()
        await model.start()
        report["load_seconds"] = time.perf_counter() - boot
        identity = Identity("voice_local", "voice_local", "voice")
        await engine.execute(
            identity,
            Proposal(
                "lights.set",
                {
                    "entity_ids": "all",
                    "action": "on",
                    "except_ids": [],
                },
            ),
        )
        cases = {
            "compound": "Apaga todas las luces menos la del salón y busca quién es el marido de Belén Esteban.",
            "negation": "No enciendas la luz del escritorio.",
            "chat": "¿Quién eres y qué herramientas tienes disponibles?",
            "paraphrase": "Deja el escritorio a oscuras, por favor.",
        }
        selected = []
        for choice in args.case or ["all"]:
            if choice == "all":
                selected.extend(cases)
            elif choice == "household":
                selected.extend(["music", "news", "compound"])
            else:
                selected.append(choice)
        selected = list(dict.fromkeys(selected))
        cases["music"] = "Oye Raspi, pon música clásica."
        cases["news"] = "Ponme al día con las noticias y explícame por qué importan."
        if "music" in selected:
            if install_samples(data):
                raise ValueError("No se pudieron preparar las pistas de prueba")
            save_value(store, "app.preferences", Preferences(volume=0.33).model_dump())

        for name in selected:
            if name == "paraphrase":
                await engine.execute(
                    identity,
                    Proposal("device.set_state", {"entity_id": "light.desk", "action": "on"}),
                )
            before = len(store.rows("SELECT cmd_id FROM command"))
            started = time.perf_counter()
            playback = None
            if name == "music":
                model_path = os.environ["HEYRASPI_STT_MODEL"]
                pipeline = VoicePipeline(engine, WhisperSTT(model_path), configured_tts(store))
                pipeline.set_muted(False)
                audio = await asyncio.to_thread(synthetic_speech, cases[name])
                result = await pipeline.process(audio)
                if result is None:
                    raise ValueError("La prueba de voz no produjo un resultado")
                playback = engine.media.playing
                await asyncio.sleep(1)
                await asyncio.to_thread(engine.media.stop)
            else:
                result = await engine.handle(identity, cases[name])
            record = {
                "case": name,
                "request": cases[name],
                "seconds": time.perf_counter() - started,
                "reply": result,
                "lights": {
                    key: item["state"]
                    for key, item in gateway.entities.items()
                    if item["class_"] == "light"
                },
            }
            if name == "music":
                track = next((item for item in engine.media.tracks() if item["id"] == playback), {})
                record["playback"] = track
                record["source"] = "audio sintético de eSpeak; salida del portátil"
                record["passed"] = result["state"] == "APPLIED" and "Clásica" in track.get(
                    "tags", []
                )
            elif name == "news":
                record["passed"] = (
                    result["state"] == "APPLIED"
                    and bool(result["sources"])
                    and any(receipt["name"] == "news.headlines" for receipt in result["results"])
                    and not repeats_source(result["out"], result["results"])
                )
            elif name == "paraphrase":
                record["passed"] = (
                    result["state"] == "APPLIED" and record["lights"]["light.desk"]["on"] is False
                )
            elif name == "compound":
                names = [call["name"] for step in result["steps"] for call in step["tools"]]
                record["passed"] = (
                    result["state"] == "APPLIED"
                    and "lights.set" in names
                    and "web.search" in names
                    and record["lights"]["light.desk"]["on"] is False
                    and record["lights"]["light.living"]["on"] is True
                    and (source_answer_ok(result["out"], args.fixture))
                )
            else:
                record["passed"] = (
                    result["state"] == "REPLY"
                    and len(store.rows("SELECT cmd_id FROM command")) == before
                )
            report["cases"].append(record)
            print(json.dumps(record, ensure_ascii=False), flush=True)
            if args.speak and name != "music":
                await asyncio.to_thread(configured_tts().speak, result["out"])
        gateway.entities["light.living"]["risk"] = 3
        before = len(store.rows("SELECT cmd_id FROM command"))
        try:
            await engine.execute(
                identity, Proposal("lights.set", {"entity_ids": "all", "action": "off"})
            )
            report["voice_policy_passed"] = False
        except PolicyError:
            report["voice_policy_passed"] = len(store.rows("SELECT cmd_id FROM command")) == before
        report["audit_valid"] = store.verify_audit()
        report["passed"] = (
            all(c["passed"] for c in report["cases"])
            and report["voice_policy_passed"]
            and report["audit_valid"]
        )
    finally:
        if engine is not None:
            engine.media.stop()
        await model.close()
        await broker.close()
        store.close()
        target = Path(args.report)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Demostración de tool calling local; solo PC")
    parser.add_argument(
        "--fixture",
        action="store_true",
        help="Fuente ficticia y reproducible; no consulta Internet",
    )
    parser.add_argument(
        "--weights", help="Pesos locales alternativos, sin cambiar el perfil normal"
    )
    parser.add_argument(
        "--case",
        choices=["compound", "negation", "chat", "paraphrase", "music", "news", "household", "all"],
        action="append",
    )
    parser.add_argument("--speak", action="store_true")
    parser.add_argument(
        "--all-tools",
        action="store_true",
        help="Expone el catálogo completo para comparar con descubrimiento",
    )
    parser.add_argument(
        "--trace-model",
        action="store_true",
        help="Muestra decisiones de esta prueba sintética antes de validarlas",
    )
    parser.add_argument("--report", default="reports/agent-demo.json")
    raise SystemExit(asyncio.run(main(parser.parse_args())))
