import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from heyraspi.hardware.gpio import RaspberryGPIO
from heyraspi.voice.service import VoiceService


class FakeLED:
    instances = []

    def __init__(self, pin, *, active_high=True, initial_value=False):
        self.pin = pin
        self.active_high = active_high
        self.is_lit = initial_value
        self.closed = False
        self.instances.append(self)

    def on(self):
        self.is_lit = True

    def off(self):
        self.is_lit = False

    def close(self):
        self.closed = True


class FakeButton:
    instances = []

    def __init__(self, pin, *, pull_up=True, bounce_time=0.15):
        self.pin = pin
        self.pull_up = pull_up
        self.bounce_time = bounce_time
        self.when_pressed = None
        self.closed = False
        self.instances.append(self)

    def press(self):
        assert self.when_pressed is not None
        self.when_pressed()

    def tap(self):
        # lgpio solo notifica un nivel que ha durado al menos el tiempo de antirrebote.
        if self.bounce_time <= 0.06:
            self.press()

    def close(self):
        self.closed = True


class FakeVoice:
    def __init__(self):
        self.capture_active = False
        self.capture_observers = []
        self.continuous = False
        self.last_error = ""
        self.states = []

    def set_capture_active(self, active):
        if self.capture_active == active:
            return
        self.capture_active = active
        for observer in tuple(self.capture_observers):
            observer(active)

    async def set_continuous(self, enabled):
        self.continuous = enabled

    def change(self, state):
        self.states.append(state)


@pytest.fixture
def fake_gpiozero(monkeypatch):
    FakeLED.instances.clear()
    FakeButton.instances.clear()
    monkeypatch.setitem(
        sys.modules,
        "gpiozero",
        SimpleNamespace(Button=FakeButton, LED=FakeLED),
    )


async def test_gpio_button_toggles_wake_listening_and_led_tracks_capture(fake_gpiozero):
    voice = FakeVoice()
    hardware = RaspberryGPIO(voice, button_pin=17, led_pin=22)

    led = FakeLED.instances[-1]
    button = FakeButton.instances[-1]
    assert led.is_lit is False
    assert button.pull_up is True
    assert button.bounce_time == 0.15

    voice.set_capture_active(True)
    assert led.is_lit is True
    voice.set_capture_active(False)
    assert led.is_lit is False

    button.press()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert voice.continuous is True

    button.press()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert voice.continuous is False

    await hardware.close()
    assert led.is_lit is False
    assert led.closed is True
    assert button.closed is True
    assert hardware._capture_changed not in voice.capture_observers


async def test_gpio_led_starts_on_when_capture_is_already_active(fake_gpiozero):
    voice = FakeVoice()
    voice.capture_active = True

    hardware = RaspberryGPIO(voice, button_pin=17, led_pin=22)

    assert FakeLED.instances[-1].is_lit is True
    await hardware.close()


async def test_physical_button_toggles_on_short_tap_and_led_stays_steady(
    fake_gpiozero, monkeypatch
):
    monkeypatch.setenv("HEYRASPI_GPIO_MUTE", "1")
    events = []
    voice = VoiceService(
        SimpleNamespace(
            store=SimpleNamespace(execute=lambda *args: None),
            emit=lambda *args: events.append(args),
        )
    )

    old_is_file = Path.is_file
    monkeypatch.setattr(
        Path,
        "is_file",
        lambda path: path.as_posix().endswith("faster-whisper-base/model.bin") or old_is_file(path),
    )
    released = asyncio.Event()

    async def run_listener(_path):
        await released.wait()

    monkeypatch.setattr(voice, "_continuous", run_listener)
    hardware = RaspberryGPIO(voice, button_pin=27, led_pin=17)
    try:
        assert voice.privacy_muted and not hardware.led.is_lit
        assert (await voice.listen())["state"] == "MUTED"

        hardware.button.tap()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not voice.privacy_muted and voice.continuous
        assert hardware.led.is_lit
        for capturing in (True, False, True, False):
            voice.set_capture_active(capturing)
            assert hardware.led.is_lit

        hardware.button.tap()
        await asyncio.sleep(0)
        assert voice.privacy_muted and not voice.continuous and not hardware.led.is_lit
        assert events[-1][1] == "voice.privacy"
        assert events[-1][2]["muted"] is True
    finally:
        released.set()
        if voice.continuous_task:
            await voice.continuous_task
        await hardware.close()
    assert not voice.privacy_observers


def test_gpio_rejects_invalid_or_duplicate_pins():
    voice = FakeVoice()
    with pytest.raises(ValueError):
        RaspberryGPIO(voice, button_pin=1, led_pin=22)
    with pytest.raises(ValueError):
        RaspberryGPIO(voice, button_pin=17, led_pin=17)


def test_voice_capture_observers_receive_only_real_state_changes():
    voice = VoiceService(SimpleNamespace())
    observed = []
    voice.capture_observers.append(observed.append)

    voice.set_capture_active(True)
    voice.set_capture_active(True)
    voice.set_capture_active(False)
    voice.set_capture_active(False)

    assert observed == [True, False]
