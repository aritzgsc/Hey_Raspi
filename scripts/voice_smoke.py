import argparse
import asyncio
import json
import os
import platform
import secrets
import sys
import time
import wave
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from audio_fixture import synthetic_speech

from heyraspi.core.engine import Engine
from heyraspi.gateway.runtime import BrokerRuntime
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.llm.runtime import LlamaRuntime
from heyraspi.memory.store import Store
from heyraspi.voice.service import configured_stt, configured_tts

root = Path(__file__).resolve().parents[1]
start = time.perf_counter()
parser = argparse.ArgumentParser(description="Demostración de voz del perfil local")
parser.add_argument("model")
parser.add_argument("--chat", action="store_true")
parser.add_argument("--report-dir", type=Path, default=root / "reports")
args = parser.parse_args()
model, chat = args.model, args.chat
phrase = (
    "¿De qué color suele ser el cielo despejado?" if chat else "Enciende la luz del escritorio."
)
audio = synthetic_speech(phrase, os.getenv("HEYRASPI_PIPER_MODEL"))
fixture = root / "tests/fixtures/light_on_es.wav"
if not chat and not fixture.is_file():
    fixture.parent.mkdir(exist_ok=True, parents=True)
    with wave.open(str(fixture), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes(audio)
preferences_store = Store(root / ".local/state/heyraspi.sqlite")
try:
    stt = configured_stt(preferences_store, model)
    speech = configured_tts(preferences_store)
finally:
    preferences_store.close()
loaded = time.perf_counter()
text = stt.transcribe(audio)
transcribed = time.perf_counter()


async def main():
    data = root / ".local" / ("voice-agent-" + secrets.token_hex(5))
    store = Store(data / "state.sqlite")
    runtime = BrokerRuntime(root, data) if not chat else None
    llama = None
    try:
        if runtime:
            gateway = await runtime.start()
            gateway.add_node("desk", "Escritorio", "Estudio")
            await runtime.provision("desk")
        else:
            gateway = SimulatedGateway()
        engine = Engine(store, gateway)
        if os.getenv("HEYRASPI_LLM_WEIGHTS"):
            llama = LlamaRuntime(
                Path(os.environ["HEYRASPI_LLM_SERVER"]),
                Path(os.environ["HEYRASPI_LLM_WEIGHTS"]),
                data,
            )
            await llama.start()
            engine.model = llama
        from heyraspi.core.models import Identity

        reply_started = time.perf_counter()
        result = await engine.handle(Identity("voice_local", "voice_local", "voice"), text)
        reply_seconds = time.perf_counter() - reply_started
        speech.speak(result["text"])
        report = {
            "date": datetime.now(UTC).isoformat(),
            "machine": platform.node(),
            "os": platform.platform(),
            "cpu": platform.processor(),
            "command": " ".join(["make.cmd", "demo-voz", *sys.argv[2:]]),
            "mode": "chat" if chat else "device",
            "llm_model": os.getenv("HEYRASPI_LLM_MODEL") if llama else None,
            "reply_seconds": reply_seconds,
            "source": "archivo sintético Piper; no micrófono"
            if os.getenv("HEYRASPI_PIPER_MODEL")
            else "archivo sintético eSpeak; no micrófono",
            "stt_model": model if type(stt).__name__ == "WhisperSTT" else "canary-180m-flash-int8",
            "stt_engine": type(stt).__name__,
            "scope": "solo PC; modelo sin seleccionar para Pi",
            "load_seconds": loaded - start,
            "stt_seconds": transcribed - loaded,
            "transcript": text,
            "result": result,
            "tts_engine": type(speech).__name__,
            "reply_playback_api_completed": True,
            "transport": "llama.cpp local"
            + (" + Mosquitto real y nodo Python en otro proceso" if runtime else ""),
            "pi_verified": False,
        }
        name = "voice_chat.json" if chat else "voice_smoke.json"
        for destination in [root / ".local" / name, args.report_dir / name]:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        print(
            json.dumps(
                {"text": text, "state": result["state"], "tts_engine": type(speech).__name__}
            )
        )
        passed = (
            result["state"] == "REPLY" and "azul" in result["text"].casefold()
            if chat
            else result["state"] == "APPLIED"
        )
        return 0 if passed else 1
    finally:
        if llama:
            await llama.close()
        if runtime:
            await runtime.close()
        store.close()


raise SystemExit(asyncio.run(main()))
