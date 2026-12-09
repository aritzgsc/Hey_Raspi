"""Reloj de audio y conjunto de trabajo de los procesos para el banco del portátil."""

import ctypes
import math
import os
import threading
import time
from ctypes import wintypes
from unittest.mock import patch

import numpy as np
import sounddevice as sd

RATE = 16000
BLOCK = RATE // 10 * 2


class Counters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
        (name, ctypes.c_size_t)
        for name in ("peak", "working", "peak_pool", "pool", "peak_np", "np", "page", "peak_page")
    ]


class WorkingSet:
    """Muestreo simultáneo de RAM residente de los procesos incluidos en el banco."""

    def __init__(self):
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        self.kernel.OpenProcess.restype = wintypes.HANDLE
        self.kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.kernel.K32GetProcessMemoryInfo.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(Counters),
            wintypes.DWORD,
        )
        self.kernel.K32GetProcessMemoryInfo.restype = wintypes.BOOL
        self.handles = {}
        self.peaks = {}
        self.peak_sum = 0
        self.lock = threading.Lock()
        self.stop = threading.Event()

    def track(self, label, pid):
        with self.lock:
            handle = self.kernel.OpenProcess(0x1000, False, pid)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            self.handles[label] = handle

    def sample(self):
        with self.lock:
            total = 0
            for label, handle in self.handles.items():
                counters = Counters(cb=ctypes.sizeof(Counters))
                if self.kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                    total += counters.working
                    self.peaks[label] = max(self.peaks.get(label, 0), counters.peak)
            self.peak_sum = max(self.peak_sum, total)

    def __enter__(self):
        self.track("python", os.getpid())

        def monitor():
            while not self.stop.wait(0.05):
                self.sample()

        self.thread = threading.Thread(target=monitor, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join()
        self.sample()
        for handle in self.handles.values():
            self.kernel.CloseHandle(handle)

    def report(self):
        return {
            "peak_resident_sum_sampled_bytes": self.peak_sum,
            "process_peak_resident_bytes": self.peaks,
            "interval_s": 0.05,
        }


class PlaybackClock:
    """Marca el primer PCM no nulo a partir del reloj de salida de PortAudio."""

    def __init__(self):
        self.synthesis_ready = None
        self.first_audio = None
        self.mode = None

    def measure(self):
        play = sd.play
        output_stream = sd.OutputStream

        def timed_play(*args, **kwargs):
            if self.synthesis_ready is None:
                self.synthesis_ready = time.perf_counter()
            return play(*args, **kwargs)

        def timed_output_stream(*args, **kwargs):
            callback = kwargs["callback"]
            sample_rate = kwargs["samplerate"]

            def timed_callback(output, frames, timing, status):
                now = time.perf_counter()
                try:
                    callback(output, frames, timing, status)
                finally:
                    if self.first_audio is None:
                        active = np.flatnonzero(np.any(output != 0, axis=1))
                        if active.size:
                            delay = timing.outputBufferDacTime - timing.currentTime
                            if math.isfinite(delay) and 0 <= delay <= 2:
                                self.first_audio = now + delay + int(active[0]) / sample_rate
                                self.mode = "estimated_dac"
                            else:
                                self.first_audio = now
                                self.mode = "output_callback"

            kwargs["callback"] = timed_callback
            return output_stream(*args, **kwargs)

        from contextlib import ExitStack

        stack = ExitStack()
        stack.enter_context(patch.object(sd, "play", timed_play))
        stack.enter_context(patch.object(sd, "OutputStream", timed_output_stream))
        return stack


class FileReplay:
    """Entrega los mismos bloques de 100 ms que el micrófono, con silencio final."""

    def __init__(self, audio):
        pcm = np.frombuffer(audio, dtype=np.int16).astype(np.int32)
        voice = np.flatnonzero(np.abs(pcm) >= 200)
        if not voice.size:
            raise ValueError("El archivo no contiene señal de voz")
        self.speech_duration = (int(voice[-1]) + 1) / RATE
        padding = bytes(5 * RATE)
        self.audio = audio + padding
        self.end_of_speech = None
        self.exhausted = False

    def blocks(self, *_args, **_kwargs):
        started = time.perf_counter()
        self.end_of_speech = started + self.speech_duration
        for end in range(BLOCK, len(self.audio) + 1, BLOCK):
            time.sleep(max(0, started + end / (RATE * 2) - time.perf_counter()))
            yield self.audio[end - BLOCK : end]
        self.exhausted = True
