import asyncio
import contextlib
import logging
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from typing import Any

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.voice.backends import CanarySTT, EspeakTTS, PiperTTS, SileroEndpoint, WhisperSTT
from heyraspi.voice.errors import NoSpeechDetected, VoiceUnavailable
from heyraspi.voice.pipeline import TTS, VoicePipeline, speech_text

logger = logging.getLogger(__name__)


def laptop_devices() -> tuple[int | None, int | None]:
    """Selecciona entrada y salida del sistema en Windows, Linux o Raspberry Pi."""
    import sounddevice as sd

    devices = list(sd.query_devices())
    hosts = list(sd.query_hostapis())
    default_input, default_output = sd.default.device

    windows_audio = os.name == "nt" or any(
        "WDM-KS" in host["name"] or host["name"] == "MME" for host in hosts
    )
    if not windows_audio:

        def select_available(direction: str, default: int) -> int | None:
            key = f"max_{direction}_channels"
            configured = os.getenv(f"HEYRASPI_{direction.upper()}_DEVICE", "").strip()
            if configured.isdecimal():
                index = int(configured)
                if 0 <= index < len(devices) and devices[index][key]:
                    return index
            if 0 <= default < len(devices) and devices[default][key]:
                return default
            return next(
                (index for index, device in enumerate(devices) if device[key]),
                None,
            )

        return select_available("input", default_input), select_available("output", default_output)

    def microphone_family(name: str) -> str:
        name = name.casefold()
        if "realtek" in name and ("micr" in name or "mic input" in name):
            return "realtek microphone"
        return name.partition(" (")[2].rstrip(")") or name

    def select(direction: str, default: int) -> int | None:
        key = f"max_{direction}_channels"
        configured = os.getenv(f"HEYRASPI_{direction.upper()}_DEVICE", "").strip()
        if configured.isdecimal():
            index = int(configured)
            if 0 <= index < len(devices) and devices[index][key]:
                return index
        if direction == "output":
            # El asignador de Windows resuelve la salida al abrir cada reproducción.
            for index, device in enumerate(devices):
                if (
                    device[key]
                    and hosts[device["hostapi"]]["name"] == "MME"
                    and "sound mapper" in device["name"].casefold()
                ):
                    return index
            return default if 0 <= default < len(devices) and devices[default][key] else None
        if 0 <= default < len(devices) and devices[default][key]:
            name = devices[default]["name"].casefold()
            if "sound mapper" not in name:
                if "WDM-KS" in hosts[devices[default]["hostapi"]]["name"]:
                    return default
                family = microphone_family(name)
                for index, device in enumerate(devices):
                    if (
                        device[key]
                        and "WDM-KS" in hosts[device["hostapi"]]["name"]
                        and microphone_family(device["name"]) == family
                    ):
                        return index
                return default
        for index, device in enumerate(devices):
            if (
                device[key]
                and "WDM-KS" in hosts[device["hostapi"]]["name"]
                and microphone_family(device["name"]) == "realtek microphone"
            ):
                return index
        return default if 0 <= default < len(devices) and devices[default][key] else None

    return select("input", default_input), select("output", default_output)


CANARY_FILES = ("encoder.int8.onnx", "decoder.int8.onnx", "tokens.txt")


def canary_model_path():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    configured = os.getenv("HEYRASPI_CANARY_MODEL", "").strip()
    path = Path(configured).expanduser() if configured else Path(".local/models/canary-int8")
    return path if path.is_absolute() else root / path


def stt_configuration_error(store=None, model_override: str | None = None) -> str:
    from heyraspi.preferences import Preferences, preferences

    prefs = preferences(store) if store is not None else Preferences()
    if prefs.stt_engine == "canary":
        model_dir = canary_model_path()
        missing = [name for name in CANARY_FILES if not (model_dir / name).is_file()]
        if missing:
            return (
                "Falta instalar Canary local. Ejecuta "
                "'.venv/bin/python scripts/install_canary.py' en la Raspberry."
            )
        try:
            __import__("sherpa_onnx")
        except ImportError:
            return (
                "Falta el motor sherpa-onnx. Ejecuta './preparar_pi.sh' "
                "para instalar las dependencias de Raspberry Pi."
            )
        return ""

    model = model_override or os.getenv("HEYRASPI_STT_MODEL", "")
    if not model:
        return "Configura un modelo STT local antes de usar el micrófono"
    return ""


def configured_stt(store=None, model_override: str | None = None) -> CanarySTT | WhisperSTT:
    from heyraspi.preferences import Preferences, preferences

    prefs = preferences(store) if store is not None else Preferences()
    if error := stt_configuration_error(store, model_override):
        raise ValueError(error)
    if prefs.stt_engine == "canary":
        return CanarySTT(str(canary_model_path()), language=prefs.language)
    model = model_override or os.getenv("HEYRASPI_STT_MODEL", "")
    stt = WhisperSTT(model)
    stt.language = prefs.language
    return stt


def configured_tts(store=None) -> TTS:
    _, output_id = laptop_devices()
    piper_model = os.getenv("HEYRASPI_PIPER_MODEL", "")
    if store is not None and store.rows("SELECT value FROM setting WHERE key='app.preferences'"):
        from heyraspi.preferences import preferences

        prefs = preferences(store)
        output_id = prefs.output_device if prefs.output_device is not None else output_id
        from heyraspi.voice.catalog import KOKORO_VOICES, ROOT, VOICES, voice_installed

        if voice_installed(prefs.voice):
            if prefs.voice in KOKORO_VOICES:
                from heyraspi.voice.kokoro import KokoroTTS

                return KokoroTTS(
                    str(ROOT / ".local/models/kokoro"),
                    prefs.voice,
                    output_id,
                    speed=prefs.speed,
                    volume=prefs.volume,
                )
            return PiperTTS(
                str(ROOT / ".local/models" / VOICES[prefs.voice][2]),
                output_id,
                speed=prefs.speed,
                volume=prefs.volume,
            )
    return PiperTTS(piper_model, output_id) if piper_model else EspeakTTS(output_id)


class VoiceService:
    def __init__(self, engine: Engine):
        self.engine = engine
        self.pipeline: VoicePipeline | None = None
        self.model_override: str | None = None
        self.state = "MUTED"
        self.busy = False
        self.muted = True
        self.last_error = ""
        self.continuous = False
        self.continuous_task: asyncio.Task[None] | None = None
        self.preparation_task: asyncio.Task[None] | None = None
        self.prepare_lock = asyncio.Lock()
        self.prepare_state = "idle"
        self.prepared_pipeline: VoicePipeline | None = None
        self.capture_active = False
        self.capture_observers: list[Callable[[bool], None]] = []
        self.privacy_enabled = os.getenv("HEYRASPI_GPIO_MUTE") == "1"
        self.privacy_muted = self.privacy_enabled
        self.privacy_revision = 0
        self.privacy_observers: list[Callable[[bool], None]] = []

    def privacy_status(self) -> dict[str, Any]:
        return {
            "enabled": self.privacy_enabled,
            "muted": self.privacy_muted,
            "continuous": self.continuous,
            "revision": self.privacy_revision,
        }

    def set_privacy_mute(self, value: bool) -> None:
        if self.privacy_muted == value:
            return
        self.privacy_muted = value
        self.privacy_revision += 1
        if value:
            self.mute()
        else:
            self.change("IDLE")
        self.publish_privacy_status()

    async def enable_physical_listening(self) -> None:
        self.set_privacy_mute(False)
        revision = self.privacy_revision
        try:
            await self.set_continuous(True)
        except (Exception, asyncio.CancelledError):
            if self.privacy_revision == revision and not self.continuous:
                self.set_privacy_mute(True)
            raise

    def publish_privacy_status(self) -> None:
        for observer in tuple(self.privacy_observers):
            try:
                observer(self.privacy_muted)
            except Exception:
                logger.exception("No se pudo actualizar el indicador de escucha física")
        self.engine.emit("voice_local", "voice.privacy", self.privacy_status())

    def set_capture_active(self, active: bool) -> None:
        if self.capture_active == active:
            return
        self.capture_active = active
        for observer in tuple(self.capture_observers):
            try:
                observer(active)
            except Exception:
                logger.exception("No se pudo actualizar un indicador de captura")

    def preparation_status(self) -> dict:
        return {
            "state": self.prepare_state,
            "label": {
                "idle": "Voz por preparar",
                "preparing": "Preparando voz y reconocimiento",
                "ready": "Voz preparada",
                "error": "Revisa los modelos de voz",
            }.get(self.prepare_state, "Voz por preparar"),
        }

    def start_preparation(self) -> None:
        if self.preparation_task is None or self.preparation_task.done():
            self.preparation_task = asyncio.create_task(self.warmup())

    async def warmup(self) -> None:
        async with self.prepare_lock:
            if self.pipeline is not None and self.pipeline is self.prepared_pipeline:
                return
            self.prepare_state = "preparing"
            try:
                if self.pipeline is None:
                    await asyncio.to_thread(self.prepare)
                assert self.pipeline is not None
                await asyncio.to_thread(SileroEndpoint().warmup)
                await asyncio.to_thread(self.pipeline.stt.transcribe, bytes(16000 * 2 // 2))
                if hasattr(self.pipeline.tts, "warmup"):
                    await asyncio.to_thread(self.pipeline.tts.warmup)
                self.prepared_pipeline = self.pipeline
                self.prepare_state = "ready"
            except (OSError, ValueError, RuntimeError, ImportError):
                self.prepare_state = "error"

    async def invalidate(self) -> None:
        async with self.prepare_lock:
            self.pipeline = None
            self.prepared_pipeline = None
            self.prepare_state = "idle"

    def mute(self, value: bool = True) -> None:
        self.muted = value
        if value:
            self.continuous = False
        state = "MUTED" if value else "IDLE"
        if self.pipeline:
            self.state = state
            self.pipeline.set_muted(value)
        else:
            self.change(state)
        if value:
            self.engine.store.execute(
                "INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("voice.continuous", "false"),
            )

    def devices(self) -> list[dict[str, Any]]:
        import sounddevice as sd

        input_id, output_id = laptop_devices()
        return [
            {
                "index": i,
                "name": d["name"],
                "input_channels": d["max_input_channels"],
                "output_channels": d["max_output_channels"],
                "selected_input": i == input_id,
                "selected_output": i == output_id,
            }
            for i, d in enumerate(sd.query_devices())
        ]

    def prepare(self) -> None:
        tts = configured_tts(self.engine.store)
        stt = configured_stt(self.engine.store, self.model_override)
        self.pipeline = VoicePipeline(self.engine, stt, tts)

    def change(self, state: str) -> None:
        self.state = state
        self.engine.emit("voice_local", "voice.state", {"state": state})

    async def listen(self, *, identity: Identity | None = None) -> dict[str, Any]:
        if self.privacy_muted:
            return {"state": "MUTED", "text": "El micrófono está silenciado."}
        from sounddevice import PortAudioError

        if self.busy:
            return {"state": "BUSY", "text": "Ya hay una petición de voz en curso."}
        self.busy = True
        self.last_error = ""
        started = time.perf_counter()
        self.muted = False
        try:
            if self.pipeline is None:
                if error := stt_configuration_error(self.engine.store, self.model_override):
                    raise VoiceUnavailable(error)

            self.change("LOADING")
            loop = asyncio.get_running_loop()

            def capture_ready() -> None:
                self.set_capture_active(True)
                if not self.muted:
                    self.change("CAPTURING")

            def notify_capture_ready() -> None:
                loop.call_soon_threadsafe(capture_ready)

            try:
                input_id, _ = laptop_devices()
                from heyraspi.preferences import preferences

                configured_input = preferences(self.engine.store).input_device
                if configured_input is not None:
                    input_id = configured_input
                try:
                    audio = await asyncio.to_thread(
                        SileroEndpoint().capture,
                        input_id,
                        lambda: self.muted,
                        notify_capture_ready,
                    )
                finally:
                    self.set_capture_active(False)
            except NoSpeechDetected:
                raise
            except (PortAudioError, OSError, ValueError) as exc:
                raise VoiceUnavailable(
                    "No se pudo capturar audio. Comprueba que el micrófono seleccionado en el servidor esté disponible."
                ) from exc
            if self.muted:
                return {"state": "MUTED", "text": "Micrófono silenciado."}

            if self.pipeline is None:
                self.change("LOADING_MODEL")
                try:
                    await self.warmup()
                    if self.pipeline is None:
                        raise ValueError("La voz no se pudo preparar")
                except (ImportError, OSError, RuntimeError, ValueError, PortAudioError) as exc:
                    raise VoiceUnavailable(
                        "No se pudo cargar el modelo local de voz. Comprueba que el modelo configurado esté disponible."
                    ) from exc
            if self.muted:
                return {"state": "MUTED", "text": "Micrófono silenciado."}
            assert self.pipeline is not None
            self.pipeline.set_muted(False)
            try:
                result = await self.pipeline.process(audio, identity=identity)
            except PortAudioError as exc:
                raise VoiceUnavailable(
                    "No se pudo reproducir la respuesta. Comprueba la salida de audio del servidor."
                ) from exc
            self.engine.store.audit(
                identity.person_id if identity else "voice_local",
                "voice",
                "voice.completed",
                {
                    "duration_s": round(time.perf_counter() - started, 3),
                    "mode": "manual",
                    "audio_saved": False,
                },
            )
            return result or {"state": "MUTED", "text": "Micrófono silenciado."}
        except NoSpeechDetected as exc:
            return {"state": "NO_SPEECH", "text": str(exc)}
        except VoiceUnavailable as exc:
            self.last_error = str(exc)
            self.change("ERROR")
            raise
        finally:
            self.finish_turn()

    async def set_continuous(self, enabled: bool) -> dict[str, Any]:
        if enabled and self.privacy_muted:
            raise VoiceUnavailable("Quita el silencio del micrófono antes de activar la escucha.")
        if enabled:
            from pathlib import Path

            previous = self.continuous_task
            revision = self.privacy_revision
            if previous is not None and not previous.done() and not self.continuous:
                await asyncio.shield(previous)
                if self.privacy_muted or revision != self.privacy_revision:
                    return {"enabled": False, "mode": "experimental_local_stt"}

            self.last_error = ""
            path = Path(__file__).resolve().parents[3] / ".local/models/faster-whisper-base"
            if not (path / "model.bin").is_file():
                raise VoiceUnavailable("Falta el modelo local de «Oye Raspi» en la Raspberry.")
            if self.continuous_task is None or self.continuous_task.done():
                self.continuous = True
                self.muted = False
                self.continuous_task = asyncio.create_task(self._continuous(path))
                self.engine.store.execute(
                    "INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    ("voice.continuous", "true"),
                )
        else:
            self.continuous = False
            self.engine.store.execute(
                "INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("voice.continuous", "false"),
            )
            self.muted = True
            if self.pipeline:
                self.pipeline.set_muted(True)
            self.change("MUTED")
        if self.privacy_enabled:
            self.publish_privacy_status()
        return {"enabled": self.continuous, "mode": "experimental_local_stt"}

    def finish_turn(self) -> None:
        self.set_capture_active(False)
        self.busy = False
        self.muted = not self.continuous
        if self.pipeline:
            self.pipeline.set_muted(self.muted)
        self.change(
            "WAKE_LISTENING"
            if self.continuous
            else "IDLE"
            if self.privacy_enabled and not self.privacy_muted
            else "MUTED"
        )

    async def _continuous(self, path) -> None:
        from sounddevice import PortAudioError

        from heyraspi.voice.wake import LocalWake

        loop = asyncio.get_running_loop()

        def notify_capture_ready() -> None:
            loop.call_soon_threadsafe(self.set_capture_active, True)

        try:
            wake = await asyncio.to_thread(LocalWake, str(path))
            while self.continuous:
                if self.busy:
                    await asyncio.sleep(0.15)
                    continue
                self.busy = True
                self.muted = False
                self.change("WAKE_LISTENING")
                try:
                    input_id, _ = laptop_devices()
                    from heyraspi.preferences import preferences

                    configured_input = preferences(self.engine.store).input_device
                    if configured_input is not None:
                        input_id = configured_input
                    try:
                        audio = await asyncio.to_thread(
                            SileroEndpoint().capture,
                            input_id,
                            lambda: not self.continuous,
                            notify_capture_ready,
                        )
                    finally:
                        self.set_capture_active(False)
                    if not self.continuous:
                        break
                    pending = self.pipeline is not None and self.pipeline.pending is not None
                    command = "" if pending else await asyncio.to_thread(wake.detect, audio)
                    if command is None or not self.continuous:
                        continue
                    self.change("ACTIVATED")
                    if not command and not pending:
                        self.busy = False
                        await self.notify("Te escucho.")
                        if self.continuous:
                            await self.listen()
                        continue
                    if self.pipeline is None:
                        self.change("LOADING_MODEL")
                        async with self.prepare_lock:
                            if self.pipeline is None:
                                await asyncio.to_thread(self.prepare)
                    if not self.continuous:
                        break
                    assert self.pipeline is not None
                    self.pipeline.set_muted(False)
                    await self.pipeline.process(audio)
                    if not self.continuous:
                        break
                    self.engine.store.audit(
                        "voice_local",
                        "voice",
                        "voice.completed",
                        {"mode": "continuous", "audio_saved": False},
                    )
                except NoSpeechDetected:
                    pass
                finally:
                    self.busy = False
                    if self.continuous:
                        self.change("WAKE_LISTENING")
        except (ImportError, RuntimeError, OSError, ValueError, PortAudioError):
            self.last_error = "No se pudo continuar la escucha. Revisa el micrófono en Ajustes."
            self.continuous = False
            if self.privacy_enabled:
                self.set_privacy_mute(True)
            self.change("ERROR")
        finally:
            self.finish_turn()
            if self.last_error:
                self.change("ERROR")

    async def close(self) -> None:
        if self.preparation_task and not self.preparation_task.done():
            await asyncio.shield(self.preparation_task)
        self.continuous = False
        self.muted = True
        if self.pipeline:
            self.pipeline.set_muted(True)
        if self.privacy_enabled:
            self.publish_privacy_status()
        if self.continuous_task:
            with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(self.continuous_task), 35)
        self.set_capture_active(False)

    async def transcribe_note(
        self, encoded_audio: bytes, *, container: str = "ogg", max_seconds: int = 60
    ) -> str:
        # Only formats produced by supported clients; never a URL or file path.
        if container not in {"ogg", "webm", "mov", "wav"} or max_seconds not in {12, 60}:
            raise ValueError("Formato de audio no admitido")
        if len(encoded_audio) > 1_000_000:
            raise ValueError("La nota supera el límite de tamaño")
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise ValueError("Instala FFmpeg para convertir las notas de voz")

        def decode() -> bytes:
            result = subprocess.run(  # noqa: S603 -- Ejecutable local configurado, argumentos separados y sin shell.
                [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-protocol_whitelist",
                    "pipe",
                    "-f",
                    container,
                    "-i",
                    "pipe:0",
                    "-t",
                    str(max_seconds),
                    "-f",
                    "s16le",
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    "pipe:1",
                ],
                input=encoded_audio,
                capture_output=True,
                timeout=15,
                check=True,
            )
            if len(result.stdout) > 1_920_000:
                raise ValueError("Nota demasiado larga")
            return result.stdout

        pcm = await asyncio.to_thread(decode)
        async with self.prepare_lock:
            if self.pipeline is None:
                await asyncio.to_thread(self.prepare)
            assert self.pipeline is not None
            pipeline = self.pipeline
        async with self.engine.inference_lock:
            parts = []
            for offset in range(0, len(pcm), 384000):
                parts.append(
                    await asyncio.to_thread(pipeline.stt.transcribe, pcm[offset : offset + 384000])
                )
        return " ".join(parts)[:4000]

    async def browser_speech(self, text: str) -> bytes:
        """Return the configured local voice, without touching Raspberry playback."""
        spoken = speech_text(text)[:1000]
        if not spoken:
            raise ValueError("No hay texto para leer.")
        async with self.prepare_lock:
            if self.pipeline is None:
                await asyncio.to_thread(self.prepare)
            assert self.pipeline is not None
            tts = self.pipeline.tts
        synthesize = getattr(tts, "synthesize", None)
        if not callable(synthesize):
            raise VoiceUnavailable(
                "La voz seleccionada no permite generar audio para el navegador."
            )
        return await asyncio.to_thread(synthesize, spoken)

    async def notify(self, text: str) -> None:
        if self.busy:
            raise ValueError("La voz está ocupada")
        self.busy = True
        self.state = "SPEAKING"
        try:
            if self.pipeline:
                self.pipeline.change("SPEAKING")
                tts = self.pipeline.tts
            else:
                tts = await asyncio.to_thread(configured_tts, self.engine.store)
            if spoken := speech_text(text):
                await asyncio.to_thread(tts.speak, spoken)
        finally:
            self.finish_turn()
