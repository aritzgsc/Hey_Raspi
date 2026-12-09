"""Comprobación explícita de E/S; el micrófono nunca se guarda en disco."""

import json
import platform
import sys
from datetime import UTC, datetime
from pathlib import Path

import sounddevice as sd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from manage import load_env

from heyraspi.voice.backends import EspeakTTS
from heyraspi.voice.capture import microphone_pcm
from heyraspi.voice.service import laptop_devices


def main():
    load_env()
    input_id, output_id = laptop_devices()
    captured = 0
    capture_error = None
    try:
        audio = b"".join(microphone_pcm(input_id, seconds=1))
        captured = len(audio) // 2
        del audio
    except (sd.PortAudioError, ValueError) as exc:
        capture_error = str(exc)
    EspeakTTS(output_id).speak("Hola. Soy Raspi. La prueba de audio local ha terminado.")
    result = {
        "date": datetime.now(UTC).isoformat(),
        "machine": platform.node(),
        "os": platform.platform(),
        "command": "python scripts/audio_io_check.py",
        "input": sd.query_devices(input_id)["name"],
        "output": sd.query_devices(output_id)["name"],
        "captured_samples": captured,
        "capture_error": capture_error,
        "sample_rate": 16000,
        "native_sample_rate": sd.query_devices(input_id)["default_samplerate"],
        "capture_api": "callback con conversión PyAV",
        "microphone_saved": False,
        "playback_api_completed": True,
        "human_listening_verification": False,
        "pi_verified": False,
    }
    Path("reports/audio_io.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
