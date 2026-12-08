"""Captura nativa acotada y conversión a PCM mono de 16 kHz, siempre en memoria."""

import math
import queue
import threading
from collections.abc import Callable, Generator
from typing import Any

import av
import numpy as np


class PCMConverter:
    def __init__(self, sample_rate: int, channels: int):
        if not 8000 <= sample_rate <= 96000 or channels not in {1, 2}:
            raise ValueError("Formato de entrada no admitido")
        self.sample_rate, self.channels = sample_rate, channels
        self.resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)

    def convert(self, audio: np.ndarray) -> bytes:
        if audio.ndim != 2 or audio.shape[1] != self.channels or audio.dtype != np.int16:
            raise ValueError("Bloque PCM no válido")
        frame = av.AudioFrame.from_ndarray(
            np.ascontiguousarray(audio).reshape(1, -1),
            format="s16",
            layout="stereo" if self.channels == 2 else "mono",
        )
        frame.sample_rate = self.sample_rate
        return b"".join(part.to_ndarray().tobytes() for part in self.resampler.resample(frame))

    def finish(self) -> bytes:
        return b"".join(part.to_ndarray().tobytes() for part in self.resampler.resample(None))


def microphone_pcm(
    device: int | None = None,
    *,
    seconds: float = 12,
    cancelled: Callable[[], bool] | None = None,
) -> Generator[bytes]:
    import sounddevice as sd

    if not 0 < seconds <= 12:
        raise ValueError("La captura debe durar como máximo 12 segundos")
    info = sd.query_devices(device, "input")
    host = sd.query_hostapis(info["hostapi"])
    rate = int(info["default_samplerate"])
    channels = min(2, int(info["max_input_channels"])) if "WDM-KS" in host["name"] else 1
    converter = PCMConverter(rate, channels)
    blocks: queue.Queue[np.ndarray] = queue.Queue(maxsize=16)
    lost = threading.Event()

    def callback(data: Any, frames: int, timing: Any, status: Any) -> None:
        if status:
            lost.set()
        try:
            blocks.put_nowait(data.copy())
        except queue.Full:
            lost.set()
            raise sd.CallbackAbort from None

    with sd.InputStream(
        samplerate=rate,
        channels=channels,
        dtype="int16",
        device=device,
        blocksize=rate // 10,
        callback=callback,
    ):
        for _ in range(math.ceil(seconds * 10 - 1e-9)):
            if cancelled and cancelled():
                return
            if lost.is_set():
                raise ValueError("La captura ha perdido audio; vuelve a intentarlo")
            try:
                block = blocks.get(timeout=2)
            except queue.Empty as exc:
                raise ValueError("El micrófono no está entregando audio") from exc
            if chunk := converter.convert(block):
                yield chunk
    if chunk := converter.finish():
        yield chunk
