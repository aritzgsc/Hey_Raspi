import time

import pytest

from heyraspi.channels.telegram import TelegramChannel
from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store
from heyraspi.voice.pipeline import VoicePipeline


class STT:
    def transcribe(self, audio):
        return "enciende la luz del escritorio"


class TTS:
    def __init__(self):
        self.spoken = []

    def speak(self, text):
        self.spoken.append(text)


@pytest.mark.asyncio
async def test_voice_semi_duplex_mute_and_failure_recovery(tmp_path):
    s = Store(tmp_path / "s.sqlite")
    g = SimulatedGateway()
    g.add_node("desk", "Escritorio", "Estudio")
    tts = TTS()
    v = VoicePipeline(Engine(s, g), STT(), tts)
    assert v.state == "MUTED"
    assert await v.process(b"audio") is None
    v.set_muted(False)
    result = await v.process(b"audio")
    assert result["state"] == "APPLIED"
    assert tts.spoken and "encendida" in tts.spoken[0]
    assert v.state == "IDLE"
    v.state = "SPEAKING"
    assert await v.process(b"echo") is None


@pytest.mark.asyncio
async def test_timer_survives_restart_and_is_delivered_once(tmp_path):
    path = tmp_path / "s.sqlite"
    s = Store(path)
    g = SimulatedGateway()
    e = Engine(s, g)
    await e.handle(Identity("alice", "member", "web"), "pon un temporizador de 1 segundo")
    s.execute("UPDATE scheduled SET due_at_utc=?", (time.time() - 1,))
    s.close()
    s = Store(path)
    e = Engine(s, g)
    assert len(e.due_timers()) == 1
    assert e.due_timers() == []


@pytest.mark.asyncio
async def test_telegram_rejects_wrong_user_or_chat_without_leaking(tmp_path):
    s = Store(tmp_path / "s.sqlite")
    g = SimulatedGateway()
    g.add_node("desk", "Escritorio", "Estudio")
    channel = TelegramChannel(Engine(s, g), {123: ("alice", "member")}, {456})
    assert await channel.receive(999, 456, "/luz on") is None
    assert await channel.receive(123, 999, "/luz on") is None
    result = await channel.receive(123, 456, "/luz on")
    assert result["state"] == "APPLIED"


@pytest.mark.asyncio
async def test_group_cannot_read_personal_memory(tmp_path):
    s = Store(tmp_path / "s.sqlite")
    e = Engine(s, SimulatedGateway())
    channel = TelegramChannel(e, {123: ("alice", "member")}, {-456})
    result = await channel.receive(123, -456, "qué recuerdas", group=True)
    assert result["state"] == "DENIED"


@pytest.mark.asyncio
async def test_timer_limits_reject_abuse(tmp_path):
    e = Engine(Store(tmp_path / "s.sqlite"), SimulatedGateway())
    person = Identity("alice", "member", "web")
    for _ in range(8):
        assert (await e.handle(person, "temporizador de 1 hora"))["state"] == "APPLIED"
    assert (await e.handle(person, "temporizador de 1 hora"))["state"] == "FAILED"


@pytest.mark.asyncio
async def test_voice_notification_uses_configured_piper(tmp_path, monkeypatch):
    from heyraspi.voice import service

    tts = TTS()
    monkeypatch.setenv("HEYRASPI_PIPER_MODEL", "spanish.onnx")
    monkeypatch.setattr(service, "laptop_devices", lambda: (2, 3))

    def load_piper(model, output_device):
        assert model == "spanish.onnx"
        assert output_device == 3
        return tts

    monkeypatch.setattr(service, "PiperTTS", load_piper)
    monkeypatch.setattr(service, "EspeakTTS", lambda *_: TTS())
    voice = service.VoiceService(Engine(Store(tmp_path / "s.sqlite"), SimulatedGateway()))
    await voice.notify("Tu temporizador ha terminado.")
    assert tts.spoken == ["Tu temporizador ha terminado."]
    assert voice.state == "MUTED"


@pytest.mark.asyncio
async def test_voice_speaks_agent_progress_and_synthesized_result(tmp_path):
    import json

    import httpx

    class Input:
        def transcribe(self, audio):
            return "Busca la historia de esta persona"

    class Model:
        count = 0

        async def turn(self, messages, tools):
            self.count += 1
            if self.count == 1:
                return {
                    "content": json.dumps({"out": "**Voy a buscar su historia.**"}),
                    "tool_calls": [
                        {
                            "id": "search1",
                            "type": "function",
                            "function": {
                                "name": "web__search",
                                "arguments": '{"query":"historia de prueba"}',
                            },
                        }
                    ],
                }
            return {
                "content": json.dumps(
                    {"out": "* Esta persona nació en el pueblo mencionado por la **fuente**."}
                )
            }

    store = Store(tmp_path / "voice-agent.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        engine.model = Model()
        engine.internet.transport = httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                content=b"<rss><channel><item><title>Historia de prueba</title><description>Nacio en el pueblo.</description><link>https://example.org</link></item></channel></rss>",
            )
        )
        tts = TTS()
        voice = VoicePipeline(engine, Input(), tts)
        voice.set_muted(False)
        result = await voice.process(b"synthetic")
        assert "**fuente**" in result["text"]
        assert result["protocol"] == "raspi.agent.v1"
        assert tts.spoken == [
            "Voy a buscar su historia.",
            "Esta persona nació en el pueblo mencionado por la fuente.",
        ]
        assert voice.state == "IDLE"
    finally:
        store.close()
