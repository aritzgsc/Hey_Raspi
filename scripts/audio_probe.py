import json
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from heyraspi.voice.backends import WindowsSpeech

root = Path(__file__).resolve().parents[1]
audio = WindowsSpeech().synthesize("Oye Raspi. Enciende la luz del escritorio.")
fixture = root / "tests/fixtures/light_on_es.wav"
fixture.parent.mkdir(exist_ok=True, parents=True)
fixture.write_bytes(audio)
with wave.open(str(fixture), "rb") as f:
    print(
        json.dumps(
            {
                "path": str(fixture),
                "rate": f.getframerate(),
                "channels": f.getnchannels(),
                "duration": f.getnframes() / f.getframerate(),
                "kind": "voz sintética de prueba; no micrófono",
            }
        )
    )
