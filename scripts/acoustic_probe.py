"""Prueba acústica explícita: frase sintética por altavoz → micrófono → MQTT → respuesta.

Solo el banco reproduce la frase de entrada mientras captura. La aplicación mantiene
semidúplex: la captura termina antes de transcribir y reproducir la respuesta.
No se guarda audio del micrófono ni una transcripción que difiera de la frase de prueba.
"""

import asyncio
import ctypes
import json
import platform
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from manage import load_env

from heyraspi.core.engine import Engine
from heyraspi.core.router import normalize
from heyraspi.gateway.runtime import BrokerRuntime
from heyraspi.memory.store import Store
from heyraspi.voice.backends import EspeakTTS, SileroEndpoint, WhisperSTT
from heyraspi.voice.pipeline import VoicePipeline
from heyraspi.voice.service import laptop_devices


def peak_rss():
    if sys.platform != "win32":
        return None
    from ctypes import wintypes as w

    class Counters(ctypes.Structure):
        _fields_ = [("cb", w.DWORD), ("faults", w.DWORD)] + [
            (name, ctypes.c_size_t)
            for name in [
                "peak",
                "working",
                "peak_paged",
                "paged",
                "peak_nonpaged",
                "nonpaged",
                "pagefile",
                "peak_pagefile",
            ]
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.K32GetProcessMemoryInfo.argtypes = [w.HANDLE, ctypes.POINTER(Counters), w.DWORD]
    kernel.K32GetProcessMemoryInfo.restype = w.BOOL
    data = Counters()
    data.cb = ctypes.sizeof(data)
    return (
        data.peak
        if kernel.K32GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(data), data.cb)
        else None
    )


async def main():
    import os

    load_env()
    input_id, output_id = laptop_devices()
    result = {
        "date": datetime.now(UTC).isoformat(),
        "machine": platform.node(),
        "os": platform.platform(),
        "command": "python scripts/acoustic_probe.py",
        "source": "frase sintética reproducida por altavoz y captada por el micrófono real del portátil",
        "input_device": input_id,
        "output_device": output_id,
        "audio_saved": False,
        "llm_used": False,
        "pi_verified": False,
        "human_listening_verification": False,
    }
    runtime = BrokerRuntime(ROOT, ROOT / ".local/acoustic-probe")
    store = Store(ROOT / ".local/acoustic-probe.sqlite")
    try:
        started = time.perf_counter()
        stt = await asyncio.to_thread(WhisperSTT, os.environ["HEYRASPI_STT_MODEL"])
        result["model_load_s"] = time.perf_counter() - started
        result["stt_model"] = os.environ["HEYRASPI_STT_MODEL"]
        gateway = await runtime.start()
        gateway.add_node("desk", "Escritorio", "Estudio")
        await runtime.provision("desk")
        engine = Engine(store, gateway)
        states = []
        engine.observers.append(
            lambda owner, event, data: (
                states.append(data["state"]) if event == "voice.state" else None
            )
        )
        tts = EspeakTTS(output_id)
        begin_capture = time.perf_counter()
        recording = asyncio.create_task(asyncio.to_thread(SileroEndpoint().capture, input_id))
        await asyncio.sleep(0.6)
        await asyncio.to_thread(tts.speak, "Enciende la luz del escritorio.")
        pcm = await asyncio.wait_for(recording, 15)
        result["capture_wall_s"] = time.perf_counter() - begin_capture
        result["captured_samples_16k"] = len(pcm) // 2

        class MeasuredSTT:
            def transcribe(self, audio):
                started = time.perf_counter()
                text = stt.transcribe(audio)
                result["stt_s"] = time.perf_counter() - started
                matches = normalize(text).strip(" .¿?¡!") == "enciende la luz del escritorio"
                result["transcript_matches_test_phrase"] = matches
                result["transcript"] = (
                    text if matches else "Omitida: no coincide con la frase sintética de prueba"
                )
                if not matches:
                    raise ValueError(
                        "La frase acústica no se reconoció exactamente; no se ejecuta ninguna acción"
                    )
                return text

        pipeline = VoicePipeline(engine, MeasuredSTT(), tts)
        pipeline.set_muted(False)
        result["result"] = await pipeline.process(pcm)
        pipeline.set_muted(True)
        del pcm
        result["states"] = states
        result["reply_playback_api_completed"] = True
        result["mqtt_transport"] = "Mosquitto real + proceso Python simulado"
        result["status"] = "passed" if result["result"]["state"] == "APPLIED" else "failed"
    except Exception as exc:
        result["status"] = "failed"
        result["error"] = type(exc).__name__
        result["error_detail"] = str(exc)[:300]
    finally:
        result["peak_working_set_this_process_bytes"] = peak_rss()
        await runtime.close()
        store.close()
        (ROOT / "reports/acoustic_probe.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
