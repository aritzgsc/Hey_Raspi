import pytest

from heyraspi.voice.wake import command_after_wake


@pytest.mark.parametrize(
    "heard,command",
    [
        ("Oye Raspi.", ""),
        ("¡Ey, Raspy!", ""),
        ("Hey Raspi, apaga la luz del escritorio.", "apaga la luz del escritorio."),
        ("Oye, tengo prisa.", None),
        ("Oye Raspberry Pi, apaga la luz.", None),
        ("Dijo oye Raspi en el vídeo.", None),
        ("No digas Oye Raspi.", None),
    ],
)
def test_wake_requires_the_name_at_the_start(heard, command):
    assert command_after_wake(heard) == command


async def test_continuous_capture_is_closed_before_the_answer(tmp_path, monkeypatch):
    from heyraspi.core.engine import Engine
    from heyraspi.gateway.simulated import SimulatedGateway
    from heyraspi.memory.store import Store
    from heyraspi.voice import service, wake
    from heyraspi.voice.pipeline import VoicePipeline

    store = Store(tmp_path / "wake.sqlite")
    gateway = SimulatedGateway()
    gateway.add_node("desk", "Escritorio", "Estudio")
    voice = service.VoiceService(Engine(store, gateway))
    active = False

    class Wake:
        def __init__(self, model):
            pass

        def detect(self, audio):
            return "enciende la luz del escritorio"

    class Speech:
        def transcribe(self, audio):
            assert not active
            return "Oye Raspi, enciende la luz del escritorio."

    class Speaker:
        def speak(self, text):
            assert not active
            assert "encendida" in text
            voice.continuous = False

    def capture(self, *args):
        nonlocal active
        active = True
        try:
            return bytes(32000)
        finally:
            active = False

    monkeypatch.setattr(wake, "LocalWake", Wake)
    monkeypatch.setattr(service.SileroEndpoint, "capture", capture)
    monkeypatch.setattr(service, "laptop_devices", lambda: (0, 1))
    voice.pipeline = VoicePipeline(voice.engine, Speech(), Speaker())
    voice.continuous = True
    try:
        await voice._continuous("unused")
        assert gateway.entities["light.desk"]["state"]["on"] is True
        assert voice.state == "MUTED"
    finally:
        store.close()
