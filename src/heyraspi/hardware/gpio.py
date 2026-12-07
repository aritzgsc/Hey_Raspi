"""Indicador GPIO opcional para la escucha real en Raspberry Pi."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

logger = logging.getLogger(__name__)


class RaspberryGPIO:
    """Pulsador de escucha y LED de actividad física de la Raspberry.

    Los pines son números BCM. El botón se cablea entre GPIO y GND usando
    la resistencia pull-up interna. El LED necesita su resistencia limitadora.
    """

    def __init__(
        self,
        voice: Any,
        button_pin: int,
        led_pin: int,
        *,
        led_active_high: bool = True,
    ) -> None:
        if not 2 <= button_pin <= 27 or not 2 <= led_pin <= 27:
            raise ValueError("Los pines GPIO deben ser números BCM entre 2 y 27.")
        if button_pin == led_pin:
            raise ValueError("El botón y el LED necesitan pines GPIO distintos.")

        from gpiozero import LED, Button

        self.voice = voice
        self.loop = asyncio.get_running_loop()
        self.closed = False
        self.mute_mode = getattr(voice, "privacy_enabled", False)
        self.toggle_task: asyncio.Task[None] | None = None
        initial = self._listening(voice.capture_active)
        self.led = LED(led_pin, active_high=led_active_high, initial_value=initial)
        try:
            # lgpio espera un nivel estable durante todo el antirrebote.
            self.button = Button(
                button_pin, pull_up=True, bounce_time=0.02 if self.mute_mode else 0.15
            )
        except Exception:
            self.led.close()
            raise

        voice.capture_observers.append(self._capture_changed)
        if self.mute_mode:
            voice.privacy_observers.append(self._privacy_changed)
        self.button.when_pressed = self._button_pressed

    def _listening(self, capture_active: bool) -> bool:
        if self.mute_mode:
            return not self.voice.privacy_muted and (
                self.voice.continuous or (capture_active and not self.voice.muted)
            )
        return capture_active

    def _capture_changed(self, active: bool) -> None:
        if self.closed:
            return
        if self._listening(active):
            self.led.on()
        else:
            self.led.off()

    def _privacy_changed(self, muted: bool) -> None:
        self._capture_changed(self.voice.capture_active and not muted)

    def _button_pressed(self) -> None:
        if self.closed:
            return
        with contextlib.suppress(RuntimeError):
            self.loop.call_soon_threadsafe(self._schedule_toggle)

    def _schedule_toggle(self) -> None:
        if self.closed:
            return
        if self.mute_mode:
            task = self.toggle_task
            starting = task is not None and not task.done()
            if starting or not self.voice.privacy_muted:
                if task is not None and starting:
                    task.cancel()
                self.voice.set_privacy_mute(True)
                return
            self.toggle_task = asyncio.create_task(self._toggle_listening())
        elif self.toggle_task is None or self.toggle_task.done():
            self.toggle_task = asyncio.create_task(self._toggle_listening())

    async def _toggle_listening(self) -> None:
        try:
            if self.mute_mode:
                await self.voice.enable_physical_listening()
            else:
                await self.voice.set_continuous(not self.voice.continuous)
        except Exception as exc:
            self.voice.last_error = str(exc)
            self.voice.change("ERROR")
            logger.warning("No se pudo cambiar el modo de escucha desde GPIO: %s", exc)

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        with contextlib.suppress(ValueError):
            self.voice.capture_observers.remove(self._capture_changed)
        if self.mute_mode:
            with contextlib.suppress(ValueError):
                self.voice.privacy_observers.remove(self._privacy_changed)
        self.button.when_pressed = None
        if self.toggle_task and not self.toggle_task.done():
            self.toggle_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.toggle_task
        self.led.off()
        self.button.close()
        self.led.close()
