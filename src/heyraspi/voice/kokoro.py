"""Kokoro local con ONNX Runtime y el fonetizador de Piper."""

import io
import json
import re
import threading
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np
import onnxruntime as ort
from piper.phonemize_espeak import EspeakPhonemizer


@lru_cache(maxsize=1)
def load_model(directory: str):
    root = Path(directory)
    settings = ort.SessionOptions()
    settings.intra_op_num_threads = 2
    settings.inter_op_num_threads = 1
    session = ort.InferenceSession(
        str(root / "kokoro-v1.0.onnx"),
        sess_options=settings,
        providers=["CPUExecutionProvider"],
    )
    with np.load(root / "voices-v1.0.bin", allow_pickle=False) as archive:
        from heyraspi.voice.catalog import KOKORO_VOICES

        voices = {name: archive[name] for name in KOKORO_VOICES}
    vocab = json.loads((root / "config.json").read_text(encoding="utf-8"))["vocab"]
    return session, voices, vocab, EspeakPhonemizer(), threading.Lock()


class KokoroTTS:
    def __init__(
        self,
        directory: str,
        voice: str,
        output_device: int | None = None,
        *,
        speed: float = 1.0,
        volume: float = 1.0,
    ):
        self.session, self.voices, self.vocab, self.phonemizer, self.lock = load_model(directory)
        if voice not in self.voices:
            raise ValueError("La voz no está instalada")
        self.voice, self.output_device, self.speed, self.volume = (
            voice,
            output_device,
            speed,
            volume,
        )
        self.language = "es" if voice.startswith("e") else "en-us"

    def chunks(self, text: str):
        # Los marcadores visuales del chat no se pronuncian.
        cleaned = re.sub(r"[*#\x60]", "", text[:1000])
        with self.lock:
            phrases = self.phonemizer.phonemize(self.language, cleaned)
        for phrase in phrases:
            tokens = [self.vocab[symbol] for symbol in phrase if symbol in self.vocab]
            for start in range(0, len(tokens), 450):
                part = tokens[start : start + 450]
                with self.lock:
                    audio = self.session.run(
                        None,
                        {
                            "input_ids": np.array([[0, *part, 0]], dtype=np.int64),
                            "style": self.voices[self.voice][len(part)].astype(np.float32),
                            "speed": np.array([self.speed], dtype=np.float32),
                        },
                    )[0]
                yield np.clip(audio * self.volume, -1, 1).astype(np.float32), 24000

    def warmup(self) -> None:
        for _ in self.chunks("Ready." if self.language.startswith("en") else "Listo."):
            pass

    def synthesize(self, text: str) -> bytes:
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as target:
            target.setnchannels(1)
            target.setsampwidth(2)
            target.setframerate(24000)
            for samples, _ in self.chunks(text):
                target.writeframes((samples * 32767).astype("<i2").tobytes())
        return buffer.getvalue()

    def speak(self, text: str) -> None:
        import sounddevice as sd

        for samples, rate in self.chunks(text):
            sd.play(samples, rate, device=self.output_device, blocking=True)
