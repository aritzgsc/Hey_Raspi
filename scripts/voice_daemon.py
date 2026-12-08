"""Servicio de voz preparado; requiere un modelo español propio validado. Sin probar en Pi."""

import asyncio
import json
import os
import sys
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from heyraspi.core.rpc import CoreClient, RemoteEngine
from heyraspi.memory.store import Store
from heyraspi.voice.backends import EspeakTTS, OpenWakeWord, PiperTTS, SileroEndpoint, WhisperSTT
from heyraspi.voice.pipeline import VoicePipeline
from heyraspi.voice.service import laptop_devices


async def main():
    import sounddevice as sd

    wake_path = os.getenv("HEYRASPI_WAKE_MODEL", "")
    stt_path = os.getenv("HEYRASPI_STT_MODEL", "")
    if not wake_path or not Path(wake_path).is_file() or not stt_path:
        raise SystemExit(
            "Voz continua no iniciada: configura y valida primero el modelo español de activación y el STT"
        )
    data = Path(os.getenv("HEYRASPI_DATA_DIR", ".local/state"))
    endpoint = (
        os.getenv("HEYRASPI_CORE_ENDPOINT")
        or json.loads((data / "core.active.json").read_text())["endpoint"]
    )
    store = Store(data / "heyraspi.sqlite")
    engine = RemoteEngine(store, CoreClient(endpoint, (data / "ipc.token").read_text().strip()))
    input_id, output_id = laptop_devices()
    tts = (
        PiperTTS(os.environ["HEYRASPI_PIPER_MODEL"], output_id)
        if os.getenv("HEYRASPI_PIPER_MODEL")
        else EspeakTTS(output_id)
    )
    pipeline = VoicePipeline(engine, WhisperSTT(stt_path), tts)
    wake = OpenWakeWord(wake_path)
    pre_roll = deque(maxlen=25)
    try:
        while True:
            rows = store.rows("SELECT value FROM setting WHERE key='voice.muted'")
            muted = not rows or rows[0]["value"] != "false"
            pipeline.set_muted(muted)
            if muted:
                await asyncio.sleep(0.25)
                continue
            activated = False
            with sd.RawInputStream(
                samplerate=16000, channels=1, dtype="int16", device=input_id, blocksize=1280
            ) as stream:
                for _ in range(50):
                    pcm, _ = await asyncio.to_thread(stream.read, 1280)
                    raw = bytes(pcm)
                    pre_roll.append(raw)
                    rows = store.rows("SELECT value FROM setting WHERE key='voice.muted'")
                    if rows and rows[0]["value"] == "true":
                        break
                    if wake.activated(raw):
                        activated = True
                        break
            if activated:
                pipeline.change("ACTIVATED")
                utterance = await asyncio.to_thread(SileroEndpoint().capture, input_id)
                pcm = (b"".join(pre_roll) + utterance)[-384000:]
                await pipeline.process(pcm)
                pre_roll.clear()
                await asyncio.sleep(2)
    finally:
        pipeline.set_muted(True)
        store.close()


if __name__ == "__main__":
    asyncio.run(main())
