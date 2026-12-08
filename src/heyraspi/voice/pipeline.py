import asyncio
import re
from typing import Any, Protocol

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.core.router import action_text
from heyraspi.voice.errors import NoSpeechDetected


class STT(Protocol):
    def transcribe(self, audio: bytes) -> str: ...


class TTS(Protocol):
    def speak(self, text: str) -> None: ...


def speech_text(text: str) -> str:
    """Prepara una copia para el altavoz y conserva intacta la respuesta del panel."""
    text = re.sub(r"!\[([^\]\n]*)\]\(https?://[^)\s]+\)", r"\1", text)
    text = re.sub(r"\[([^\]\n]+)\]\(https?://[^)\s]+\)", r"\1", text)
    text = re.sub(r"(?m)^[ \t]*(?:[*_-][ \t]*){3,}$", "", text)
    text = re.sub(r"(?m)^[ \t]*(?:#{1,6}[ \t]+|>[ \t]*|[-+*•][ \t]+)", "", text)
    text = re.sub(r"(?m)^[ \t]*\x60{3}[^\n]*$", "", text)
    text = re.sub(r"(\*{1,3}|\x60{1,2})(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    text = re.sub(r"(?<!\w)\*{2,}|\*{2,}(?!\w)", "", text)
    text = re.sub(r"(?<!\w)(_{1,3})(?=\S)(.+?)(?<=\S)\1(?!\w)", r"\2", text)
    return " ".join(text.split())


def confirmation_answer(text: str) -> bool | None:
    reply = action_text(text).replace(",", " ")
    reply = " ".join(reply.split())
    if re.fullmatch(
        r"(?:si(?: confirmo| adelante| hazlo| por favor)?|confirmo|adelante|hazlo|vale|de acuerdo)",
        reply,
    ):
        return True
    if re.fullmatch(r"(?:no(?: gracias| cancela(?:lo)?)?|mejor no|cancela(?:lo)?)", reply):
        return False
    return None


class VoicePipeline:
    def __init__(self, engine: Engine, stt: STT, tts: TTS):
        self.engine, self.stt, self.tts = engine, stt, tts
        self.state = "MUTED"
        self.muted = True
        self.confirmations: dict[str, str] = {}
        self.identity = Identity("voice_local", "voice_local", "voice")
        self.last_spoken: str | None = None

    @property
    def pending(self) -> str | None:
        return self.confirmations.get(self.identity.person_id)

    def change(self, state: str) -> None:
        self.state = state
        self.engine.emit("voice_local", "voice.state", {"state": state})

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        self.change("MUTED" if muted else "IDLE")

    async def progress(self, message: dict) -> None:
        from heyraspi.preferences import preferences

        if self.muted or not preferences(self.engine.store).progress_voice:
            return
        spoken = speech_text(message["out"])
        if not spoken:
            return
        self.change("SPEAKING")
        await asyncio.to_thread(self.tts.speak, spoken)
        self.last_spoken = spoken
        self.change("THINKING")

    async def process(
        self, audio: bytes, *, identity: Identity | None = None
    ) -> dict[str, Any] | None:
        if self.muted or self.state not in {"IDLE", "ACTIVATED", "CAPTURING"}:
            return None
        actor = identity or self.identity
        self.last_spoken = None
        try:
            self.change("TRANSCRIBING")
            async with self.engine.inference_lock:
                text = await asyncio.to_thread(self.stt.transcribe, audio)
            if self.muted:
                return None
            if not text.strip():
                raise NoSpeechDetected(
                    "No he entendido la petición. Acércate al micrófono y repite."
                )
            from heyraspi.voice.wake import command_after_wake

            wake_command = command_after_wake(text)
            if wake_command:
                text = wake_command
            self.change("THINKING")
            pending = self.confirmations.get(actor.person_id)
            answer = confirmation_answer(text) if pending else None
            if pending and answer is not None:
                result = await self.engine.confirm(actor, pending, answer, progress=self.progress)
                self.confirmations.pop(actor.person_id, None)
            else:
                result = await self.engine.handle(actor, text, progress=self.progress)
            result["transcript"] = text
            if result.get("state") == "AWAITING_CONFIRMATION":
                self.confirmations[actor.person_id] = result["cmd_id"]
            spoken = speech_text(result["text"])
            if spoken and not self.muted and spoken != self.last_spoken:
                self.change("SPEAKING")
                await asyncio.to_thread(self.tts.speak, spoken)
            self.engine.emit(actor.person_id, "voice.result", result)
            return result
        except Exception:
            self.change("ERROR")
            raise
        finally:
            self.change("MUTED" if self.muted else "IDLE")
