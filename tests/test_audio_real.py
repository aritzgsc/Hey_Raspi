import io
import wave

from heyraspi.voice.backends import EspeakTTS


def test_spanish_tts_produces_pcm_without_creating_audio_files():
    data = EspeakTTS().synthesize("Enciende la luz del escritorio.")
    with wave.open(io.BytesIO(data), "rb") as audio:
        assert audio.getnchannels() == 1
        assert audio.getsampwidth() == 2
        assert audio.getnframes() > audio.getframerate()
