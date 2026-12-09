"""Latencia de voz local en Windows con audio sintético reproducible."""

import asyncio
import hashlib
import json
import platform
import sys
import time
import wave
from datetime import datetime
from pathlib import Path
from statistics import median
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts"), str(ROOT / "bench")]

from manage import load_env
from voice_measurements import FileReplay, PlaybackClock, WorkingSet
from voice_profiles import output_name, windows_output

from heyraspi.core.engine import Engine
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store
from heyraspi.voice.backends import CanarySTT, PiperTTS, SileroEndpoint, WhisperSTT
from heyraspi.voice.kokoro import KokoroTTS
from heyraspi.voice.pipeline import VoicePipeline


def stats(values):
    return {"n": len(values), "median": median(values), "min": min(values), "max": max(values)}


async def main():
    load_env()
    data = ROOT / ".local/repair/voice-final"
    data.mkdir(parents=True, exist_ok=True)
    output = windows_output()
    report = {
        "date": datetime.now().astimezone().isoformat(),
        "machine": platform.node(),
        "os": platform.platform(),
        "command": sys.argv,
        "scope": "Archivo sintético, salida de Windows",
        "output": output_name(output),
        "pi_verified": False,
    }
    phrase = "¿Quién es el actual ministro de Transportes en España?"
    piper = PiperTTS(str(ROOT / ".local/models/piper/es_ES-davefx-medium.onnx"), output)
    fixture = data / "transportes.wav"
    if not fixture.is_file():
        chunks = list(piper.voice.synthesize(phrase))
        source = np.frombuffer(b"".join(c.audio_int16_bytes for c in chunks), dtype=np.int16)
        pcm = (
            np.interp(
                np.arange(0, len(source), chunks[0].sample_rate / 16000),
                np.arange(len(source)),
                source,
            )
            .astype(np.int16)
            .tobytes()
        )
        with wave.open(str(data / "transportes.wav"), "wb") as target:
            target.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            target.writeframes(pcm)
    else:
        with wave.open(str(fixture), "rb") as source_file:
            if (
                source_file.getnchannels(),
                source_file.getsampwidth(),
                source_file.getframerate(),
            ) != (1, 2, 16000):
                raise ValueError("El banco necesita PCM16 mono a 16 kHz")
            pcm = source_file.readframes(source_file.getnframes())
    report["audio_sha256"] = hashlib.sha256(pcm).hexdigest()
    reference = "--whisper-reference" in sys.argv
    with WorkingSet() as memory:
        started = time.perf_counter()
        stt = (
            WhisperSTT(str(ROOT / ".local/models/faster-whisper-large-v3-turbo"))
            if reference
            else CanarySTT(str(ROOT / ".local/models/canary-int8"))
        )
        report["stt_load_seconds"] = time.perf_counter() - started
        rows = []
        for phase in ["cold", "warmup", "warmup", *["measure"] * 10]:
            started = time.perf_counter()
            text = stt.transcribe(pcm)
            rows.append({"phase": phase, "seconds": time.perf_counter() - started, "text": text})
        report["stt"] = rows
        report["stt_warm"] = stats([r["seconds"] for r in rows if r["phase"] == "measure"])

        if reference:
            target = ROOT / "reports/voice-reference.json"
            report["memory"] = memory.report()
            target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False), flush=True)
            return

        store = Store(data / "state.sqlite")
        try:
            engine = Engine(store, SimulatedGateway())
            voice = VoicePipeline(engine, stt, piper)
            voice.set_muted(False)
            replay = FileReplay(pcm)
            with patch("heyraspi.voice.capture.microphone_pcm", replay.blocks):
                captured = SileroEndpoint().capture()
            captured_at = time.perf_counter()
            clock = PlaybackClock()
            with clock.measure():
                result = await voice.process(captured)
            assert result and clock.first_audio and replay.end_of_speech
            report["full"] = {
                "transcript": result["transcript"],
                "out": result["text"],
                "state": result["state"],
                "endpoint_seconds": captured_at - replay.end_of_speech,
                "end_to_first_audio_seconds": clock.first_audio - replay.end_of_speech,
                "playback_clock": clock.mode,
                "sources": result.get("sources", []),
            }
            report["audit_valid"] = store.verify_audit()
        finally:
            store.close()
        voice_rows = []
        for name, lang in [
            ("am_fenrir", "en"),
            ("af_heart", "en"),
        ]:
            model = KokoroTTS(str(ROOT / ".local/models/kokoro"), name)
            phrase = (
                "Hola, soy Raspi. Estoy aquí para ayudarte."
                if lang == "es"
                else "Hello, I am Raspi. I am here to help."
            )
            t = time.perf_counter()
            parts = model.chunks(phrase)
            first, rate = next(parts)
            first_audio = time.perf_counter() - t
            all_audio = np.concatenate([first, *[audio for audio, _ in parts]])
            with wave.open(str(data / (name + ".wav")), "wb") as target:
                target.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                target.writeframes((all_audio * 32767).astype(np.int16).tobytes())
            voice_rows.append(
                {
                    "voice": name,
                    "language": lang,
                    "first_chunk_seconds": first_audio,
                    "synthesis_seconds": time.perf_counter() - t,
                    "audio_seconds": len(all_audio) / rate,
                }
            )
        report["voices"] = voice_rows
    report["memory"] = memory.report()
    target = ROOT / "reports/voice-responsive.json"
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
