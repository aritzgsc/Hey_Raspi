"""Selección de cuatro voces locales; fuentes y licencias en docs/RETOQUES_FINALES.md."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VOICES = {
    "davefx": ("Dave · español de España · chico", "es", "piper/es_ES-davefx-medium.onnx"),
    "daniela": ("Daniela · español de Argentina · chica", "es", "piper/es_AR-daniela-high.onnx"),
    "am_fenrir": ("Fenrir · inglés americano · chico", "en", "kokoro/kokoro-v1.0.onnx"),
    "af_heart": ("Heart · inglés americano · chica", "en", "kokoro/kokoro-v1.0.onnx"),
}
KOKORO_VOICES = frozenset(name for name, voice in VOICES.items() if voice[2].startswith("kokoro/"))
RETIRED_VOICES = {
    "em_alex": "davefx",
    "sharvard": "davefx",
    "ef_dora": "daniela",
    "lessac": "af_heart",
    "am_michael": "am_fenrir",
}


def voice_installed(name: str) -> bool:
    files = [ROOT / ".local/models" / VOICES[name][2]]
    if name in KOKORO_VOICES:
        files += [
            ROOT / ".local/models/kokoro" / part for part in ("config.json", "voices-v1.0.bin")
        ]
    else:
        files += [files[0].with_suffix(".onnx.json")]
    return all(file.is_file() for file in files)
