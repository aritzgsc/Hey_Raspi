"""Muestras sintéticas del catálogo local. No abre el micrófono ni reproduce salvo --play."""

import argparse
import json
import platform
import sys
import tempfile
import time
import wave
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from heyraspi.memory.store import Store
from heyraspi.preferences import save_value
from heyraspi.voice.catalog import VOICES, voice_installed
from heyraspi.voice.service import configured_tts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--play", action="store_true")
    args = parser.parse_args()
    target = ROOT / ".local/voice-previews"
    target.mkdir(parents=True, exist_ok=True)
    records = []
    with tempfile.TemporaryDirectory(dir=ROOT / ".local") as temp:
        store = Store(Path(temp) / "samples.sqlite")
        try:
            for name, (label, language, _) in VOICES.items():
                if not voice_installed(name):
                    raise ValueError("Falta instalar la voz " + name)
                save_value(store, "app.preferences", {"voice": name, "language": language})
                start = time.perf_counter()
                model = configured_tts(store)
                loaded = time.perf_counter()
                phrase = (
                    "Hola, soy Raspi. La luz del salón está apagada. ¿En qué puedo ayudarte?"
                    if language == "es"
                    else "Hello, I am Raspi. The living room light is off. How can I help you?"
                )
                if hasattr(model, "chunks"):
                    chunks = list(model.chunks(phrase))
                    samples = np.concatenate([audio.ravel() for audio, _ in chunks])
                    rate = chunks[0][1]
                    pcm = (samples * 32767).astype(np.int16)
                else:
                    chunks = list(model.voice.synthesize(phrase, syn_config=model.config))
                    pcm = np.frombuffer(
                        b"".join(c.audio_int16_bytes for c in chunks), dtype=np.int16
                    )
                    rate = chunks[0].sample_rate
                elapsed = time.perf_counter() - loaded
                if len(pcm) < rate or not np.any(pcm):
                    raise ValueError("La voz no ha generado audio válido: " + name)
                with wave.open(str(target / (name + ".wav")), "wb") as audio:
                    audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                    audio.writeframes(pcm.tobytes())
                records.append(
                    {
                        "voice": name,
                        "label": label,
                        "load_seconds": loaded - start,
                        "synthesis_seconds": elapsed,
                        "audio_seconds": len(pcm) / rate,
                        "sample_rate": rate,
                        "peak": int(np.max(np.abs(pcm.astype(np.int32)))),
                    }
                )
                if args.play:
                    model.speak(phrase)
                print(name, "PCM válido", flush=True)
        finally:
            store.close()
    report = {
        "date": datetime.now().astimezone().isoformat(),
        "machine": platform.node(),
        "os": platform.platform(),
        "command": ".venv\\Scripts\\python.exe bench/voice_catalog.py"
        + (" --play" if args.play else ""),
        "source": "texto sintético; no micrófono",
        "audible_test": args.play,
        "pi_verified": False,
        "voices": records,
    }
    (ROOT / "reports/voice-catalog.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
