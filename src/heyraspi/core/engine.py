import asyncio
import json
import re
import secrets
import time
from collections.abc import Callable
from typing import Any

from jsonschema import Draft202012Validator, ValidationError

from heyraspi.core.home_orders import (
    ORDER,
    clean,
    fixture_order,
    incomplete_device_phrase,
    light_order,
)
from heyraspi.core.models import Identity, PolicyError, Proposal
from heyraspi.core.policy import authorize
from heyraspi.core.read_intent import read_hint
from heyraspi.core.router import (
    action_text,
    information_intent,
    light_inference_candidate,
    light_intent,
    matching_entities,
    mixed_lights,
    route,
    source_shortcut,
    timer_intent,
)
from heyraspi.core.tools import TOOLS
from heyraspi.gateway import plan_simulation
from heyraspi.memory.store import Store, canonical, now
from heyraspi.plugins.host import PluginHost
from heyraspi.plugins.registry import TimerRegistry

DIRECT_QUERIES = frozenset(
    {
        "device.read",
        "sensor.read",
        "weather.current",
        "news.headlines",
        "stocks.quote",
        "calendar.agenda",
        "knowledge.search",
        "web.search",
        "web.read",
        "memory.list",
        "shopping.list",
        "timer.list",
        "math.calculate",
    }
)


class Engine:
    def __init__(
        self, store: Store, gateway: Any, timeout: float = 3, *, decision_routing: bool = True
    ):
        self.store, self.gateway, self.timeout = store, gateway, timeout
        import os

        self.brain_mode = os.getenv("HEYRASPI_BRAIN", "legacy") if decision_routing else "legacy"
        if self.brain_mode not in {"legacy", "shadow", "v2", "laya"}:
            raise ValueError("HEYRASPI_BRAIN debe ser legacy, shadow, v2 o laya")
        self.decision_routing = decision_routing
        self.model: Any = None
        self.laya: Any = None
        self.research_model: Any = None
        self.research_lock = asyncio.Lock()
        from heyraspi.core.agent import Agent

        self.agent = Agent(self)
        if self.brain_mode == "laya":
            if os.getenv("HEYRASPI_LAYA_PROTOCOL") == "pilot1" or os.getenv("HEYRASPI_DECISION_MODEL") == "p3":
                from heyraspi.brain.laya_pilot import PilotLayaBrain

                self.brain = PilotLayaBrain(self)
            else:
                from heyraspi.brain.laya_brain import LayaBrain

                self.brain = LayaBrain(self)
        else:
            from heyraspi.brain.router import Brain

            self.brain = Brain(self)
        from heyraspi.integrations.internet import InternetTools

        self.internet = InternetTools(store)
        from heyraspi.media import MusicPlayer

        self.media = MusicPlayer(store.path.parent)
        self.conversations: dict[tuple[str, str], list[dict[str, str]]] = {}
        self.last_lights: dict[tuple[str, str], tuple[tuple[str, ...], float]] = {}
        self.voice_targets: dict[Identity, tuple[str, float]] = {}
        self.timer_plugin = TimerRegistry(store.path.parent)
        if not store.rows("SELECT value FROM setting WHERE key='plugin.temporizador.initialized'"):
            self.timer_plugin.install()
            store.execute(
                "INSERT OR IGNORE INTO setting VALUES(?,?)",
                ("plugin.temporizador.initialized", "true"),
            )
        self.listeners: set[asyncio.Queue[dict[str, Any]]] = set()
        self.observers: list[Callable[[str, str, dict[str, Any]], None]] = []
        self.busy = 0
        self.inference_lock = asyncio.Lock()
        from heyraspi.core.preparation import AssistantPreparation

        self.preparation = AssistantPreparation(self)
        self.store.index_tools(
            {
                "device.set_state": "enciende encender apaga apagar luz brillo ajusta sube baja",
                "lights.set": "luces luz enciende encender enciendas enciendela apaga apagar apagala ilumina iluminar oscuras oscuridad brillo lampara",
                "media.play": "musica cancion canciones reproduce escuchar piano clasica bach jazz rock instrumental tema",
                "media.stop": "musica cancion canciones para detén deten quita silencio calla callar",
                "stocks.quote": "bolsa cotizacion acciones stocks bursatil",
                "sensor.read": "sensor temperatura humedad grados lectura",
                "timer.set": "temporizador cuenta atras minutos segundos horas",
                "web.search": "internet busca buscar investiga actualidad ultima actual web fuentes consulta quien",
                "weather.current": "tiempo llover lluvia pronostico meteorologico",
                "news.headlines": "noticias titulares informativo actualidad resumen dia",
                "calendar.agenda": "agenda calendario citas reuniones",
            }
        )
        self.store.execute(
            "UPDATE command SET state='UNKNOWN' WHERE state IN ('DISPATCHED','ACCEPTED','VALIDATED')"
        )

    def emit(self, owner: str, event: str, data: dict[str, Any]) -> None:
        for observer in tuple(self.observers):
            observer(owner, event, data)
        item = {"owner": owner, "type": event, "data": data}
        for queue in tuple(self.listeners):
            if not queue.full():
                queue.put_nowait(item)

    def transition(self, cmd_id: str, identity: Identity, state: str) -> None:
        self.store.execute(
            "UPDATE command SET state=?,updated_at=? WHERE cmd_id=?", (state, now(), cmd_id)
        )
        self.store.audit(
            identity.person_id,
            identity.channel,
            "command.state",
            {"cmd_id": cmd_id, "state": state},
        )
        self.emit(identity.person_id, "command.state", {"cmd_id": cmd_id, "state": state})

    def install_timer(self, identity: Identity, installed: bool) -> dict[str, bool]:
        if identity.role != "admin":
            raise PolicyError("Esta operación necesita un administrador")
        try:
            changed = self.timer_plugin.install() if installed else self.timer_plugin.remove()
        except OSError as exc:
            raise PolicyError("No se pudo cambiar la instalación del plugin") from exc
        self.store.audit(
            identity.person_id,
            identity.channel,
            "plugin.installation",
            {
                "plugin": "temporizador",
                "installed": self.timer_plugin.installed,
                "changed": changed,
            },
        )
        return {"installed": self.timer_plugin.installed}

    def decision_status(self) -> str:
        if self.brain_mode == "laya":
            return (
                "Laya · Qwen de apoyo"
                if self.laya and self.laya.installed
                else "Laya no disponible"
            )
        if self.brain_mode == "v2":
            if self.laya and self.laya.installed:
                return "Laya · Qwen de apoyo"
            if self.laya is not None:
                return "Laya no disponible · modelo local"
            return "Plan local v2"
        if self.laya and self.laya.failed:
            return "Laya no disponible · selector doméstico activo"
        if self.laya and self.laya.installed:
            return "Laya en memoria" if self.laya.session is not None else "Laya instalado"
        return "Selector doméstico"

    def model_status(self) -> str:
        if self.model is None:
            return "disabled"
        if getattr(self.model, "error", ""):
            return "unavailable"
        if hasattr(self.model, "ready"):
            if self.model.ready:
                return "ready"
            task = getattr(self.model, "task", None)
            if task is None:
                return "configured"
            return "unavailable" if task.done() else "warming"
        return "configured"

    def model_tools(self, identity: Identity, text: str) -> dict[str, str | None]:
        t = action_text(text)
        selected: dict[str, str | None] = {}
        for name in self.store.find_tools(t):
            if name in {
                "web.search",
                "weather.current",
                "news.headlines",
                "calendar.agenda",
                "stocks.quote",
            }:
                if name != "calendar.agenda" or (
                    identity.role != "guest" and identity.channel != "telegram_group"
                ):
                    selected[name] = None
                if len(selected) >= 3:
                    break
                continue
            if name != "sensor.read":
                continue
            items = matching_entities(t, self.gateway.entities, "sensor")
            if len(items) != 1:
                continue
            risk = max(int(TOOLS[name]["risk"]), int(items[0].get("risk", 0)))
            entity_id = items[0]["entity_id"]
            if authorize(identity, risk) in {"allow", "confirm"}:
                selected[name] = entity_id
            if len(selected) >= 3:
                break
        if not selected:
            selected["web.search"] = None
        return selected

    async def interpret_light(self, identity: Identity, text: str) -> dict[str, Any] | None:
        clarification = {
            "state": "NEEDS_INPUT",
            "text": "¿Qué luz quieres controlar? Dime su nombre o la habitación.",
        }
        if light_intent(text) is not None:
            if len(matching_entities(text, self.gateway.entities, "light")) != 1:
                return clarification
            return {
                "state": "NEEDS_INPUT",
                "text": "¿Quieres encenderla, apagarla o ponerla a un porcentaje concreto?",
            }
        if not light_inference_candidate(text):
            return None
        targets = matching_entities(text, self.gateway.entities, "light", require_mention=True)
        if len(targets) != 1:
            return clarification
        target = targets[0]
        classifier = getattr(self.model, "classify_light", None)
        action = None
        if classifier is not None:
            try:
                async with self.inference_lock:
                    action = await asyncio.wait_for(classifier(text), 8)
            except (TimeoutError, ValueError, OSError):
                pass
        name = target["name"].lower()
        if action not in ("on", "off"):
            return {
                "state": "NEEDS_INPUT",
                "text": f"¿Quieres encender o apagar {name}?",
            }
        proposal = Proposal(
            "device.set_state", {"entity_id": target["entity_id"], "action": action}
        )
        result = await self.execute(identity, proposal, risk=2)
        if result["state"] == "AWAITING_CONFIRMATION":
            verb = "encender" if action == "on" else "apagar"
            result["text"] = f"Entendí que quieres {verb} {name}. ¿Lo confirmas?"
        return result

    async def reset_conversation(self, identity: Identity) -> dict[str, Any]:
        """Clear transient conversation context, not persistent personal data."""
        key = (identity.person_id, identity.channel)
        lock = self.agent.locks.get(key)
        if self.busy or (lock is not None and lock.locked()):
            return {
                "reset": False,
                "detail": "Hay una petición en curso.",
            }
        pending = self.store.rows(
            "SELECT cmd_id FROM command WHERE owner=? AND channel=? "
            "AND state='AWAITING_CONFIRMATION' AND deadline>? LIMIT 1",
            (identity.person_id, identity.channel, time.time()),
        )
        if pending or any(
            s.identity.person_id == identity.person_id and s.identity.channel == identity.channel
            for s in self.agent.pending.values()
        ):
            return {
                "reset": False,
                "detail": "Resuelve la confirmación pendiente antes de iniciar otro chat.",
            }
        self.brain.reset(identity)
        self.conversations.pop(key, None)
        self.agent.history.pop(key, None)
        self.agent.lookup_clarifications.pop(key, None)
        self.last_lights.pop(key, None)
        for cache in (self.agent.last_reads, self.voice_targets):
            for actor in tuple(cache):
                if (actor.person_id, actor.channel) == key:
                    cache.pop(actor, None)
        return {"reset": True}

    def remember_lights(self, identity: Identity, ids: list[str]) -> None:
        key = (identity.person_id, identity.channel)
        if key not in self.last_lights and len(self.last_lights) >= 128:
            self.last_lights.pop(next(iter(self.last_lights)))
        self.last_lights[key] = (tuple(ids), time.monotonic())

    def memory_context(self, identity: Identity, question: str) -> list[dict]:
        if (
            not question
            or identity.role not in {"admin", "member"}
            or identity.channel == "telegram_group"
        ):
            return []
        return self.store.relevant_memories(identity.person_id, question)

    def assistant_context(self, identity: Identity, question: str = "") -> dict[str, Any]:
        from heyraspi.preferences import preferences

        prefs = preferences(self.store)
        connected = self.internet.status()
        return {
            "identity": "Raspi, asistente de voz local de " + prefs.home_name,
            "date": now()[:10],
            "language": prefs.language,
            "abilities": [
                {"name": name}
                for name, spec in TOOLS.items()
                if name
                in {
                    "device.set_state",
                    "lights.set",
                    "sensor.read",
                    "math.calculate",
                    "knowledge.search",
                    "timer.set",
                    "timer.list",
                    "timer.cancel",
                    "shopping.list",
                    "shopping.add",
                    "shopping.check",
                    "memory.remember",
                    "memory.list",
                    "memory.forget",
                    "web.search",
                    "web.read",
                    "news.headlines",
                    "weather.current",
                    "calendar.agenda",
                    "stocks.quote",
                    "media.play",
                    "media.stop",
                }
                and authorize(identity, spec["risk"]) != "deny"
                and (not name.startswith("timer.") or self.timer_plugin.installed)
            ],
            "devices": [
                {
                    "id": item["entity_id"],
                    "name": item["name"],
                    "room": item["area"],
                    "availability": item["availability"],
                    "state": {key: item.get("state", {}).get(key) for key in ("on", "temperature")},
                }
                for item in list(self.gateway.entities.values())[:8]
            ],
            "internet": connected,
            "recuerdos_personales": self.memory_context(identity, question),
            "previous_turns": [
                {**turn, "content": turn["content"][:100]}
                for turn in self.conversations.get((identity.person_id, identity.channel), [])[-2:]
            ],
        }

    def _direct_candidate(self, text):
        from heyraspi.core.decision import direct_candidate, implicit_calendar, reading_options

        return (
            direct_candidate(text, self.gateway.entities)
            or implicit_calendar(text)
            or reading_options(text)
        )

    async def handle(
        self,
        identity: Identity,
        text: str,
        progress=None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        from heyraspi.integrations.internet import direct_question, short_organization
        from heyraspi.integrations.public_sources import portfolio

        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 4000:
            raise PolicyError("Petición vacía o demasiado larga")
        if self.brain_mode == "laya":
            return await self.agent.run(identity, text, progress, request_id)
        clarification = None
        if identity.channel == "voice":
            pending_target = self.voice_targets.pop(identity, None)
            if pending_target and time.monotonic() - pending_target[1] < 90:
                reply = re.fullmatch(
                    r"(enciende|encender|apaga|apagar|sube|baja|cierra|abre|pon|ajusta|pausa|reproduce)(?:l[ao]s?)?",
                    clean(text),
                )
                if reply:
                    text = reply[1] + " " + pending_target[0]
                elif len(clean(text).split()) == 1 and clean(text) not in {
                    "hola",
                    "agenda",
                    "tiempo",
                    "noticias",
                    "memoria",
                }:
                    clarification = Proposal(
                        "assistant.clarify",
                        {
                            "text": "No he cambiado el equipo. Dime la orden completa con el nombre y la acción."
                        },
                    )
        if self.brain_mode == "v2":
            fragment = (
                incomplete_device_phrase(clean(text)) if identity.channel == "voice" else None
            )
            if fragment:
                clarification = Proposal(
                    "assistant.clarify",
                    {"text": f"He oído «{fragment}». ¿Qué acción quieres hacer?"},
                )
            result = await self.agent.run(
                identity, text, progress, request_id, source=clarification
            )
            if fragment and result["state"] == "NEEDS_INPUT":
                if len(self.voice_targets) >= 128:
                    self.voice_targets.pop(next(iter(self.voice_targets)))
                self.voice_targets[identity] = (fragment, time.monotonic())
            return result
        quick_lookup = bool(
            portfolio(text) or short_organization(text) or self.agent.followup_query(identity, text)
        ) or (
            (
                self.research_model is not None
                or self.decision_routing
                or (self.laya and self.laya.installed)
            )
            and direct_question(text)
        )
        from heyraspi.core.ambience import scene_order
        from heyraspi.core.calculator import parse_math_request
        from heyraspi.core.catalog import sync_rooms
        from heyraspi.core.shopping import shopping_order

        expression = parse_math_request(text) if self.decision_routing else None
        math_source = Proposal("math.calculate", {"expression": expression}) if expression else None
        source = (
            clarification or math_source or shopping_order(text) or scene_order(self.store, text)
        )
        bound = None
        phrase = clean(text)
        fragment = None
        if (
            not source
            and identity.channel == "voice"
            and (fragment := incomplete_device_phrase(phrase))
        ):
            source = Proposal(
                "assistant.clarify",
                {"text": f"He oído «{fragment}». ¿Qué acción quieres hacer?"},
            )
        pronoun = re.fullmatch(r"(?:(?:y )?(?:ahora )?)?(apagala|enciendela)(s?)", phrase)
        if source is None and (pronoun or (self.decision_routing and ORDER.fullmatch(phrase))):
            sync_rooms(self)
            if pronoun:
                previous = self.last_lights.get((identity.person_id, identity.channel))
                if (
                    previous
                    and time.monotonic() - previous[1] < 120
                    and previous[0]
                    and (bool(pronoun[2]) or len(previous[0]) == 1)
                    and all(k in self.gateway.entities for k in previous[0])
                ):
                    bound = Proposal(
                        "lights.set",
                        {
                            "entity_ids": list(previous[0]),
                            "except_ids": [],
                            "action": "off" if pronoun[1] == "apagala" else "on",
                        },
                    )
                else:
                    bound = Proposal(
                        "assistant.clarify", {"text": "¿Qué luz o luces quieres controlar?"}
                    )
            else:
                bound = fixture_order(text, self.store) or light_order(
                    text, self.gateway.entities, spoken=identity.channel == "voice"
                )
            if bound:
                ids = bound.args.get("entity_ids", [])
                if (
                    bound.tool == "lights.set"
                    and len(ids) == 1
                    and not bound.args["except_ids"]
                    and self.model is None
                    and not self.laya
                ):
                    # El ejecutor sencillo conserva el resultado de un dispositivo y sus anáforas.
                    bound = Proposal(
                        "device.set_state",
                        {
                            "entity_id": ids[0],
                            **{k: v for k, v in bound.args.items() if k in {"action", "value"}},
                        },
                    )
                else:
                    source = bound
        if source is None and bound is None and re.search(r"\by\b|,", text, re.I):
            sync_rooms(self)
            source = mixed_lights(text, self.gateway.entities)
        if source is None and self.decision_routing:
            source = source_shortcut(text)
        if (
            source
            and source.tool == "weather.current"
            and source.args.get("period") == "now"
            and ("temperatura" in action_text(text) or "grados" in action_text(text))
        ):
            sync_rooms(self)
            location = source.args.get("location")
            sensors = matching_entities(
                location or text, self.gateway.entities, "sensor", require_mention=bool(location)
            )
            if len(sensors) == 1:
                source = Proposal("sensor.read", {"entity_id": sensors[0]["entity_id"]})
        if (
            quick_lookup
            or (
                self.decision_routing
                and (
                    self.agent.continued_read(identity, text)
                    or (read_hint(text) and not self._direct_candidate(text))
                )
            )
            or source
            or (self.model is not None and hasattr(self.model, "turn"))
            or (
                self.decision_routing
                and self.laya
                and self.laya.installed
                and (self._direct_candidate(text) or text.rstrip().endswith("?"))
            )
        ):
            result = await self.agent.run(
                identity, text, progress, request_id, quick_lookup=quick_lookup, source=source
            )
            if fragment and result["state"] == "NEEDS_INPUT":
                if len(self.voice_targets) >= 128:
                    self.voice_targets.pop(next(iter(self.voice_targets)))
                self.voice_targets[identity] = (fragment, time.monotonic())
            if self.brain_mode == "shadow":
                self.brain.shadow(identity, text, result)
            return result
        key = (identity.person_id, identity.channel)
        self.agent.last_reads.pop(identity, None)
        result = await self._handle(identity, text, bound)
        if result.get("state") == "APPLIED" and result.get("cmd_id"):
            rows = self.store.rows(
                "SELECT entity_id,action FROM command WHERE cmd_id=?", (result["cmd_id"],)
            )
            if rows and rows[0]["action"] == "device.set_state":
                self.remember_lights(identity, [rows[0]["entity_id"]])
        key = (identity.person_id, identity.channel)
        if key not in self.conversations and len(self.conversations) >= 128:
            self.conversations.pop(next(iter(self.conversations)))
        history = self.conversations.setdefault(key, [])
        history.extend(
            [
                {"role": "user", "content": text[:600]},
                {"role": "assistant", "content": result["text"][:600]},
            ]
        )
        self.conversations[key] = history[-4:]
        if self.brain_mode == "shadow":
            self.brain.shadow(identity, text, result)
        return result

    async def _handle(
        self, identity: Identity, text: str, bound: Proposal | None = None
    ) -> dict[str, Any]:
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 4000:
            raise PolicyError("Petición vacía o demasiado larga")
        if self.busy >= 4:
            return {"state": "BUSY", "text": "Estoy ocupado. Vuelve a intentarlo en un momento."}
        self.busy += 1
        try:
            from heyraspi.core.catalog import sync_rooms

            sync_rooms(self)
            proposal = bound or route(text, self.gateway.entities) or information_intent(text)
            if (
                proposal
                and proposal.tool in {"system.greeting", "system.capabilities"}
                and self.model is not None
            ):
                proposal = None
            if proposal is None:
                inferred = await self.interpret_light(identity, text)
                if inferred is not None:
                    return inferred
                if timer_intent(text):
                    return {
                        "state": "NEEDS_INPUT",
                        "text": "¿Cuánto tiempo quieres que dure el temporizador?",
                    }
            if proposal is None and self.model is not None:
                allowed = self.model_tools(identity, text)
                try:
                    async with self.inference_lock:
                        proposal = await asyncio.wait_for(
                            self.model.respond(
                                text, list(allowed), self.assistant_context(identity, text)
                            )
                            if hasattr(self.model, "respond")
                            else self.model.propose(text, list(allowed)),
                            15,
                        )
                except (TimeoutError, ValueError, OSError):
                    return {
                        "state": "UNAVAILABLE",
                        "text": "El modelo local no ha respondido correctamente. Puedes usar una orden sencilla o volver a intentarlo.",
                    }
                if isinstance(proposal, str):
                    return {"state": "REPLY", "text": proposal}
                if proposal is not None:
                    if not isinstance(proposal, Proposal) or proposal.tool not in allowed:
                        raise PolicyError("El modelo no puede usar esa herramienta en este turno")
                    target = allowed[proposal.tool]
                    if target is not None and (
                        not isinstance(proposal.args, dict)
                        or proposal.args.get("entity_id") != target
                    ):
                        raise PolicyError("La entidad no está autorizada en este turno")
            if proposal is None:
                return {
                    "state": "NEEDS_INPUT",
                    "text": "Puedo consultar el sensor, encender la luz, guardar una preferencia o poner un temporizador. Si hay varias luces, indica su nombre.",
                }
            return await self.execute(identity, proposal)
        finally:
            self.busy -= 1

    async def dispatch_light(
        self, identity: Identity, args: dict[str, Any], cmd_id: str
    ) -> dict[str, Any]:
        for attempt in range(2):
            try:
                return await asyncio.wait_for(
                    plan_simulation.command(
                        self, args["entity_id"], args["action"], args.get("value"), cmd_id
                    ),
                    self.timeout,
                )
            except TimeoutError:
                if attempt:
                    raise
                self.store.audit(
                    identity.person_id,
                    identity.channel,
                    "command.retry",
                    {"cmd_id": cmd_id, "attempt": 2},
                )
        raise AssertionError("El envío debe terminar en resultado o timeout")

    async def read_after_timeout(self, entity_id: str) -> dict[str, Any] | None:
        read_id = secrets.token_hex(16)
        try:
            result = await asyncio.wait_for(
                plan_simulation.command(self, entity_id, "get", None, read_id), self.timeout
            )
        except (TimeoutError, ConnectionError, ValueError):
            return None
        state = result.get("state")
        if (
            result.get("cmd_id") == read_id
            and result.get("result") == "ok"
            and isinstance(state, dict)
        ):
            return state
        return None

    def validate_call(self, identity: Identity, proposal: Proposal, risk: int | None = None):
        """Misma política al preparar un plan y justo antes de enviar cada orden."""
        if proposal.tool in {"lights.set", "sensor.read", "device.read", "device.set_state"}:
            plan_simulation.refresh(self)
        if proposal.tool not in TOOLS:
            raise PolicyError("Herramienta no disponible")
        spec = TOOLS[proposal.tool]
        try:
            Draft202012Validator(spec["schema"]).validate(proposal.args)
        except ValidationError as exc:
            raise PolicyError("Los argumentos no cumplen el contrato") from exc
        actual_risk = max(int(spec["risk"]), risk or 0)
        args = dict(proposal.args)
        if proposal.tool in {"lights.set", "device.set_state"} and args.get("action") in {
            "on",
            "off",
        }:
            # El brillo solo participa en set_brightness; no se envían valores de relleno del modelo.
            args.pop("value", None)
        if proposal.tool == "lights.set":
            from heyraspi.core.lights import freeze

            args, batch_risk = freeze(self, identity, args)
            actual_risk = max(actual_risk, batch_risk)
        entity = None
        if "entity_id" in args:
            entity = self.gateway.entities.get(args["entity_id"])
            if entity is None:
                raise PolicyError("La entidad no existe")
            if proposal.tool in {"device.read", "device.set_state"} and entity["class_"] != "light":
                raise PolicyError("La entidad no permite controlar una luz")
            if (
                proposal.tool == "device.set_state"
                and args.get("action") == "set_brightness"
                and "brightness" not in entity["capabilities"]
            ):
                raise PolicyError("Esta luz solo admite encendido y apagado")
            if proposal.tool == "sensor.read" and entity["class_"] != "sensor":
                raise PolicyError("La entidad no es un sensor")
            if proposal.tool != "device.read":
                actual_risk = max(actual_risk, int(entity.get("risk", 0)))
        if proposal.tool.startswith("shopping.") and (
            identity.role == "guest" or identity.channel == "telegram_group"
        ):
            raise PolicyError(
                "La lista de la compra se comparte dentro de casa y en chats privados vinculados."
            )
        if proposal.tool.startswith(("memory.", "timer.")) and (
            identity.role in {"guest", "voice_local"} or identity.channel == "telegram_group"
        ):
            if not (proposal.tool.startswith("timer.") and identity.channel == "voice"):
                raise PolicyError("Esta herramienta necesita una cuenta y un canal personal")
        if proposal.tool == "calendar.agenda" and (
            identity.role == "guest" or identity.channel == "telegram_group"
        ):
            raise PolicyError("El calendario requiere un canal personal")
        decision = authorize(identity, actual_risk)
        if decision == "deny" or decision == "reinforced":
            raise PolicyError(
                "Acción no autorizada en este canal; las acciones sensibles requieren controles adicionales"
            )
        if decision == "confirm":
            # El riesgo explícito del enrutador puede indicar un destino inferido o
            # datos externos. Conserva esa confirmación antes de cualquier escritura.
            switch_actions = {"on", "off"}
            direct_light_switch = risk is None and (
                (
                    proposal.tool in {"device.set_state", "lights.set"}
                    and args.get("action") in switch_actions
                )
                or (
                    proposal.tool == "lights.set"
                    and "changes" in args
                    and all(change["action"] in switch_actions for change in args["changes"])
                )
            )
            if proposal.tool in DIRECT_QUERIES or direct_light_switch:
                decision = "allow"
        return spec, args, entity, actual_risk, decision

    async def execute(
        self,
        identity: Identity,
        proposal: Proposal,
        risk: int | None = None,
        *,
        approved: bool = False,
        cmd_id: str | None = None,
    ) -> dict[str, Any]:
        spec, args, entity, actual_risk, decision = self.validate_call(identity, proposal, risk)
        if proposal.tool == "lights.set" and args.get("entity_ids") == []:
            self.store.audit(
                identity.person_id,
                identity.channel,
                "tool.noop",
                {
                    "tool": proposal.tool,
                    "excluded_ids": args.get("except_ids", []),
                },
            )
            return {
                "state": "APPLIED",
                "no_effect": True,
                "changed_ids": [],
                "excluded_ids": args.get("except_ids", []),
                "text": "No he cambiado ninguna luz; las seleccionadas están excluidas.",
            }
        command_id = cmd_id or secrets.token_hex(16)
        if cmd_id is None:
            self.store.execute(
                "INSERT INTO command(cmd_id,request_id,entity_id,action,state,created_at,updated_at,owner,channel,payload,deadline,risk) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    command_id,
                    secrets.token_hex(12),
                    args.get("entity_id"),
                    proposal.tool,
                    "CREATED",
                    now(),
                    now(),
                    identity.person_id,
                    identity.channel,
                    canonical(args)
                    if proposal.tool
                    not in {
                        "memory.remember",
                        "memory.list",
                        "knowledge.search",
                        "shopping.add",
                        "shopping.check",
                        "weather.current",
                        "web.search",
                        "web.read",
                        "news.headlines",
                        "calendar.agenda",
                    }
                    else "{}",
                    time.time() + 60,
                    actual_risk,
                ),
            )
            self.transition(command_id, identity, "VALIDATED")
        if decision == "confirm" and not approved:
            self.transition(command_id, identity, "AWAITING_CONFIRMATION")
            text = "Esta acción necesita tu confirmación. ¿La confirmas?"
            if proposal.tool == "lights.set" and "changes" in args:
                verbs = {"on": "encender", "off": "apagar", "set_brightness": "ajustar"}
                labels = [
                    f"{verbs[c['action']]} {self.gateway.entities[c['entity_id']]['name']}"
                    + (f" al {c['value']}%" if "value" in c else "")
                    for c in args["changes"]
                ]
                text = "¿Confirmas " + ", ".join(labels) + "?"
            elif proposal.tool == "lights.set":
                action = {
                    "on": "encender",
                    "off": "apagar",
                    "set_brightness": "ajustar el brillo de",
                }[args["action"]]
                names = ", ".join(
                    self.gateway.entities[key].get("plan_name")
                    or self.gateway.entities[key]["name"]
                    for key in args["entity_ids"]
                )
                exceptions = ", ".join(
                    self.gateway.entities[key]["name"] for key in args.get("except_ids", [])
                )
                text = f"¿Confirmas {action} {names}?"
                if exceptions:
                    text += " Se conserva sin modificar: " + exceptions + "."
            return {
                "cmd_id": command_id,
                "state": "AWAITING_CONFIRMATION",
                "text": text,
                "pending_action": {"name": proposal.tool, "arguments": args, "risk": actual_risk},
            }
        try:
            if proposal.tool.startswith("timer.") and (
                not self.timer_plugin.installed
                or self.store.rows(
                    "SELECT 1 FROM setting WHERE key='plugin.temporizador.enabled' AND value='false'"
                )
            ):
                raise PolicyError("El temporizador está desactivado o no está instalado.")
            if proposal.tool == "timer.set":
                try:
                    checked = await PluginHost(self.timer_plugin.active).translate(args)
                except (OSError, ValueError, TimeoutError) as exc:
                    raise PolicyError("No se pudo iniciar el temporizador local") from exc
                if checked != proposal:
                    raise PolicyError("El plugin no respetó el contrato")
            if (
                entity is not None
                and proposal.tool == "device.set_state"
                and entity["availability"] != "online"
            ):
                self.transition(command_id, identity, "FAILED")
                return {
                    "cmd_id": command_id,
                    "state": "FAILED",
                    "error": "OFFLINE",
                    "text": "No se ha enviado la orden: el módulo está desconectado.",
                }
            self.transition(command_id, identity, "DISPATCHED")
            if proposal.tool == "lights.set":
                from heyraspi.core.lights import apply

                result = await apply(self, identity, args, approved)
                self.transition(command_id, identity, result["state"])
                return {"cmd_id": command_id, **result}
            elif proposal.tool in {"media.play", "media.stop"}:
                from heyraspi.preferences import preferences

                async with self.media.lock:
                    if proposal.tool == "media.stop":
                        await asyncio.to_thread(self.media.stop)
                        result = {"text": "Música detenida."}
                    else:
                        track = self.media.select(args.get("query", ""), args.get("style", ""))
                        if track is None:
                            self.transition(command_id, identity, "FAILED")
                            return {
                                "state": "NEEDS_INPUT",
                                "text": (
                                    "No hay una pista con ese nombre o estilo. "
                                    "Prueba otro o añade pistas y etiquetas en Música."
                                ),
                                "cmd_id": command_id,
                            }
                        pref = preferences(self.store)
                        await asyncio.to_thread(
                            self.media.play, track["id"], pref.volume, pref.output_device
                        )
                        result = {"text": "Reproduciendo " + track["name"] + ".", "track": track}
                self.emit(identity.person_id, "media.state", {"playing": self.media.playing})
            elif proposal.tool in {
                "web.search",
                "web.read",
                "news.headlines",
                "weather.current",
                "stocks.quote",
                "calendar.agenda",
            }:
                result = await self.internet.call(proposal.tool, args, identity)
                if result.get("state") not in {"APPLIED", "PARTIAL"}:
                    self.transition(command_id, identity, "FAILED")
                    return {"cmd_id": command_id, **result}
            elif proposal.tool == "simulation.set":
                states = plan_simulation.change_many(
                    self.store,
                    args["fixtures"],
                    args["action"],
                    args.get("value"),
                    expected_kind=args["kind"],
                )
                for key, state in states.items():
                    self.emit(
                        identity.person_id, "entity.state", {"entity_id": key, "state": state}
                    )
                label = {
                    "on": "encendido",
                    "off": "apagado",
                    "play": "en reproducción",
                    "pause": "en pausa",
                    "position": f"apertura al {args.get('value')} %",
                    "volume": f"volumen al {args.get('value')} %",
                }[args["action"]]
                result = {
                    "states": states,
                    "simulated": True,
                    "text": f"Simulación: {label} en {len(states)} {'equipo' if len(states) == 1 else 'equipos'}.",
                }
            elif proposal.tool == "device.set_state":
                assert entity is not None
                if args["action"] == "set_brightness" and "value" not in args:
                    raise PolicyError("Falta el brillo")
                result = await self.dispatch_light(identity, args, command_id)
                if result.get("cmd_id") != command_id or result.get("result") != "ok":
                    raise ValueError("El módulo no reconoció esta orden")
                self.transition(command_id, identity, "ACCEPTED")
                state = result.get("state")
                if not isinstance(state, dict):
                    raise ValueError("El estado devuelto no es válido")
                if args["action"] in {"on", "off"}:
                    correct = state.get("on") is (args["action"] == "on")
                else:
                    correct = (
                        type(state.get("brightness")) is int
                        and state["brightness"] == args["value"]
                    )
                if not correct:
                    raise ValueError("El estado devuelto no confirma la orden")
                name = entity.get("plan_name") or entity["name"]
                if args["action"] == "set_brightness":
                    text = f"{name} al {state['brightness']} por ciento."
                else:
                    text = name + (" encendida." if state.get("on") else " apagada.")
                result = {
                    "text": text,
                    "device_state": state,
                    "simulated": bool(result.get("simulated")),
                }
                self.emit(
                    identity.person_id,
                    "entity.state",
                    {"entity_id": args["entity_id"], "state": state},
                )
            elif callable(spec.get("handler")):
                result = await spec["handler"](identity, args)
            else:
                result = self.local_tool(identity, proposal)
            if not isinstance(result, dict):
                raise ValueError("La herramienta no devolvió un objeto JSON")
            state = result.get("state", "APPLIED")
            if state not in {
                "APPLIED",
                "PARTIAL",
                "UNKNOWN",
                "FAILED",
                "NEEDS_INPUT",
                "DENIED",
                "UNAVAILABLE",
            }:
                raise ValueError("La herramienta devolvió un estado no válido")
            canonical(result)
            self.transition(
                command_id,
                identity,
                state if state in {"APPLIED", "PARTIAL", "UNKNOWN", "FAILED"} else "FAILED",
            )
            return {"cmd_id": command_id, "state": state, **result}
        except asyncio.CancelledError:
            self.transition(command_id, identity, "UNKNOWN")
            raise
        except (TimeoutError, ConnectionError):
            self.transition(command_id, identity, "UNKNOWN")
            observed = (
                await self.read_after_timeout(args["entity_id"])
                if proposal.tool == "device.set_state"
                else None
            )
            detail = "No he podido confirmar la orden original."
            if observed is None:
                detail += " No se ha obtenido una lectura nueva del módulo."
            else:
                detail += " He consultado su estado actual por separado."
            return {
                "cmd_id": command_id,
                "state": "UNKNOWN",
                "error": "TIMEOUT",
                "text": detail,
                "observed_state": observed,
            }
        except (ValueError, KeyError) as exc:
            self.transition(command_id, identity, "FAILED")
            return {"cmd_id": command_id, "state": "FAILED", "text": str(exc)}

    def local_tool(self, identity: Identity, proposal: Proposal) -> dict[str, Any]:
        tool, args, owner = proposal.tool, proposal.args, identity.person_id
        if tool == "system.greeting":
            return {
                "text": "Hola, soy Raspi. Puedo ayudarte con tu casa, temporizadores e información de Internet. Dime qué necesitas."
            }
        if tool == "system.capabilities":
            available = [
                name for name, spec in TOOLS.items() if authorize(identity, spec["risk"]) != "deny"
            ]
            labels = {
                "device.set_state": "controlar dispositivos",
                "lights.set": "controlar luces",
                "sensor.read": "consultar sensores",
                "math.calculate": "hacer cálculos exactos",
                "knowledge.search": "consultar documentación local",
                "timer.set": "programar temporizadores",
                "timer.list": "consultar temporizadores",
                "timer.cancel": "cancelar temporizadores",
                "calendar.agenda": "consultar la agenda",
                "memory.list": "consultar recuerdos personales",
                "memory.remember": "guardar recuerdos",
                "memory.forget": "eliminar recuerdos",
                "shopping.list": "consultar la lista de la compra",
                "shopping.add": "añadir artículos a la lista",
                "shopping.check": "marcar artículos de la lista",
                "weather.current": "consultar meteorología",
                "news.headlines": "consultar noticias",
                "web.search": "buscar información en Internet",
                "stocks.quote": "consultar cotizaciones",
                "media.play": "reproducir música",
                "media.stop": "detener la música",
            }
            abilities = [labels[name] for name in available if name in labels]
            description = (
                "Puedo conversar y " + ", ".join(abilities) + "."
                if abilities
                else "Puedo conversar contigo."
            )
            return {"text": description, "tools": available}
        if tool == "knowledge.search":
            if identity.role == "guest":
                return {
                    "state": "FAILED",
                    "text": "La documentación local está reservada a miembros de la casa.",
                    "results": [],
                }
            results = self.store.search_knowledge(args["query"])
            if not results:
                return {
                    "state": "UNKNOWN",
                    "text": "No encuentro documentación local indexada sobre ese tema.",
                    "results": [],
                }
            return {
                "state": "APPLIED",
                "text": f"He encontrado {len(results)} fragmentos de documentación local.",
                "results": results,
            }
        if tool == "device.read" or (
            tool == "sensor.read"
            and (
                self.brain_mode in {"v2", "laya"}
                or not self.gateway.entities[args["entity_id"]].get("simulated", True)
            )
        ):
            from heyraspi.brain.readings import read_device

            return read_device(self.gateway.entities[args["entity_id"]])
        if tool == "sensor.read":
            entity = self.gateway.entities[args["entity_id"]]
            if entity["availability"] != "online" or not entity["state"]:
                return {"state": "UNAVAILABLE", "text": "Sin dato. El sensor no está disponible."}
            data = entity["state"]
            simulated = bool(entity.get("simulated") or data.get("simulated"))
            text = f"{data.get('temperature', 'sin dato')} grados; humedad {data.get('humidity', 'sin dato')} por ciento."
            return {
                "text": text + (" Lectura simulada." if simulated else ""),
                "device_state": data,
                "simulated": simulated,
            }
        if tool.startswith("shopping."):
            from heyraspi.core.shopping import shopping_result

            return shopping_result(self.store, proposal)
        if tool == "memory.remember":
            self.store.add_memory(owner, args["text"])
            return {"text": "Apuntado. Puedes verlo y borrarlo en Memoria."}
        if tool == "memory.list":
            items = (
                self.store.relevant_memories(owner, args["query"])
                if args.get("query")
                else self.store.memories(owner)
            )
            return {
                "text": "; ".join(item["text"] for item in items)
                or (
                    "No encuentro un recuerdo tuyo sobre eso."
                    if args.get("query")
                    else "Todavía no has guardado preferencias."
                ),
                "items": items,
            }
        if tool == "memory.forget":
            self.store.execute("DELETE FROM memory WHERE id=? AND person_id=?", (args["id"], owner))
            return {"text": "Preferencia borrada si pertenecía a tu cuenta."}
        if tool == "timer.set":
            count = self.store.rows(
                "SELECT count(*) AS n FROM scheduled WHERE owner=? AND state='pending'", (owner,)
            )[0]["n"]
            if count >= 8:
                raise PolicyError("Puedes tener hasta 8 temporizadores activos")
            timer_id = secrets.token_hex(12)
            self.store.execute(
                "INSERT INTO scheduled VALUES(?,?,?,?,?,?)",
                (
                    timer_id,
                    owner,
                    time.time() + args["seconds"],
                    "Europe/Madrid",
                    canonical({"channel": identity.channel, "seconds": args["seconds"]}),
                    "pending",
                ),
            )
            return {
                "text": f"Temporizador de {args['seconds']} segundos preparado.",
                "timer_id": timer_id,
                "seconds": args["seconds"],
            }
        if tool == "timer.list":
            items = self.store.rows(
                "SELECT id,due_at_utc,state FROM scheduled WHERE owner=? ORDER BY due_at_utc",
                (owner,),
            )
            active = sum(item["state"] == "pending" for item in items)
            return {
                "text": (
                    "Tienes un temporizador activo."
                    if active == 1
                    else f"Tienes {active} temporizadores activos."
                )
                if active
                else "No tienes ningún temporizador activo.",
                "items": items,
            }
        if tool == "timer.cancel":
            updated = self.store.execute(
                "UPDATE scheduled SET state='cancelled' WHERE id=? AND owner=? AND state='pending' AND due_at_utc>?",
                (args["id"], owner, time.time()),
            )
            if not updated.rowcount:
                return {"state": "NEEDS_INPUT", "text": "No tienes ese temporizador activo."}
            return {"timer_id": args["id"], "text": "Temporizador cancelado."}
        raise PolicyError("Herramienta no disponible")

    async def confirm(
        self, identity: Identity, cmd_id: str, accept: bool = True, progress=None
    ) -> dict[str, Any]:
        if cmd_id in self.agent.pending:
            return await self.agent.confirm(identity, cmd_id, accept, progress)
        return await self._confirm(identity, cmd_id, accept)

    async def _confirm(
        self, identity: Identity, cmd_id: str, accept: bool = True
    ) -> dict[str, Any]:
        rows = self.store.rows("SELECT * FROM command WHERE cmd_id=?", (cmd_id,))
        if not rows:
            raise PolicyError("Confirmación no disponible")
        row = rows[0]
        if (
            row["owner"] != identity.person_id
            or row["channel"] != identity.channel
            or row["state"] != "AWAITING_CONFIRMATION"
        ):
            raise PolicyError("La confirmación no pertenece a esta persona y canal o ya se usó")
        if row["deadline"] < time.time():
            self.transition(cmd_id, identity, "EXPIRED")
            raise PolicyError("Confirmación caducada")
        changed = self.store.execute(
            "UPDATE command SET state='VALIDATED' WHERE cmd_id=? AND state='AWAITING_CONFIRMATION'",
            (cmd_id,),
        ).rowcount
        if changed != 1:
            raise PolicyError("Confirmación ya utilizada")
        if not accept:
            self.transition(cmd_id, identity, "CANCELLED")
            return {"state": "CANCELLED", "text": "Acción cancelada."}
        return await self.execute(
            identity,
            Proposal(row["action"], json.loads(row["payload"])),
            risk=row["risk"],
            approved=True,
            cmd_id=cmd_id,
        )

    def due_timers(self) -> list[dict[str, Any]]:
        due = self.store.rows(
            "SELECT * FROM scheduled WHERE state='pending' AND due_at_utc<=?", (time.time(),)
        )
        for item in due:
            if self.store.execute(
                "UPDATE scheduled SET state='fired' WHERE id=? AND state='pending'", (item["id"],)
            ).rowcount:
                self.emit(
                    item["owner"],
                    "notification",
                    {
                        "id": item["id"],
                        "text": "Tu temporizador ha terminado.",
                        "channel": json.loads(item["payload"])["channel"],
                    },
                )
        return due
