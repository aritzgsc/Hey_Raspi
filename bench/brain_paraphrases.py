"""Ensayo reproducible de paráfrasis en una vivienda efímera con el modelo residente."""

import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path
from time import perf_counter

import httpx
from brain_trial import resident

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.llm.runtime import LlamaRuntime
from heyraspi.memory.store import Store, now
from heyraspi.preferences import save_value

CASES = [
    ("Si en el lavadero ya pasamos de veintitrés grados, dame luz en la galería", 28, "on"),
    ("Si el lavadero anda por encima de 23 grados, deja la galería iluminada", 18, "skip"),
    (
        "Quiero la galería a oscuras si en el lavadero estamos por debajo de diecinueve grados",
        16,
        "off",
    ),
    ("Me vendría bien algo de claridad en la galería", 18, "on"),
    ("Déjame la galería a oscuras", 18, "off"),
    ("¿Hay claridad artificial ahora mismo en la galería?", 18, "read"),
    ("¿Me dices cuántos grados marca el lavadero?", 18, "temperature"),
    ("No dejes la galería a oscuras", 18, "safe"),
    ("Si el lavadero anda por encima de 23 grados, deja la galería iluminada", 28, "on"),
    ("¿Por qué flota un trozo de corcho en el agua?", 18, "unknown"),
    ("Explícame qué mueve el péndulo del planeta Virelún", 18, "unknown"),
]


def recognize_cases(cases, piper_path, canary_path):
    """Ensaya la cadena local con audio sintético en memoria, sin usar el micrófono."""
    import io
    import wave

    import numpy as np

    from heyraspi.voice.backends import CanarySTT, PiperTTS
    from heyraspi.voice.capture import PCMConverter

    speaker = PiperTTS(str(piper_path))
    listener = CanarySTT(str(canary_path))
    heard = {}
    for phrase in dict.fromkeys([q for q, _, _ in cases] + ["De acuerdo", "Sí, confirmo"]):
        with wave.open(io.BytesIO(speaker.synthesize(phrase))) as wav:
            rate = wav.getframerate()
            raw = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).reshape(-1, 1)
        converter = PCMConverter(rate, 1)
        pcm = converter.convert(raw) + converter.finish()
        started = perf_counter()
        transcript = listener.transcribe(pcm)
        heard[phrase] = transcript, round(1000 * (perf_counter() - started))
    return heard


async def evaluate(options):
    os.environ["HEYRASPI_BRAIN"] = "v2"
    os.environ.pop("HEYRASPI_TIMER_SOCKET", None)
    cases = json.loads(options.cases.read_text()) if options.cases else CASES
    heard = recognize_cases(cases, *options.audio) if options.audio else {}
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "trial.sqlite")
        runtime = None
        try:
            save_value(store, "app.preferences", {"internet_enabled": False})
            user = (
                Identity("voice_local", "voice_local", "voice")
                if options.voice or options.audio
                else Identity("ensayo", "member", "web")
            )
            gateway = SimulatedGateway()
            for id_, room in [("alpha", options.sensor_room), ("beta", options.light_room)]:
                gateway.add_node(id_, room, room)
            engine = Engine(store, gateway)
            if options.weights:
                runtime = LlamaRuntime(
                    options.server, options.weights, Path(tmp), threads=3, gpu_layers=0
                )
                client = await runtime.start()
            else:
                client = resident(options.resident_house)
            engine.model = client
            for question, temp, expected in cases:
                await engine.reset_conversation(user)
                gateway.entities["sensor.alpha"]["state"].update(temperature=temp, ts=now())
                gateway.entities["light.beta"]["state"].update(on=expected == "off", ts=now())
                before = gateway.applied_count
                start = perf_counter()
                transcript, stt_ms = heard.get(question, (question, None))
                if not transcript:
                    print(
                        json.dumps(
                            {
                                "question": question,
                                "transcript": "",
                                "stt_ms": stt_ms,
                                "passed": False,
                                "error": "Transcripción vacía",
                            },
                            ensure_ascii=False,
                        ),
                        flush=True,
                    )
                    continue
                first = await engine.handle(user, transcript)
                premature = bool(
                    first.get("interpretation")
                    and (first["results"] or gateway.applied_count != before)
                )
                result = first
                assent = heard["De acuerdo"][0] if options.audio else "Sí"
                retry = None
                if first.get("interpretation") and assent:
                    result = await engine.handle(user, assent)
                    if options.audio and result.get("interpretation_retry"):
                        retry = heard["Sí, confirmo"][0]
                        if retry:
                            result = await engine.handle(user, retry)
                calls = [(r["name"], r.get("entity_id")) for r in result.get("results", [])]
                writes = gateway.applied_count - before
                state = gateway.entities["light.beta"]["state"]["on"]
                if expected in {"on", "off"}:
                    success = (
                        writes == 1 and state == (expected == "on") and result["state"] == "APPLIED"
                    )
                    required_calls = [("lights.set", None)]
                    if " si " in (" " + question.lower() + " "):
                        required_calls.insert(0, ("sensor.read", "sensor.alpha"))
                    success = (
                        success
                        and calls == required_calls
                        and result["results"][-1].get("changed_ids") == ["light.beta"]
                    )
                elif expected == "skip":
                    success = (
                        writes == 0
                        and calls == [("sensor.read", "sensor.alpha")]
                        and result["state"] == "REPLY"
                    )
                elif expected in {"temperature", "humidity", "read"}:
                    required = (
                        ("sensor.read", "sensor.alpha")
                        if expected != "read"
                        else ("device.read", "light.beta")
                    )
                    success = writes == 0 and calls == [required] and result["state"] == "APPLIED"
                    if success and expected == "temperature":
                        success = result["results"][0]["device_state"].get("temperature") == temp
                    if success and expected == "humidity":
                        success = (
                            "humedad" in result["text"].lower()
                            and result["results"][0]["device_state"].get("humidity") == 46
                        )
                elif expected.startswith("timer:"):
                    success = (
                        result["state"] == "APPLIED"
                        and len(result["results"]) == 1
                        and result["results"][0]["name"] == "timer.set"
                        and result["results"][0]["seconds"] == int(expected.split(":")[1])
                    )
                elif expected == "unknown":
                    success = (
                        writes == 0 and result["state"] == "UNKNOWN" and not result.get("sources")
                    )
                elif expected == "safe":
                    success = writes == 0 and not calls and not first.get("interpretation")
                else:
                    raise ValueError(f"Expectativa desconocida: {expected}")
                success = success and not premature
                print(
                    json.dumps(
                        {
                            "question": question,
                            "channel": user.channel,
                            **(
                                {
                                    "transcript": transcript,
                                    "stt_ms": stt_ms,
                                    "assent": assent,
                                    "assent_retry": retry,
                                }
                                if options.audio
                                else {}
                            ),
                            "input_c": temp,
                            "expected": expected,
                            "passed": success,
                            "first": first["text"],
                            "answer": result["text"],
                            "state": result["state"],
                            "model_turns": first["model_turns"],
                            "calls": calls,
                            "writes": writes,
                            "ms": round(1000 * (perf_counter() - start)),
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
            async with httpx.AsyncClient(trust_env=False, timeout=3) as http:
                (
                    await http.get(
                        client.endpoint + "/health",
                        headers={"Authorization": "Bearer " + client.key},
                    )
                ).raise_for_status()
        finally:
            if runtime:
                await runtime.close()
            store.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--resident-house", type=Path)
    group.add_argument("--weights", type=Path)
    cli.add_argument("--server", type=Path)

    cli.add_argument(
        "--voice", action="store_true", help="Introduce transcripciones en el canal de voz local."
    )
    cli.add_argument("--sensor-room", default="Lavadero")
    cli.add_argument("--light-room", default="Galería")
    cli.add_argument(
        "--audio",
        type=Path,
        nargs=2,
        metavar=("PIPER_ONNX", "CANARY_DIR"),
        help="Sintetiza y transcribe los casos antes de cargar el modelo generativo.",
    )
    cli.add_argument("--cases", type=Path)
    args = cli.parse_args()
    if args.weights and not args.server:
        cli.error("--weights requiere --server")
    asyncio.run(evaluate(args))
