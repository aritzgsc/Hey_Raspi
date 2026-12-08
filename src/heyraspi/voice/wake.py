"""Activación experimental local mediante VAD y un reconocedor ligero."""

import re

from heyraspi.core.router import normalize

WAKE = re.compile(r"^(?:oye|hey|ey|hei|y)[,.\s¡!¿?]+rasp[iy]\b[,.\s¡!¿?]*", re.IGNORECASE)


def command_after_wake(text: str) -> str | None:
    normalized = normalize(text).lstrip("¡¿ ")
    match = WAKE.match(normalized)
    return normalized[match.end() :].strip() if match else None


class LocalWake:
    def __init__(self, model_path: str):
        from faster_whisper import WhisperModel

        self.model = WhisperModel(
            model_path, device="cpu", compute_type="int8", cpu_threads=2, local_files_only=True
        )

    def detect(self, audio: bytes) -> str | None:
        import numpy as np

        data = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768
        # La segunda pasada cubre peticiones que se pronuncian junto a la activación.
        for prompt in ("Oye Raspi. Ey Raspi. Hey Raspi.", None):
            segments, _ = self.model.transcribe(
                data,
                language="es",
                beam_size=1,
                vad_filter=True,
                condition_on_previous_text=False,
                initial_prompt=prompt,
            )
            text = " ".join(segment.text.strip() for segment in segments)
            if (command := command_after_wake(text)) is not None:
                return command
        return None
