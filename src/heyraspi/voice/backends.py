import base64
import io
import json
import os
import subprocess
import sys
import threading
import wave
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import numpy as np

from heyraspi.voice.errors import NoSpeechDetected


def read_wav(path: str | Path) -> bytes:
    with wave.open(str(path), "rb") as f:
        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Usa WAV PCM de 16 kHz, mono y 16 bits")
        if f.getnframes() > 16000 * 12:
            raise ValueError("El audio supera los 12 segundos")
        return f.readframes(f.getnframes())


class WhisperSTT:
    def __init__(self, model_path: str, threads: int = 2):
        self.language = "es"
        from faster_whisper import WhisperModel

        self.model = WhisperModel(
            model_path,
            device="cpu",
            compute_type="int8",
            cpu_threads=threads,
            local_files_only=True,
        )

    def transcribe(self, audio: bytes) -> str:
        if len(audio) > 16000 * 2 * 12:
            raise ValueError("Audio demasiado largo")
        data = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768
        segments, _ = self.model.transcribe(
            data,
            language=self.language,
            beam_size=1,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        return " ".join(segment.text.strip() for segment in segments).strip()


class CanarySTT:
    """Reconocimiento local español/inglés con un modelo ONNX de 180 M parámetros."""

    def __init__(self, model_path: str, *, language: str = "es", threads: int = 2):
        from sherpa_onnx import OfflineRecognizer

        root = Path(model_path)
        self.model = OfflineRecognizer.from_nemo_canary(
            encoder=str(root / "encoder.int8.onnx"),
            decoder=str(root / "decoder.int8.onnx"),
            tokens=str(root / "tokens.txt"),
            src_lang=language,
            tgt_lang=language,
            num_threads=threads,
            feature_dim=80,
        )
        self.language = language

    def transcribe(self, audio: bytes) -> str:
        if not audio or len(audio) % 2 or len(audio) > 16000 * 2 * 12:
            raise ValueError("Audio PCM no válido o demasiado largo")
        samples = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768
        text = self._decode(samples)
        if self.language == "es":
            from heyraspi.core.home_orders import ORDER, clean, incomplete_device_phrase

            # Una segunda segmentación solo merece la pena si se ha oído el equipo sin la acción.
            target = incomplete_device_phrase(text)
            if target:
                retry = self._decode(np.pad(samples, (0, 1600)))
                match = ORDER.fullmatch(clean(retry))
                if match and match["target"] == target:
                    return retry
        return text

    def _decode(self, samples) -> str:
        stream = self.model.create_stream()
        stream.accept_waveform(16000, samples)
        self.model.decode_stream(stream)
        return stream.result.text.strip()


class PiperTTS:
    def __init__(
        self,
        model_path: str,
        output_device: int | None = None,
        *,
        speed: float = 1.0,
        volume: float = 1.0,
    ):
        from piper import PiperVoice
        from piper.config import SynthesisConfig

        self.voice = PiperVoice.load(model_path)
        self.output_device = output_device
        self.config = SynthesisConfig(length_scale=1 / speed, volume=volume)
        self.synthesis_lock = threading.Lock()

    def warmup(self) -> None:
        self.synthesize("Listo.")

    def synthesize(self, text: str) -> bytes:
        """Generate local WAV without opening any playback device."""
        buffer = io.BytesIO()
        with self.synthesis_lock, wave.open(buffer, "wb") as target:
            target.setnchannels(1)
            target.setsampwidth(2)
            target.setframerate(self.voice.config.sample_rate)
            for chunk in self.voice.synthesize(text[:1000], syn_config=self.config):
                target.writeframes(chunk.audio_int16_bytes)
        return buffer.getvalue()

    def speak(self, text: str) -> None:
        import sounddevice as sd

        # Keep the existing chunked physical playback and serialize model use.
        with self.synthesis_lock:
            for chunk in self.voice.synthesize(text[:1000], syn_config=self.config):
                sd.play(
                    np.frombuffer(chunk.audio_int16_bytes, dtype=np.int16),
                    chunk.sample_rate,
                    device=self.output_device,
                    blocking=True,
                )


class WindowsSpeech:
    """Alternativa local del PC; no es el motor seleccionado para la Pi."""

    def __init__(self, output_device: int | None = None):
        self.output_device = output_device

    def synthesize(self, text: str) -> bytes:
        if sys.platform != "win32":
            raise RuntimeError("Configura Piper en este sistema")
        script = r"""
Add-Type -AssemblyName System.Speech
$s=New-Object System.Speech.Synthesis.SpeechSynthesizer
$v=$s.GetInstalledVoices() | Where-Object {$_.VoiceInfo.Culture.Name -like 'es-*'} | Select-Object -First 1
if(-not $v){throw 'No hay una voz local en español. Configura un modelo Piper.'}
$s.SelectVoice($v.VoiceInfo.Name)
$m=New-Object System.IO.MemoryStream
$s.SetOutputToWaveStream($m)
$s.Speak([Console]::In.ReadToEnd())
$s.Dispose()
[Console]::Out.Write([Convert]::ToBase64String($m.ToArray()))
"""
        encoded = base64.b64encode(script.encode("utf-16-le")).decode()
        executable = (
            Path(os.environ.get("SystemRoot", r"C:\Windows"))
            / "System32/WindowsPowerShell/v1.0/powershell.exe"
        )
        result = subprocess.run(  # noqa: S603 -- Ejecutable local configurado, argumentos separados y sin shell.
            [str(executable), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            input=text[:1000].encode("utf-8"),
            capture_output=True,
            timeout=30,
            creationflags=0x08000000,
            check=True,
        )
        return base64.b64decode(result.stdout)

    def speak(self, text: str) -> None:
        import sounddevice as sd

        with wave.open(io.BytesIO(self.synthesize(text)), "rb") as f:
            audio = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16)
            sd.play(audio, f.getframerate(), device=self.output_device, blocking=True)


class JsonProcessSTT:
    """Puente intercambiable hacia Moonshine, whisper.cpp u otro proceso local."""

    def __init__(self, command: list[str]):
        self.command = command

    def transcribe(self, audio: bytes) -> str:
        payload = json.dumps(
            {"pcm_s16le": base64.b64encode(audio).decode(), "sample_rate": 16000, "language": "es"}
        )
        result = subprocess.run(  # noqa: S603 -- Ejecutable local configurado, argumentos separados y sin shell.
            self.command, input=payload, text=True, capture_output=True, timeout=20, check=True
        )
        if len(result.stdout) > 16000:
            raise ValueError("Respuesta STT demasiado grande")
        response = json.loads(result.stdout)
        if not isinstance(response.get("text"), str) or len(response["text"]) > 4000:
            raise ValueError("Respuesta STT no válida")
        return response["text"]


class SileroEndpoint:
    SAMPLE_RATE = 16000
    WINDOW_SAMPLES = 16000  # 1 s de contexto para decidir el final de la frase.
    CHECK_SAMPLES = 3200  # Revisa cada 200 ms tras el remuestreo a 16 kHz.
    PRE_ROLL_SAMPLES = 1600
    POST_ROLL_SAMPLES = 2400

    def warmup(self) -> None:
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        get_speech_timestamps(
            np.zeros(self.SAMPLE_RATE, dtype=np.float32), VadOptions(), sampling_rate=self.SAMPLE_RATE
        )

    def capture(
        self,
        input_device: int | None = None,
        cancelled: Callable[[], bool] | None = None,
        on_ready: Callable[[], None] | None = None,
    ) -> bytes:
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        from heyraspi.voice.capture import microphone_pcm

        chunks: list[Any] = []
        rolling: list[Any] = []
        rolling_samples = 0
        samples_since_check = 0
        spoken = False
        options = VadOptions(min_silence_duration_ms=350, speech_pad_ms=80)
        with closing(microphone_pcm(input_device, cancelled=cancelled)) as blocks:
            for index, block in enumerate(blocks):
                if index == 0 and on_ready is not None:
                    on_ready()
                current = np.frombuffer(block, dtype=np.int16)
                chunks.append(current)
                rolling.append(current)
                rolling_samples += len(current)

                # microphone_pcm puede entregar bloques de distinto tamaño según el
                # remuestreo. Mantén exactamente el último segundo, no los últimos N
                # bloques, para que el VAD no dependa del dispositivo de audio.
                excess = rolling_samples - self.WINDOW_SAMPLES
                while excess > 0 and rolling:
                    if len(rolling[0]) <= excess:
                        removed = rolling.pop(0)
                        rolling_samples -= len(removed)
                        excess -= len(removed)
                    else:
                        rolling[0] = rolling[0][excess:]
                        rolling_samples -= excess
                        excess = 0

                samples_since_check += len(current)
                if samples_since_check < self.CHECK_SAMPLES:
                    continue
                samples_since_check %= self.CHECK_SAMPLES

                # El detector solo vuelve a analizar la ventana reciente, no todo el
                # audio acumulado. La pasada completa se reserva para recortar el final.
                recent = np.concatenate(rolling).astype(np.float32) / 32768
                segments = get_speech_timestamps(
                    recent, options, sampling_rate=self.SAMPLE_RATE
                )
                if segments:
                    spoken = True
                    if len(recent) - segments[-1]["end"] > 8800:
                        break
                elif spoken:
                    break

        if cancelled and cancelled():
            return b""
        if not spoken:
            raise NoSpeechDetected(
                "No he detectado voz. Habla al aparecer «Te escucho» y vuelve a intentarlo."
            )

        pcm = np.concatenate(chunks).astype(np.int16)
        # Reanaliza una sola vez el audio completo para conservar varias palabras
        # y pausas internas, descartando ruido antes y después de la intervención.
        samples = pcm.astype(np.float32) / 32768
        segments = get_speech_timestamps(samples, options, sampling_rate=self.SAMPLE_RATE)
        if not segments:
            raise NoSpeechDetected(
                "No he podido separar una frase de voz clara. Acércate al micrófono y repite."
            )
        start = max(0, int(segments[0]["start"]) - self.PRE_ROLL_SAMPLES)
        end = min(len(pcm), int(segments[-1]["end"]) + self.POST_ROLL_SAMPLES)
        if end <= start:
            raise NoSpeechDetected("No he podido aislar la voz. Vuelve a intentarlo.")
        return pcm[start:end].tobytes()


class OpenWakeWord:
    def __init__(self, model_path: str):
        from openwakeword.model import Model

        self.model = Model(wakeword_models=[model_path], inference_framework="onnx")

    def activated(self, pcm: bytes) -> bool:
        return (
            max(self.model.predict(np.frombuffer(pcm, dtype=np.int16)).values(), default=0) >= 0.5
        )


class EspeakTTS:
    """Alternativa de reserva local: voz sintética robótica, sin modelo neural."""

    def __init__(self, output_device: int | None = None):
        self.output_device = output_device

    def synthesize(self, text: str) -> bytes:
        worker = Path(__file__).with_name("espeak_worker.py")
        result = subprocess.run(  # noqa: S603 -- Ejecutable local configurado, argumentos separados y sin shell.
            [sys.executable, str(worker)],
            input=text[:1000].encode("utf-8"),
            capture_output=True,
            timeout=20,
            check=True,
        )
        if len(result.stdout) > 20_000_000:
            raise RuntimeError("Respuesta de síntesis demasiado grande")
        return result.stdout

    def speak(self, text: str) -> None:
        import sounddevice as sd

        with wave.open(io.BytesIO(self.synthesize(text)), "rb") as f:
            samples = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16)
            sd.play(samples, f.getframerate(), device=self.output_device, blocking=True)
