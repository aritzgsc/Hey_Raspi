"""Alternativa de síntesis local del PC, ejecutada en un proceso separado."""

import ctypes
import importlib.util
import io
import sys
import wave
from pathlib import Path


def synthesize(text: str) -> bytes:
    spec = importlib.util.find_spec("piper")
    if spec is None or spec.origin is None:
        raise RuntimeError("Instala el extra de voz de Piper")
    directory = Path(spec.origin).parent
    libraries = list(directory.glob("espeakbridge.*"))
    native = next((p for p in libraries if p.suffix in {".pyd", ".so"}), None)
    if native is None:
        raise RuntimeError("No está disponible eSpeak NG; configura Piper con un modelo")
    dll = ctypes.CDLL(str(native))
    dll.espeak_Initialize.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    dll.espeak_Initialize.restype = ctypes.c_int
    rate = dll.espeak_Initialize(2, 0, str(directory).encode(), 0)
    if rate <= 0:
        raise RuntimeError("No se pudo iniciar el sintetizador")
    chunks: list[bytes] = []
    callback_type = ctypes.CFUNCTYPE(
        ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p
    )

    @callback_type
    def callback(samples, count, events):
        if samples and count > 0:
            chunks.append(ctypes.string_at(samples, count * 2))
        return 0

    dll.espeak_SetSynthCallback.argtypes = [callback_type]
    dll.espeak_SetSynthCallback(callback)
    dll.espeak_SetVoiceByName.argtypes = [ctypes.c_char_p]
    if dll.espeak_SetVoiceByName(b"es") != 0:
        raise RuntimeError("La voz española no está disponible")
    dll.espeak_SetParameter(1, 165, 0)
    dll.espeak_Synth.argtypes = [
        ctypes.c_char_p,
        ctypes.c_size_t,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    data = text[:1000].encode("utf-8")
    result = dll.espeak_Synth(data, len(data) + 1, 0, 1, 0, 0x1001, None, None)
    if result != 0:
        raise RuntimeError("La síntesis ha fallado")
    dll.espeak_Synchronize()
    dll.espeak_Terminate()
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(b"".join(chunks))
    return output.getvalue()


if __name__ == "__main__":
    sys.stdout.buffer.write(synthesize(sys.stdin.buffer.read(4000).decode("utf-8")))
