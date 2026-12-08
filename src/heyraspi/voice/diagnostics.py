"""Medidas locales de nivel PCM; no almacena ni transmite muestras de micrófono."""

from __future__ import annotations

import math

import numpy as np


def _dbfs(level: float) -> float:
    return round(20 * math.log10(max(level, 1e-6)), 1)


def pcm_levels(audio: np.ndarray, sample_rate: int) -> dict[str, int | float | list[float]]:
    """Resume nivel, saturación y silencio de PCM mono/estéreo int16."""
    samples = np.asarray(audio)
    if sample_rate <= 0 or samples.size == 0:
        raise ValueError("Se necesita audio PCM y una frecuencia de muestreo válida")
    if samples.dtype != np.int16:
        raise ValueError("El diagnóstico espera muestras PCM int16")
    if samples.ndim == 1:
        samples = samples[:, None]
    if samples.ndim != 2 or samples.shape[1] not in {1, 2}:
        raise ValueError("Solo se admite audio mono o estéreo")

    integer = samples.astype(np.int32)
    normalized = integer.astype(np.float64) / 32768
    rms = float(np.sqrt(np.mean(np.square(normalized))))
    peak = float(np.max(np.abs(integer))) / 32768
    channel_rms = np.sqrt(np.mean(np.square(normalized), axis=0))
    clipped = float(np.mean(np.abs(integer) >= 32760) * 100)
    silent = float(np.mean(np.all(integer == 0, axis=1)) * 100)
    return {
        "sample_rate_hz": int(sample_rate),
        "duration_seconds": round(len(samples) / sample_rate, 2),
        "channels": int(samples.shape[1]),
        "rms_dbfs": _dbfs(rms),
        "peak_dbfs": _dbfs(peak),
        "channel_rms_dbfs": [_dbfs(float(level)) for level in channel_rms],
        "clipped_samples_percent": round(clipped, 3),
        "silent_frames_percent": round(silent, 2),
    }
