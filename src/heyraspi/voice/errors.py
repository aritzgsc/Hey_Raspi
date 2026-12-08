class NoSpeechDetected(ValueError):
    """La captura o el reconocimiento no produjo una petición hablada."""


class VoiceUnavailable(RuntimeError):
    """Fallo de voz con un mensaje apto para mostrar en el panel."""
