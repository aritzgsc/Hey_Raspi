"""Prepara PCM mono de 16 kHz para pruebas reproducibles en español."""

import io
import wave

import numpy as np

from heyraspi.voice.backends import EspeakTTS, PiperTTS


def synthetic_speech(text: str, piper_model: str | None = None) -> bytes:
    if piper_model:
        voice = PiperTTS(piper_model)
        chunks = list(voice.voice.synthesize(text))
        source = np.frombuffer(b"".join(c.audio_int16_bytes for c in chunks), dtype=np.int16)
        return (
            np.interp(
                np.arange(0, len(source), chunks[0].sample_rate / 16000),
                np.arange(len(source)),
                source,
            )
            .astype(np.int16)
            .tobytes()
        )
    audio = EspeakTTS().synthesize(text)
    with wave.open(io.BytesIO(audio), "rb") as f:
        source = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16)
        target = np.interp(
            np.arange(0, len(source), f.getframerate() / 16000), np.arange(len(source)), source
        ).astype(np.int16)
    return target.tobytes()
