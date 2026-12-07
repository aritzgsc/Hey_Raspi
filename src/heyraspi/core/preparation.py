"""Preparación silenciosa y sin efectos: solo instrucciones y catálogo autorizado."""

import asyncio
import os
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from heyraspi.core.models import Identity

if TYPE_CHECKING:
    from heyraspi.core.engine import Engine


class AssistantPreparation:
    def __init__(self, engine: "Engine"):
        self.engine = engine
        self.lock = asyncio.Lock()
        self.task: asyncio.Task | None = None
        self.state = "idle"
        self.label = "Preparación pendiente"
        self.elapsed = 0.0
        self.prepared_at: str | None = None

    def status(self) -> dict:
        return {
            "state": self.state,
            "label": self.label,
            "seconds": round(self.elapsed, 2),
            "prepared_at": self.prepared_at,
        }

    def start(self, identities: list[Identity]) -> None:
        if self.state == "ready" or self.task is not None and not self.task.done():
            return
        self.task = asyncio.create_task(self.prepare(identities))

    async def prepare(self, identities: list[Identity]) -> None:
        async with self.lock:
            if self.state == "ready":
                return
            model = self.engine.model
            if model is None or not hasattr(model, "prime"):
                self.state, self.label = "unavailable", "Sin modelo local para preparar"
                return
            started = time.perf_counter()
            self.state, self.label = "preparing", "Preparando la conversación"
            try:
                async with self.engine.inference_lock:
                    if self.engine.brain_mode in {"v2", "laya"}:
                        if (
                            self.engine.brain_mode == "v2"
                            and identities
                            and hasattr(model, "route_tools")
                            and os.getenv("HEYRASPI_MODEL_ROUTING") == "1"
                        ):
                            from heyraspi.brain.tool_routing import build_request

                            messages, _, _, _ = build_request(
                                self.engine, identities[0], "", {}, public=True
                            )
                        else:
                            from heyraspi.brain.conversation import PROMPT

                            messages = [
                                {"role": "system", "content": PROMPT},
                                {"role": "user", "content": "Hola"},
                            ]
                        async with asyncio.timeout(60):
                            await model.prime(messages, [])
                        identities = []
                    for index, identity in enumerate(identities):
                        self.label = (
                            "Preparando la conversación"
                            if index == 0
                            else "Preparando los canales de la casa"
                        )
                        session = self.engine.agent.new_session(
                            identity, "", "internal_preparation", with_history=False
                        )
                        async with asyncio.timeout(120):
                            await model.prime(session.messages, session.tools)
                from heyraspi.core.agent import RESEARCH_PROMPT

                helper = self.engine.research_model
                if helper is not None and hasattr(helper, "prime"):
                    self.label = "Preparando las consultas de fuentes"
                    async with self.engine.research_lock, asyncio.timeout(60):
                        await helper.prime(
                            [
                                {
                                    "role": "system",
                                    "content": RESEARCH_PROMPT,
                                },
                                {"role": "user", "content": '{"pregunta":"","fuentes":[]}'},
                            ],
                            [],
                        )
                self.state, self.label = "ready", "Conversación preparada"
                self.prepared_at = datetime.now(UTC).isoformat()
            except (OSError, ValueError, TimeoutError):
                self.state, self.label = "error", "No se pudo preparar; puedes reintentarlo"
            finally:
                self.elapsed = time.perf_counter() - started

    async def close(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
