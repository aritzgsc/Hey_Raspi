"""Perfil de laboratorio para el contrato de entrenamiento de Laya."""

import json
import os
import re
from dataclasses import replace
from time import perf_counter

from heyraspi.brain.deterministic_review import WRITES, candidate, certify, literal_stock, timer_duration
from heyraspi.brain.interpretation import (
    explicit_comparison, explicit_level, mentions_percentage, parts, quantity,
)
from heyraspi.brain.laya_brain import ENTITY_TOOLS, INTENTS, LayaBrain, PlanRejected
from heyraspi.brain.laya_pilot_contract import (
    FAMILIES,
    LABELS,
    OPEN_ARGUMENTS,
    QUESTIONS,
    baseline_catalogue,
    baseline_job,
    baseline_route,
    baseline_state,
    serialize,
    spec,
    state,
)
from heyraspi.brain.model_routing import inference_budget, laya_available, select_laya
from heyraspi.brain.numbers import number
from heyraspi.brain.plan import JOIN, Clarify, Condition, Node
from heyraspi.brain.receipts import interval
from heyraspi.brain.semantic_math import arithmetic_request, interpret_math, operand_spans
from heyraspi.brain.tool_routing import USES, eligible_tools, simulated_covers
from heyraspi.core.agent import personal_context_request
from heyraspi.core.calculator import parse_math_request
from heyraspi.core.lights import operations_for_batch
from heyraspi.core.models import Proposal
from heyraspi.core.read_intent import bind_read
from heyraspi.core.router import action_text, news_request, remember_request, weather_request
from heyraspi.integrations.internet import search_terms
from heyraspi.integrations.search_query import biography_request
from heyraspi.brain.web_evidence import date_question
from heyraspi.brain.research import lookup_question


def named_devices(text, entities):
    """Liga referencias literales del inventario y da prioridad al alias más largo."""

    def words(value):
        return tuple("".join(c if c.isalnum() else " " for c in action_text(value)).split())

    aliases = {}
    for key, entity in entities:
        for field in ("plan_name", "name", "area"):
            if alias := words(entity.get(field) or ""):
                aliases.setdefault(alias, set()).add(key)
    by_length = sorted(aliases, key=len, reverse=True)
    tokens = words(text)
    found = {}
    cursor = 0
    while cursor < len(tokens):
        match = next(
            (alias for alias in by_length if tokens[cursor : cursor + len(alias)] == alias),
            (),
        )
        if match and len(aliases[match]) == 1:
            found[next(iter(aliases[match]))] = None
        cursor += len(match) or 1
    return list(found)


def inventory_words(value):
    """Normalize inventory labels, not the user's intent or requested action."""
    return tuple(word for word in "".join(c if c.isalnum() else " " for c in action_text(value)).split()
                 if word not in {"de", "del", "la", "las", "el", "los"})


def inventory_matches(text, entities, *, fields=("plan_name", "name", "area")):
    """Bind names and rooms. A complete device label takes priority in its room.

    This permits reordered words in a *complete* label, but never chooses a
    device based on a single generic word or a fuzzy similarity score.
    """
    tokens = inventory_words(text)
    token_set = set(tokens)
    aliases = {}
    entries = dict(entities)
    for key, entry in entries.items():
        for field in fields:
            if alias := inventory_words(entry.get(field) or ""):
                aliases.setdefault(alias, set()).add(key)
    ordered = sorted(aliases, key=lambda a: (-len(a), a))
    found = set()
    cursor = 0
    while cursor < len(tokens):
        alias = next((a for a in ordered if tokens[cursor:cursor + len(a)] == a), ())
        if alias:
            found.update(aliases[alias])
        cursor += len(alias) or 1
    # A room may match before a non-contiguous device label. Resolve complete
    # labels within that room; e.g. a name containing a position or side.
    # Do not let a label from a different room expand the scoped set.
    if len(found) > 1 and ("name" in fields or "plan_name" in fields):
        specific = set()
        for key in found:
            entry = entries[key]
            for field in ("name", "plan_name"):
                label = inventory_words(entry.get(field) or "")
                if len(label) >= 2 and set(label) <= token_set:
                    specific.add(key)
        if specific:
            found = specific
    return found


# Vocabulario de alcance y clases, independiente del verbo que seleccione el modelo.
UNIVERSAL = {"todo", "toda", "todos", "todas", "cada", "entero", "entera", "completo", "completa"}
DWELLINGS = {"casa", "vivienda", "hogar", "piso", "apartamento", "domicilio"}
DEVICE_GROUPS = {
    "lights.set": {"luces", "lamparas", "bombillas", "focos", "iluminacion"},
    "simulation.set": {"persianas", "persiana", "estores", "cortinas"},
}
SCOPE_EXCEPTIONS = {"excepto", "menos", "salvo"}
SCOPE_LIMITS = {"no", "nunca", "jamas", "sin"} | SCOPE_EXCEPTIONS
ARTICLES = {"la", "las", "el", "los", "mi", "mis", "nuestra", "nuestro", "su", "sus"}


def request_words(text):
    return "".join(c if c.isalnum() else " " for c in action_text(text)).split()


def explicit_cover_target(text):
    words = set(request_words(text))
    covered = DEVICE_GROUPS["simulation.set"] | {"estor", "cortina"}
    lighting = DEVICE_GROUPS["lights.set"] | {"luz", "lampara", "bombilla", "foco"}
    return bool(covered & words) and not lighting & words


def housewide_evidence(text, tool):
    """Expandir un destino exige un alcance expreso en la orden actual."""
    words = request_words(text)
    if SCOPE_LIMITS.intersection(words):
        return False

    kind = DEVICE_GROUPS[tool]
    if (
        tool == "simulation.set"
        and len(words) >= 3
        and words[-2] == "las"
        and words[-1] in kind - {"persiana"}
        and not DEVICE_GROUPS["lights.set"].intersection(words)
    ):
        return True
    other = DEVICE_GROUPS["simulation.set" if tool == "lights.set" else "lights.set"]
    if other.intersection(words):
        return False
    area = {"habitaciones", "estancias", "espacios", "plantas"}
    scope = [word for word in words if word not in ARTICLES and word not in {"este", "esta"}]
    for index, word in enumerate(scope):
        if word in DWELLINGS and (
            (index and scope[index - 1] in UNIVERSAL)
            or (index + 1 < len(scope) and scope[index + 1] in UNIVERSAL)
        ):
            return True
        if word not in kind | area:
            continue
        tail = scope[index + 1 :]
        if len(tail) >= 2 and tail[0] in {"de", "del", "en"} and tail[1] in DWELLINGS:
            return True
        if index and scope[index - 1] in UNIVERSAL:
            if not tail or tail[0] not in {"de", "del", "en", "que"}:
                return True
            if tail[0] == "que" and DWELLINGS.intersection(tail):
                return True
    return False


def named_biography(text):
    request = biography_request(text)
    if (
        request
        and not personal_context_request(text)
        and 2 <= len(request[1].split()) <= 7
        and sum(word.istitle() and word.isalpha() for word in request[1].split()) >= 2
    ):
        return request
    return None


def current_request(data):
    """Una orden nueva no hereda destinos ni operaciones del turno anterior."""
    return {
        key: value for key, value in data.items() if key not in {"turno_anterior", "referentes"}
    }


def expand_device_reference(text, task, entities):
    """Resolve an object pronoun or a subjectless property read, not an intent.

    Only an actual, previously executed, uniquely identified device qualifies.
    Ambiguous, quoted, conditional and explicitly named requests remain untouched.
    The ordinary baseline still decides the mode, family and operation.
    """
    if task is None or task.tool not in {"lights.set", "device.read", "sensor.read", "simulation.set"}:
        return None
    keys = Node(task, "").resources()
    if len(keys) != 1:
        return None
    key = next(iter(keys))
    entry = entities.get(key)
    if not entry or not entry.get("name") or not entry.get("class_"):
        return None
    plain = action_text(text)
    if (re.search(r'["«»“”;]|\b(?:no|nunca|jamas|si|excepto|salvo|sin|hipotetic\w*|imagina|ejemplo)\b', plain)
            or len(JOIN.split(text)) != 1 or inventory_matches(text, list(entities.items()))):
        return None
    name = entry["name"]
    kind = entry["class_"]
    # Closed grammatical forms of object attachment. No verb is mapped to a
    # tool here: the original verb is retained in the resolved message.
    attached = re.fullmatch(
        r"(?P<verb>pon|haz|da|enciende|apaga|ajusta|deja|sube|baja|abre|cierra|cambia|consulta|comprueba|mira|activa|desactiva)(?P<pronoun>la|lo)(?P<rest> .+)?", plain
    )
    if attached:
        tail = attached["rest"] or ""
        # Do not expand an object into a destination if the rest of the
        # sentence might introduce a new target or condition.
        if tail and tail not in {" ahora", " del todo", " completamente"}:
            level_tail = re.fullmatch(r" (?:al|a|hasta|en) (.+?)\s*(?:%|por ciento)(?: ahora)?", tail)
            if not level_tail or number(level_tail[1]) is None or explicit_level(plain) is None:
                return None
        # Feminine light/blind or masculine device labels are possible. A
        # unique confirmed object supplies the referent, not the action.
        article = "la" if attached["pronoun"] == "la" else "el"
        target = name if action_text(name).split()[0] in {"la", "el"} else article + " " + name
        resolved = attached["verb"] + " " + target + (attached["rest"] or "")
        return key, resolved
    prop = re.fullmatch(
        r"(?P<question>que (?:brillo|luminosidad|estado|temperatura|humedad|posicion|apertura)) (?P<verb>tiene|marca|mide|hay)(?P<tail> ahora| en este momento| actualmente)?", plain
    )
    if prop:
        field = prop["question"].split()[-1]
        permitted = {"light": {"brillo", "luminosidad", "estado"},
                     "sensor": {"temperatura", "humedad", "estado"},
                     "cover": {"posicion", "apertura", "estado"}}
        if field in permitted.get(kind, set()):
            article = "el" if kind == "sensor" or action_text(name).split()[0] in {"foco", "dispositivo", "sensor", "estor"} else "la"
            target = name if action_text(name).split()[0] in {"la", "el"} else article + " " + name
            return key, prop["question"] + " " + prop["verb"] + " " + target + (prop["tail"] or "") + "?"
    return None


def bound_news_arguments(text):
    """Parse optional filters only after the neural selector chose headlines."""
    from heyraspi.brain.slots import news
    return news(text) or news_request(text)


class PilotLayaBrain(LayaBrain):
    @property
    def is_p3(self):
        return getattr(self.engine.laya, "profile", None) == "p3"

    @property
    def requires_laya_review(self):
        # P3's measured routing contract is not a plan-authorization contract.
        # Qwen independently reviews every write, followed by preflight.
        return not self.is_p3

    def state(self, session, previous):
        references = previous.task.args if previous.task else None
        if self.is_p3 and previous.task:
            references = dict(references)
            ids = Node(previous.task, "").resources()
            entries = self.engine.gateway.entities
            references["herramienta"] = previous.task.tool
            references["destinos"] = [entries[key]["name"] for key in sorted(ids) if key in entries]
        return serialize(
            state(
                session.user_text,
                anterior={"usuario": previous.exchange[0], "raspi": previous.exchange[1]}
                if previous.exchange
                else None,
                referentes=references,
            )
        )

    async def ask(self, session, data, stage, options=None):
        if self.is_p3:
            return await self.ask_baseline(session, data, stage, options)
        question = spec(stage, options)
        decision = await select_laya(
            self.engine, session, serialize(data), question["instructions"], question["criteria"]
        )
        source = "laya"
        if decision in {None, "aclarar"} and stage in {"modo", "familia", "operacion"}:
            if recovered := await self.resolve_menu(session, data, question):
                decision, source = recovered, "qwen"
        session.routing.setdefault("pilot_stages", []).append(
            {
                "stage": stage,
                "choice": decision,
                "source": source,
                "options": list(question["criteria"]),
            }
        )
        return decision

    async def ask_baseline(self, session, data, stage, options=None, *, context=None):
        # Always send the unchanged, frozen baseline job first. An abstention
        # does not authorize recycling the last service, target or arguments.
        fresh = data if data.get("pendiente") else current_request(data)
        job = baseline_job(fresh, stage, options)
        choice = await select_laya(self.engine, session, job["state"], job["question"], job["options"])
        source, variant = "laya", "baseline_current"
        fallback = context if context is not None else data
        if choice in {None, "aclarar"}:
            q = spec(stage, options)
            recovery_data = fresh
            # A resolved reference already contains its target in peticion.
            # Replaying the previous action here can turn a new write into a
            # read (or repeat an old write). Recover the current operation with
            # the bounded menu; only unresolved references need raw history.
            resolved = session.routing.get("resolved_reference")
            if resolved is not None:
                recovery_data = {**fresh, "referencia_resuelta": {
                    "mensaje_original": resolved["original"],
                    "peticion_resuelta": resolved["resolved"],
                    "destino": resolved["entity_id"],
                }}
                q["guía"] = q.get("guía", "") + (
                    " El destino de la referencia ya está identificado. Decide exclusivamente "
                    "la operación nueva. Pedir alcanzar un valor es un cambio; preguntar por "
                    "el valor actual es una lectura. Una cifra por sí sola no distingue ambos. "
                    "Respeta negaciones, condiciones y la intención del mensaje original."
                )
            elif fallback != fresh and await self.needs_reference(session, fallback):
                recovery_data = {**fresh, **{k: fallback[k] for k in ("turno_anterior", "referentes") if k in fallback}}
                other = baseline_job(recovery_data, stage, options)
                recovered = await select_laya(self.engine, session, other["state"], other["question"], other["options"])
                if recovered not in {None, "aclarar"}:
                    choice, variant = recovered, "baseline_context"
            if choice in {None, "aclarar"}:
                recovered = await self.resolve_menu(session, recovery_data, q)
                if recovered in q["criteria"]:
                    choice, source = recovered, "qwen"
                    variant = ("bounded_resolved_reference" if resolved is not None else
                               "bounded_context" if recovery_data != fresh else "bounded_current")
        session.routing.setdefault("pilot_stages", []).append({
            "stage": stage, "choice": choice, "source": source,
            "options": list(job["options"]), "input_variant": variant,
        })
        return choice

    async def needs_reference(self, session, data):
        """One independent check: the prior turn is evidence, not an instruction."""
        if not (data.get("turno_anterior") or data.get("referentes")):
            return False
        if "context_reference" in session.routing:
            return session.routing["context_reference"] == "reference"
        choice = await self.resolve_menu(session, data, {
            "instructions": "¿Hace falta resolver una referencia al turno anterior para entender la petición actual?",
            "guía": " Una pregunta nueva con tema, acción o destino propio no hereda la tarea anterior. Solo usa una referencia si el mensaje actual depende realmente de ella.",
            "criteria": {
                "reference": "El mensaje depende de un objeto, tema, dato o dispositivo identificable en el turno anterior.",
                "new": "La petición tiene un asunto propio, o el turno anterior no permite resolverla.",
            },
        })
        session.routing["context_reference"] = choice or "unresolved"
        return choice == "reference"

    async def resolve_menu(self, session, data, question):
        if self.is_p3:
            return await self.resolve_baseline_menu(session, data, question)
        choose = getattr(self.engine.model, "select_meaning", None)
        if choose is None or session.routing.get("qwen_roles", []).count("resolve_menu") >= 2:
            return None
        options = question["criteria"]
        if question["instructions"] == QUESTIONS["familia"][0]:
            options = {
                **options,
                "chat": "Responder a una conversación o petición creativa sin herramientas.",
            }
        session.routing.setdefault("qwen_roles", []).append("resolve_menu")
        try:
            async with inference_budget(session, 12, "resolve_menu"), self.engine.inference_lock:
                session.routing_turns += 1
                started = perf_counter()
                try:
                    instruction = question["instructions"] + question.get(
                        "guía",
                        " Elige la opción que mejor describe la petición completa. "
                        "Los comentarios y la ficción no solicitan una acción. "
                        "El historial solo sirve para referencias. Elige aclarar si falta un dato esencial.",
                    )
                    extract = getattr(self.engine.model, "route_request", None)
                    if extract:
                        response = await extract(
                            [
                                {"role": "system", "content": instruction},
                                {
                                    "role": "user",
                                    "content": serialize(
                                        {
                                            "peticion": data["peticion"],
                                            "opciones": options,
                                            "turno_anterior": data.get("turno_anterior"),
                                        }
                                    ),
                                },
                            ],
                            {
                                "type": "object",
                                "properties": {"eleccion": {"enum": list(options)}},
                                "required": ["eleccion"],
                                "additionalProperties": False,
                            },
                        )
                        value = json.loads(response.get("content") or "null")
                        choice = (
                            value["eleccion"]
                            if isinstance(value, dict) and not response.get("tool_calls")
                            else None
                        )
                    else:
                        choice = await choose(instruction, serialize(data), options)
                finally:
                    session.timings["qwen_ms"] = (
                        session.timings.get("qwen_ms", 0) + (perf_counter() - started) * 1000
                    )
        except (OSError, TimeoutError, ValueError, KeyError, TypeError):
            return None
        return choice if isinstance(choice, str) and choice in options else None

    async def resolve_baseline_menu(self, session, data, question):
        choose = getattr(self.engine.model, "select_meaning", None)
        structured = getattr(self.engine.model, "route_request", None)
        roles = session.routing.setdefault("qwen_roles", [])
        if (choose is None and structured is None) or roles.count("resolve_menu") >= 6:
            return None
        options = question["criteria"]
        # Enrich descriptions for Qwen, never change the menu sent to P3.
        descriptions = {key: value + (" " + USES[key] if key in USES else "")
                        for key, value in options.items()}
        instruction = question["instructions"] + question.get("guía", "")
        instruction += (" El mensaje actual manda. El historial solo aclara referencias. "
                        "No confundas negaciones, citas o ficción con órdenes.")
        if question["instructions"] in {QUESTIONS[key][0] for key in ("modo", "familia", "operacion")}:
            instruction += (" No añadas operaciones ni conviertas una acción en conversación. "
                            "Si el servicio es identificable, elige su opción aunque falten argumentos; "
                            "los argumentos se completan después.")
        roles.append("resolve_menu")
        started = perf_counter()
        try:
            async with inference_budget(session, 18, "resolve_menu"), self.engine.inference_lock:
                session.routing_turns += 1
                if structured is not None and getattr(self.engine.model, "route_tools", None):
                    # Production llama.cpp: emit the actual allowed identifier.
                    # No response text, no tool calls, no implicit letter mapping.
                    contract = {"type": "object", "properties": {"eleccion": {"enum": list(options)}},
                                "required": ["eleccion"], "additionalProperties": False}
                    prompt = (instruction + "\nOpciones:\n" + "\n".join(
                        f"{key}: {value}" for key, value in descriptions.items()) +
                        "\nDevuelve un JSON con eleccion igual al identificador de la opción. "
                        "Una consulta de hechos o noticias verificables no es charla. "
                        "Una acción sobre varios equipos del mismo tipo puede ser una sola operación.")
                    reply = await self.engine.model.route_tools(
                        [{"role": "system", "content": prompt},
                         {"role": "user", "content": serialize(data)}], contract, max_tokens=48)
                    value = json.loads(reply.get("content") or "null")
                    choice = value.get("eleccion") if isinstance(value, dict) and not reply.get("tool_calls") else None
                    session.routing.setdefault("qwen_menu_results", []).append({
                        "question": question["instructions"], "choice": choice})
                elif choose is not None:
                    choice = await choose(instruction, serialize(data), descriptions)
                else:
                    choice = None
        except (OSError, TimeoutError, ValueError, KeyError, TypeError):
            return None
        finally:
            session.timings["qwen_ms"] = session.timings.get("qwen_ms", 0) + (perf_counter()-started)*1000
        return choice if isinstance(choice, str) and choice in options else None

    async def interpret_rescue(self, session, instruction, labels, text, *, role="intent_rescue"):
        model = getattr(self.engine.model, "route_tools", None)
        roles = session.routing.setdefault("qwen_roles", [])
        if model is None or role in roles:
            return None
        if role == "intent_rescue":
            session.routing["used_intent_rescue"] = True
        roles.append(role)
        schema = {
            "type": "object",
            "properties": {"accion": {"enum": labels}},
            "required": ["accion"],
            "additionalProperties": False,
        }
        try:
            async with inference_budget(session, 18, role), self.engine.inference_lock:
                session.routing_turns += 1
                started = perf_counter()
                try:
                    reply = await model(
                        [
                            {"role": "system", "content": instruction},
                            {"role": "user", "content": text},
                        ],
                        schema,
                        max_tokens=50,
                    )
                finally:
                    session.timings["qwen_ms"] = (
                        session.timings.get("qwen_ms", 0) + (perf_counter() - started) * 1000
                    )
            value = json.loads(reply.get("content") or "null")
        except (OSError, TimeoutError, ValueError, TypeError):
            return None
        if (
            isinstance(value, dict)
            and value.get("accion") in labels
            and not reply.get("tool_calls")
        ):
            return value["accion"]
        return None

    async def clarify_intent(self, session):
        return await self.interpret_rescue(
            session,
            "Indica lo que pide el usuario. timer = que le avisen cuando transcurra un plazo. "
            "memory_save = que se recuerde un dato suyo que ahora aporta. "
            "memory_read = saber un dato propio ya conocido. chat = que se le conteste o se le cuente algo creativo. "
            "web = averiguar un hecho público de un tema concreto. none = otro tipo o tema desconocido. Devuelve un JSON {accion}.",
            ["timer", "memory_save", "memory_read", "chat", "web", "none"],
            session.user_text,
        )

    async def resolve_reference(self, session, previous, encoded):
        if previous.public_question and not named_biography(session.user_text):
            selection = await select_laya(
                self.engine,
                session,
                encoded,
                "Does the current message ask to retry the same public search?",
                {
                    "repeat": "Retry the last public query in the previous turn. No new topic is supplied.",
                    "new": "A different task, a new topic, a different resource, or no request.",
                },
            )
            if selection != "repeat":
                selection = await self.interpret_rescue(
                    session,
                    "Hay una búsqueda anterior. Decide si el nuevo mensaje pide intentarla otra vez en Internet. "
                    "repeat = repetir la búsqueda. new = cualquier otro tema o acción. Devuelve un JSON {accion}.",
                    ["repeat", "new"],
                    session.user_text,
                    role="public_reference",
                )
            if selection == "repeat":
                session.routing["retry_public_question"] = True
                return "web.search"
        if (
            previous.task
            and previous.task.tool == "memory.remember"
            and not session.routing.get("used_intent_rescue")
        ):
            continuity = await select_laya(
                self.engine,
                session,
                encoded,
                "Does the current question ask to recall the same personal fact from the previous exchange?",
                {
                    "memory": "The user is asking to recall their own fact from the last turn.",
                    "new": "Does not request the same personal fact or is not a question.",
                },
            )
            if continuity == "memory":
                session.routing["memory_reference"] = True
                return "memory.list"
        if not previous.task or previous.task.tool != "timer.set" or not previous.exchange:
            return None
        text = action_text(session.user_text).strip(" .?!¿¡")
        if quantity(text):
            return None
        units = {"segundo": 1, "minuto": 60, "hora": 3600}
        prior_units = {
            units[word.rstrip("s")]
            for word in action_text(previous.exchange[0]).split()
            if word.rstrip("s") in units
        }
        words = text.split()
        measurements = set()
        for start in range(len(words)):
            for end in range(min(start + 8, len(words)), start, -1):
                if (value := number(" ".join(words[start:end]))) is not None:
                    measurements.add(value)
                    break
        if len(measurements) != 1 or len(prior_units) != 1:
            return None
        converted = next(iter(measurements)) * next(iter(prior_units))
        if not 0 < converted <= 86400 or converted != int(converted):
            return None
        selection = await select_laya(
            self.engine,
            session,
            encoded,
            "Does the latest request ask for another countdown using the same unit as the previous one?",
            {
                "again": "Create a new timer like the last one, with the newly stated number of the same unit.",
                "new": "A different intention or ambiguous reference. No timer should be created.",
            },
        )
        if selection == "again":
            session.routing["timer_followup_seconds"] = int(converted)
            return "timer.set"
        return None

    async def resolve(self, session, previous, current, progress, source):
        if self.is_p3 and not getattr(previous, "pending_target", None):
            entries = self.engine.gateway.entities
            expanded = expand_device_reference(session.user_text, previous.task, entries)
            if expanded:
                key, resolved = expanded
                session.routing["resolved_reference"] = {"original": session.user_text,
                    "resolved": resolved, "entity_id": key}
                session.routing["context_reference"] = "reference"
                session.user_text = resolved
        if self.is_p3 and getattr(previous, "pending_target", None):
            pending = previous.pending_target
            answer = inventory_words(session.user_text)
            choices = [(key, label) for key, label in pending["candidates"].items()
                       if answer and answer == inventory_words(label)]
            if len(choices) == 1:
                from heyraspi.core.catalog import sync_rooms
                sync_rooms(self.engine)
                schemas = eligible_tools(self.engine, session.identity, public=True)
                if pending["tool"] not in schemas:
                    raise Clarify("La herramienta ya no está disponible.")
                key, label = choices[0]
                session.routing["resumed_target"] = {"tool": pending["tool"], "id": key}
                session.user_text = pending["request"] + "\nDestino concretado: " + label
                session.selector, session.route = "Laya", "decision"
                return await self.complete_selection(session, previous, current, progress,
                    schemas, self.state(session, previous), pending["tool"], source="context")
        if not self.is_p3 and laya_available(self.engine) and (
            previous.public_question
            or previous.task
            and previous.task.tool in {"timer.set", "memory.remember"}
        ):
            encoded = self.state(session, previous)
            schemas = eligible_tools(self.engine, session.identity, public=True)
            if (reference := await self.resolve_reference(session, previous, encoded)) in schemas:
                return await self.complete_selection(
                    session, previous, current, progress, schemas, encoded, reference, source="laya"
                )
        try:
            return await super().resolve(session, previous, current, progress, source)
        except Clarify as exc:
            if (
                isinstance(exc, PlanRejected)
                and exc.detail["code"] == "unbound_condition"
                and session.routing.get("resolved_tool") != "plan"
                and not session.steps
                and not session.receipts
            ):
                schemas = eligible_tools(self.engine, session.identity, public=False)
                session.routing.pop("plan_rejection", None)
                return await self.complete_selection(
                    session,
                    previous,
                    current,
                    progress,
                    schemas,
                    self.state(session, previous),
                    "plan",
                    source="validated_condition",
                )
            if (
                isinstance(exc, PlanRejected)
                and exc.detail["code"] in {"unbound_shopping_items", "arithmetic_conflict"}
                and not session.steps
                and not session.receipts
            ):
                schemas = eligible_tools(self.engine, session.identity, public=True)
                encoded = self.state(session, previous)
                allowed = schemas
                if exc.detail["code"] == "arithmetic_conflict":
                    allowed = {
                        key: value for key, value in schemas.items() if key == "math.calculate"
                    }
                if recovered := await self.recover_read_intent(session, encoded, allowed):
                    session.routing.pop("plan_rejection", None)
                    return await self.complete_selection(
                        session,
                        previous,
                        current,
                        progress,
                        schemas,
                        encoded,
                        recovered,
                        source="qwen",
                    )
            if self.is_p3:
                # Preserve reference and validated-condition recovery, but never
                # overwrite a resolved route with the legacy social classifier.
                if (session.routing.get("resolved_tool") == "ask" and not session.steps
                        and not session.receipts and (previous.public_question or previous.task)):
                    encoded = self.state(session, previous)
                    schemas = eligible_tools(self.engine, session.identity, public=True)
                    reference = await self.resolve_reference(session, previous, encoded)
                    if reference in schemas:
                        return await self.complete_selection(session, previous, current, progress,
                            schemas, encoded, reference, source="laya")
                raise
            if exc.state not in {"NEEDS_INPUT", "UNSUPPORTED"} or session.steps or session.receipts:
                raise
            if session.routing.get("resolved_tool") in {"chat", "web.search"}:
                raise
            encoded = self.state(session, previous)
            if session.routing.get("resolved_tool") == "plan":
                if await self.social_intent(session):
                    session.routing.pop("plan_rejection", None)
                    return await self.complete_selection(
                        session, previous, current, progress, {}, encoded, "chat", source="laya"
                    )
                raise
            if isinstance(exc, PlanRejected):
                raise
            options = {
                "chat": "Responder al saludo, comentario, emoción, despedida, humor o petición creativa.",
                "aclarar": "Falta un dato o una operación doméstica o personal necesita aclaración.",
            }
            selected = await self.resolve_menu(
                session,
                json.loads(encoded),
                {
                    "instructions": "¿Qué respuesta sin cambiar nada solicita la petición?",
                    "criteria": options,
                },
            )
            # La recuperación tras un rechazo solo puede pedir contexto o conversar.
            # Las operaciones exteriores requieren su propio enrutado desde la petición original.
            if selected != "chat" or not await self.confirm_chat(session, encoded):
                raise
            return await self.complete_selection(
                session, previous, current, progress, {}, encoded, selected, source="laya"
            )

    async def social_intent(self, session):
        options = {
            "chat": "A greeting, thank-you, casual remark, joke or creative request. A made-up story or funny name is not an operation.",
            "tool": "An actual request for an action or factual information. Includes requests to be reminded after a duration, forecasts and device state.",
            "unclear": "The purpose is missing.",
        }
        return (
            await select_laya(
                self.engine,
                session,
                serialize(state(session.user_text)),
                "Does the latest message request a service, or is it social or creative?",
                options,
            )
            == "chat"
        )

    async def confirm_chat(self, session, encoded):
        options = {
            "charla": QUESTIONS["modo"][1]["charla"],
            "aclarar": "Es una petición incompleta, una orden, o pide información verificable.",
        }
        return (
            await select_laya(
                self.engine,
                session,
                encoded,
                "¿Esta petición se puede responder solo conversando, sin herramientas ni datos de la casa?",
                options,
            )
            == "charla"
        )

    def bind_deterministic(self, session, tool):
        """Bind only the tool already selected by the baseline route."""
        if not self.is_p3 or session.routing.get("route_source") != "laya":
            return None
        if tool not in WRITES | {"stocks.quote", "memory.list"}:
            return None
        proposal = candidate(self.engine, session.identity, session.user_text, tool)
        if proposal is not None:
            session.routing.setdefault("literal_bindings", []).append(tool)
        return proposal

    def semantic_review_required(self, session, state, nodes):
        if not self.is_p3:
            return super().semantic_review_required(session, state, nodes)
        if session.routing.get("route_source") != "laya":
            session.routing["review_policy"] = {"backend": "qwen", "reason": "route_recovery_or_context"}
            return True
        verdict, reason = certify(self.engine, session, nodes)
        session.routing["review_policy"] = {"backend": "qwen", "reason": reason}
        if verdict == "mismatch":
            session.routing["review_policy"]["backend"] = "deterministic"
            session.routing["write_review"] = "rejected"
            raise Clarify("La propuesta no coincide con los argumentos de tu petición. No he cambiado nada.")
        if verdict == "matched":
            session.routing["review_policy"]["backend"] = "deterministic"
            session.routing["semantic_review_backend"] = "deterministic"
            session.routing["write_review"] = "not_required"
            return False
        return True

    async def approve_plan(self, session, state, nodes):
        reference = session.routing.get("resolved_reference") if self.is_p3 else None
        if reference and (len(nodes) != 1 or nodes[0].task.tool not in {"lights.set", "device.read", "sensor.read", "simulation.set"}
                          or nodes[0].resources() != {reference["entity_id"]}):
            raise PlanRejected("reference_mismatch", "La propuesta no conserva el dispositivo al que te refieres.")
        split = parts(action_text(session.user_text).strip(" .?!¿¡"))
        measurement = quantity(split[0]) if split and split[0] else None
        changes = [node for node in nodes if node.writes]
        if explicit_cover_target(session.user_text) and any(
            node.task.tool == "lights.set" for node in changes
        ):
            raise Clarify("La orden se refiere a persianas. ¿Qué cambio quieres hacer?")
        if any(node.task.tool in {"lights.set", "simulation.set"} for node in changes):
            if arithmetic_request(session.user_text):
                raise PlanRejected(
                    "arithmetic_conflict",
                    "La solicitud contiene un cálculo. No he cambiado ningún dispositivo.",
                )
        if measurement and measurement[0] in {"temperature", "humidity"} and changes:
            comparator = explicit_comparison(split[0])
            if any(
                not node.when
                or any(
                    condition.field != measurement[0]
                    or number(condition.threshold) != measurement[1]
                    or (comparator is not None and condition.op != comparator)
                    for condition in node.when
                )
                for node in changes
            ):
                raise PlanRejected(
                    "unbound_condition",
                    "Hay una condición en la petición. No haré cambios sin comprobarla.",
                )
        for node in nodes:
            if node.task.tool == "timer.set":
                amount = quantity(action_text(node.clause).strip(" .?!¿¡"))
                literal_seconds = timer_duration(node.clause) if self.is_p3 else None
                expected = literal_seconds if literal_seconds is not None else (
                    amount[1]
                    if amount and amount[0] == "seconds"
                    else session.routing.get("timer_followup_seconds")
                )
                if expected != node.task.args["seconds"]:
                    raise PlanRejected(
                        "unbound_timer_duration", "¿Cuánto debe durar el temporizador?"
                    )
            if node.task.tool in {"shopping.add", "shopping.check"}:
                literal = " " + action_text(node.clause) + " "
                if any(
                    " " + action_text(item) + " " not in literal for item in node.task.args["items"]
                ):
                    raise PlanRejected("unbound_shopping_items", "¿Qué productos quieres cambiar?")
        if self.is_p3:
            for node in nodes:
                task = node.task
                if task.tool not in {"lights.set", "simulation.set", "device.read", "sensor.read"}:
                    continue
                clause = node.clause or session.user_text
                # A conditional measurement is not a brightness or opening value.
                fragments = parts(action_text(clause))
                if node.writes and fragments and fragments[0]:
                    clause = fragments[1]
                if task.tool == "simulation.set":
                    candidates = list(simulated_covers(self.engine).items())
                else:
                    kind = "sensor" if task.tool == "sensor.read" else "light"
                    candidates = [(key, entry) for key, entry in self.engine.gateway.entities.items() if entry.get("class_") == kind]
                literal = inventory_matches(clause, candidates)
                actual = ({op["entity_id"] for op in operations_for_batch(task.args)}
                          if task.tool == "lights.set" else node.resources())
                if literal and not actual <= literal:
                    raise PlanRejected("unbound_inventory_target", "La propuesta contiene un equipo distinto al solicitado.", tool=task.tool)
                if (node.writes and task.tool in DEVICE_GROUPS and not literal
                    and UNIVERSAL.intersection(request_words(clause)) and housewide_evidence(clause, task.tool)
                    and actual != {key for key, _ in candidates}):
                    raise PlanRejected("incomplete_inventory_target", "La propuesta no incluye todos los equipos solicitados.", tool=task.tool)
                if node.writes and (level := explicit_level(clause)) is not None:
                    if task.tool == "simulation.set":
                        valid = task.args.get("value") == level
                    else:
                        valid = all(c["action"] == "set_brightness" and c.get("value") == level for c in operations_for_batch(task.args))
                    if not valid:
                        raise PlanRejected("unbound_level", "La propuesta no conserva el porcentaje indicado.", tool=task.tool)
            if os.getenv("HEYRASPI_P3_TRACE_FILE"):
                session.routing["plan_preview"] = [
                    {"tool": n.task.tool, "args": n.task.args, "after": n.after, "when": [vars(c) for c in n.when]}
                    for n in nodes
                ]
            data = json.loads(state)
            if not data.get("pendiente") and session.routing.get("context_reference") != "reference":
                data = current_request(data)
            if session.routing.get("bound_timer"):
                data["temporizador_resuelto"] = session.routing["bound_timer"]
            if session.routing.get("resolved_reference"):
                resolved = session.routing["resolved_reference"]
                data = {"peticion": session.user_text, "referencia_resuelta": resolved}
            state = serialize(data)
        if session.routing.get("whole_home"):
            state = serialize(current_request(json.loads(state)))
        return await super().approve_plan(session, state, nodes)

    async def speech_act(self, session):
        options = {
            "write": "Do or change something in real life now: a direct request to operate, create, set, add, save, stop or cancel.",
            "read": "Ask a factual question or retrieve information, status, measurements or existing data.",
            "chat": "A greeting, thank-you, casual remark, joke or creative request. A made-up story or funny name.",
            "blocked": "The action is negated, quoted, hypothetical, or the user's request is unclear.",
        }
        return await select_laya(
            self.engine,
            session,
            session.user_text,
            "What speech act is performed by the current message?",
            options,
        )

    async def review_public_query(self, session, data):
        if not self.is_p3:
            return await super().review_public_query(session, data)
        proposal = json.loads(data)
        public = proposal["consulta_propuesta"]
        tool = public["herramienta"]
        args = public["argumentos"]
        if not personal_context_request(session.user_text) and not re.search(r'["«»“”]|\b(?:no|nunca|jamas|si|excepto|salvo)\b', action_text(session.user_text)):
            bound = (weather_request(session.user_text) if tool == "weather.current"
                     else bound_news_arguments(session.user_text) if tool == "news.headlines"
                     else literal_stock(session.user_text) if tool == "stocks.quote" else None)
            if bound and bound.tool == tool:
                # Independently parsed, literal read parameters. This is not a
                # second routing decision. Privacy/permissions still run in preflight.
                # A model cannot authorize a conflicting value over literal evidence.
                session.routing.setdefault("public_review", []).append({"tool": tool, "source": "literal_arguments", "args": args, "expected": bound.args})
                return "public" if bound.args == args else "reject"
        context = proposal.get("estado", {})
        if session.routing.get("context_reference") != "reference":
            context = current_request(context)
        return await self.resolve_menu(session, {
            "peticion": session.user_text,
            "contexto": context,
            "consulta_propuesta": proposal["consulta_propuesta"],
        }, {
            "instructions": "¿Coincide la consulta propuesta con la petición actual, incluida su clase de información, tema y periodo?",
            "guía": " Una previsión exterior no es un boletín de noticias. Una pregunta histórica no pide titulares. Una cotización no es una búsqueda genérica. Rechaza una consulta distinta o privada, aunque el proveedor exista.",
            "criteria": {
                "public": "La consulta pública solicitada coincide en servicio, tema, lugar y periodo y no contiene datos privados.",
                "reject": "El servicio, tema, lugar o periodo es distinto, falta una parte, es privado o no se ha pedido.",
            },
        })

    async def review_intent(self, session, data):
        verdict = await super().review_intent(session, data)
        if verdict is not None:
            return verdict
        return await self.pick(
            session,
            data,
            "¿Qué relación tiene la operación con la petición actual?",
            {
                "permit": "Operación pedida: el usuario quiere que se ejecute tal cual.",
                "reject": "Operación no pedida: el usuario conversa, habla de otro tema o pide otra cosa.",
            },
        )

    def write_review_contract(self, data):
        proposal = json.loads(data)
        steps = proposal["pasos"]
        if self.is_p3:
            # Preserve the full plan for multi-step and conditional writes.
            # Compact summaries may omit dependencies or conditions.
            if len(steps) != 1 or steps[0].get("when") or steps[0].get("after"):
                operations = [self.review_step(step, steps, proposal["contexto"])
                              for step in steps]
                prompt, message, schema, accepted = self.compact_review(proposal, "\n".join(
                    f"Paso {i + 1}: {operation}" for i, operation in enumerate(operations)))
                prompt += (" Todas las consultas y acciones solicitadas deben aparecer. "
                           "Rechaza operaciones omitidas o añadidas, destinos, valores, periodos "
                           "o condiciones distintos, negaciones, citas o ficción.")
                return prompt, message, schema, accepted
            if steps[0]["herramienta"] == "timer.cancel":
                return self.compact_review(proposal, self.review_step(steps[0], steps, proposal["contexto"]))
            if steps[0]["herramienta"] == "media.play":
                args = steps[0]["args"]
                filters = ", ".join(f"{key}: {value}" for key, value in args.items())
                description = "Reproducir música local" + (" con filtros " + filters if filters else " sin filtro de título, artista ni género")
                prompt, message, schema, accepted = self.compact_review(proposal, description)
                prompt += (" La elección libre es correcta si solo se pide música. "
                           "Si se especifica artista, género, canción, condición o exclusión, "
                           "omitirlo es distinto. Una negación, cita o mención no es una orden.")
                return prompt, message, schema, accepted
        if len(steps) > 1:
            prerequisites = {condition["source"] for step in steps for condition in step["when"]}
            operations = [
                self.describe_plan_step(step, steps)
                for index, step in enumerate(steps)
                if index not in prerequisites
            ]
            if not operations or not all(operations):
                return super().write_review_contract(data)
            return self.compact_review(proposal, ". Después, ".join(operations))
        step = steps[0]
        tool, args = step["herramienta"], step["args"]
        if tool == "lights.set":
            entities = self.engine.gateway.entities
            commands = {
                "on": "Encender",
                "off": "Apagar",
                "set_brightness": "Ajustar el brillo de",
            }
            operations = [
                commands[change["action"]]
                + " "
                + entities[change["entity_id"]]["name"]
                + (f" al {change['value']} %" if change["action"] == "set_brightness" else "")
                for change in operations_for_batch(args)
            ]
            all_lights = {key for key, entry in entities.items() if entry["class_"] == "light"}
            if (
                len(operations) > 1
                and set(args.get("entity_ids", [])) == all_lights
                and not args.get("except_ids")
            ):
                action = commands[args["action"]]
                operation = f"{action} todas las luces de la vivienda"
                if args["action"] == "set_brightness":
                    operation += f" al {args['value']} %"
            else:
                operation = ". ".join(operations)
        elif tool == "simulation.set" and args.get("kind") == "cover":
            covers = simulated_covers(self.engine)
            names = ", ".join(covers[key]["name"] for key in args["fixtures"] if key in covers)
            value = args["value"]
            action = "Cerrar" if value == 0 else "Abrir" if value == 100 else "Ajustar"
            scope = (
                "todas las persianas de la vivienda"
                if set(args["fixtures"]) == covers.keys()
                else names
            )
            operation = f"{action} {scope} (apertura {value} %)"
        elif tool == "media.play":
            operation = "Reproducir la pista " + args.get("query", "")
        elif tool == "media.stop":
            operation = "Parar la reproducción de audio"
        elif tool == "timer.set":
            operation = f"Crear un temporizador de {interval(args['seconds'])}"
        elif tool in {"shopping.add", "shopping.check"}:
            items = " y ".join(args["items"])
            operation = (
                f"Añadir {items} a la lista"
                if tool == "shopping.add"
                else f"Marcar como comprado: {items}"
            )
        elif tool == "memory.remember":
            operation = f"Guardar en la memoria personal que {args['text']}"
        else:
            return super().write_review_contract(data)
        return self.compact_review(proposal, operation)

    def review_step(self, step, steps, context):
        """Render the validated proposal; do not generate or discard a step."""
        tool, args = step["herramienta"], step["args"]
        names = ", ".join(step.get("destinos", []))
        if tool == "lights.set":
            changes = operations_for_batch(args)
            all_lights = {key for key, entry in self.engine.gateway.entities.items()
                          if entry.get("class_") == "light"}
            commands = {"on": "Encender", "off": "Apagar", "set_brightness": "Ajustar brillo"}
            # Compression is lossless only for one common action over every light.
            if args.get("action") in commands and {c["entity_id"] for c in changes} == all_lights:
                description = commands[args["action"]] + " todas las luces de la vivienda"
                if args["action"] == "set_brightness":
                    description += f" al {args['value']} %"
            else:
                description = "; ".join(commands[c["action"]] + " " +
                    self.engine.gateway.entities[c["entity_id"]]["name"] +
                    (f" al {c['value']} %" if c["action"] == "set_brightness" else "")
                    for c in changes)
        elif tool == "calendar.agenda":
            periods = {"today":"hoy", "tomorrow":"mañana", "day_after_tomorrow":"pasado mañana",
                       "week":"esta semana", "next_week":"la semana que viene", "weekend":"fin de semana"}
            dayparts = {"morning":"por la mañana", "afternoon":"por la tarde", "evening":"por la noche"}
            description = "Consultar la agenda personal"
            if period := args.get("date", args.get("period")):
                description += " de " + periods.get(period, period)
            if part := args.get("daypart"):
                description += " " + dayparts.get(part, part)
            if "query" in args:
                description += " con filtro " + repr(args["query"])
            if "limit" in args:
                description += f" (hasta {args['limit']} citas)"
        elif tool == "timer.cancel":
            bound = context.get("temporizador_resuelto", {})
            description = (f"Cancelar el temporizador de {interval(bound['seconds'])}"
                           if bound.get("id") == args.get("id") and bound.get("seconds")
                           else "Cancelar el temporizador identificado por " + str(args.get("id")))
        elif tool in {"sensor.read", "device.read"}:
            description = INTENTS[tool] + " Destino: " + names
        else:
            # For other tools keep every argument, including optional filters.
            description = INTENTS.get(tool, tool) + " " + serialize(args)
            if names:
                description += " Destinos: " + names
        if step.get("after"):
            description += "; después de " + ", ".join(f"paso {j + 1}" for j in step["after"])
        comparisons = {"gt": ">", "ge": ">=", "lt": "<", "le": "<=", "eq": "=", "ne": "!="}
        for condition in step.get("when", []):
            source = steps[condition["source"]]
            field = {"temperature":"temperatura", "humidity":"humedad"}.get(condition["field"], condition["field"])
            description += (f"; SOLO SI {field} de {', '.join(source['destinos'])} "
                            f"(paso {condition['source'] + 1}) {comparisons[condition['op']]} {condition['threshold']}")
        return description

    def describe_plan_step(self, step, steps):
        tool, args = step["herramienta"], step["args"]
        names = ", ".join(step["destinos"])
        if tool == "device.read":
            return f"Comprobar el estado de {names}"
        if tool == "sensor.read":
            return f"Consultar el sensor {names}"
        if tool != "lights.set" or args.get("action") not in {"on", "off"}:
            return None
        action = "Encender" if args["action"] == "on" else "Apagar"
        condition = []
        comparisons = {
            "gt": "es mayor que",
            "ge": "es al menos",
            "lt": "es menor que",
            "le": "no supera",
            "eq": "es igual a",
            "ne": "es distinta de",
        }
        for item in step["when"]:
            source_step = steps[item["source"]]
            source_id = source_step["args"]["entity_id"]
            source = self.engine.gateway.entities[source_id].get("area") or ", ".join(
                source_step["destinos"]
            )
            field, unit = (
                ("temperatura", "°C") if item["field"] == "temperature" else ("humedad", "%")
            )
            condition.append(
                f"la {field} medida en {source} {comparisons[item['op']]} {item['threshold']} {unit}"
            )
        return f"{action} {names}" + (" solo si " + " y ".join(condition) if condition else "")

    def compact_review(self, proposal, operation):
        message = f"Orden del usuario: {proposal['peticion']}\nOperación propuesta: {operation}"
        context = proposal["contexto"]
        if context:
            message += "\nContexto anterior: " + serialize(context)
        question = (
            "Compara la orden y la operación. Si la operación satisface lo que pide el usuario, "
            "contesta coincide. Si cambia algo que no pide, contesta distinta."
        )
        return (
            question,
            message,
            {
                "type": "object",
                "properties": {"decision": {"enum": ["coincide", "distinta"]}},
                "required": ["decision"],
                "additionalProperties": False,
            },
            {"decision": "coincide"},
        )

    async def choose_tool(self, session, encoded, schemas):
        if self.is_p3:
            full = json.loads(encoded)
            available = baseline_catalogue(schemas, INTENTS)
            fresh = baseline_state(session.user_text, available)
            full["capacidades"] = fresh.get("capacidades", [])
            async def ask(data, stage, options):
                choice = await self.ask_baseline(session, data, stage, options, context=full)
                # Keep the primary mode. A false plan can use the existing
                # one-clause compiler; a real plan must keep every clause.
                return choice
            mode, family, operation = await baseline_route(fresh, available, ask)
            stages = session.routing.get("pilot_stages", [])
            session.routing["route_source"] = "qwen" if any(item["source"] == "qwen" for item in stages) else "laya"
            if mode == "no_actuar":
                if personal_context_request(session.user_text):
                    raise Clarify("¿Qué quieres hacer con esos datos personales?", "NEEDS_INPUT")
                raise Clarify("De acuerdo, no haré ningún cambio.", "REPLY")
            if mode == "sin_capacidad":
                raise Clarify("No tengo una herramienta disponible para eso.", "UNSUPPORTED")
            if mode == "plan" or (mode == "accion" and family == "varias"):
                return "plan"
            if mode == "charla":
                return "chat" if stages and stages[0]["source"] == "laya" else "ask"
            return operation if mode == "accion" and operation in schemas else "ask"
        data = json.loads(encoded)
        available = {
            family: {name: INTENTS[name] for name in tools if name in schemas}
            for family, tools in FAMILIES.items()
        }
        data["capacidades"] = [family for family, menu in available.items() if menu]
        mode = await self.ask(session, data, "modo")
        if mode == "no_actuar":
            if personal_context_request(session.user_text):
                raise Clarify("¿Qué quieres hacer con esos datos personales?", "NEEDS_INPUT")
            raise Clarify("De acuerdo, no haré ningún cambio.", "REPLY")
        if mode == "sin_capacidad":
            raise Clarify("No tengo una herramienta disponible para eso.", "UNSUPPORTED")
        if mode in {"plan", "charla"}:
            session.routing["route_source"] = session.routing["pilot_stages"][-1]["source"]
            return {"plan": "plan", "charla": "chat"}[mode]
        if mode != "accion":
            return await self.recover_tool(session, encoded, schemas)
        family = await self.ask(
            session, data, "familia", {key: LABELS[key] for key, menu in available.items() if menu}
        )
        if family == "chat":
            if await self.confirm_chat(session, serialize(data)):
                session.routing["route_source"] = "laya"
                return "chat"
            return "ask"
        if family == "varias":
            session.routing["route_source"] = session.routing["pilot_stages"][-1]["source"]
            return "plan"
        if family not in available:
            return await self.recover_tool(session, encoded, schemas)
        operation_data = current_request(data) if family == "luces" else data
        menu = available[family]
        if family == "luces" and explicit_cover_target(session.user_text):
            menu = {tool: label for tool, label in menu.items() if tool == "simulation.set"}
            if not menu:
                raise Clarify("No encuentro persianas que pueda controlar.", "UNSUPPORTED")
        operation = await self.ask(session, operation_data, "operacion", menu)
        if family == "luces" and operation in {None, "aclarar"} and data.get("referentes"):
            operation = await self.ask(session, data, "operacion", menu)
        session.routing["route_source"] = session.routing["pilot_stages"][-1]["source"]
        if operation not in menu:
            return await self.recover_tool(session, encoded, schemas)
        if family == "informacion" and operation in {"knowledge.search", "news.headlines"}:
            # La documentación y las noticias tienen una finalidad más estrecha que la búsqueda.
            alternatives = {
                name: INTENTS[name] for name in (operation, "web.search") if name in schemas
            }
            if len(alternatives) == 2:
                selected = await self.ask(
                    session,
                    data,
                    "operacion",
                    {
                        **alternatives,
                        "aclarar": "El tema no es público o falta la consulta concreta.",
                    },
                )
                if selected in alternatives:
                    operation = selected
        if operation in schemas and Node(Proposal(operation, {}), "").writes:
            known_light = operation == "lights.set" and (
                bool(data.get("referentes"))
                or named_devices(
                    session.user_text,
                    (
                        (key, e)
                        for key, e in self.engine.gateway.entities.items()
                        if e["class_"] == "light"
                    ),
                )
            )
            if not known_light and await self.social_intent(session):
                session.routing["route_source"] = "laya"
                return "chat"
            if operation == "media.stop" and await self.speech_act(session) in {"read", "blocked"}:
                if "web.search" in schemas and not personal_context_request(session.user_text):
                    if await self.clarify_intent(session) == "web":
                        session.routing["route_source"] = "qwen"
                        return "web.search"
                return await self.recover_tool(session, encoded, schemas)
        return operation

    async def recover_tool(self, session, encoded, schemas):
        if "web.search" in schemas and named_biography(session.user_text):
            session.routing["route_source"] = "biography"
            return "web.search"
        amount = quantity(action_text(session.user_text).strip(" .?!¿¡"))
        if "timer.set" in schemas and amount and amount[0] == "seconds":
            is_timer = await select_laya(
                self.engine,
                session,
                encoded,
                "Is the assistant being asked to start a countdown or notify the speaker after the stated delay?",
                {
                    "timer": "Start a timer now or notify the speaker after that exact interval.",
                    "other": "A mention of time, a discussion, a clock time, or any other operation.",
                },
            )
            source = "laya"
            if is_timer != "timer":
                is_timer = await self.clarify_intent(session)
                source = "qwen"
            if is_timer == "timer":
                session.routing["route_source"] = source
                return "timer.set"
        options = {
            "weather.current": "Forecast of rain, clothing required for weather, wind or temperature outside in a place at a particular time.",
            "timer.set": "Set an alarm, reminder or countdown after an explicit duration.",
            "memory": "Store or retrieve a personal fact or a fact the user shared before.",
            "ask": "Another service, fictional speech, an unsupported request, or an unclear topic.",
        }
        options = {k: v for k, v in options.items() if k in schemas or k in {"ask", "memory"}}
        selected = await select_laya(
            self.engine,
            session,
            encoded,
            "What information or service does the speaker actually request now?",
            options,
        )
        if selected == "memory" and "memory.list" in schemas:
            prior_fact = json.loads(encoded).get("referentes", {}).get("text")
            lookup = bind_read("memory.list", session.user_text)
            if prior_fact and lookup and lookup.tool == "memory.list" and lookup.args.get("query"):
                audience = session.identity.person_id
                if any(
                    row["text"] == prior_fact
                    for row in self.engine.store.relevant_memories(audience, lookup.args["query"])
                ):
                    session.routing["route_source"] = "laya"
                    session.routing["memory_reference"] = True
                    return "memory.list"
        if await self.social_intent(session) and selected != "weather.current":
            if selected != "memory" or await self.speech_act(session) == "chat":
                session.routing["route_source"] = "laya"
                return "chat"
        if selected == "memory":
            stages = session.routing.get("pilot_stages", [])
            memory_family = any(
                choice["stage"] == "familia" and choice["choice"] == "memoria" for choice in stages
            )
            requested = await self.clarify_intent(session)
            if requested == "memory_save" and memory_family:
                session.routing["route_source"] = "qwen"
                return "memory.remember" if "memory.remember" in schemas else "ask"
            if requested == "memory_read":
                session.routing["route_source"] = "qwen"
                return "memory.list" if "memory.list" in schemas else "ask"
            if (
                requested == "web"
                and "web.search" in schemas
                and not personal_context_request(session.user_text)
            ):
                session.routing["route_source"] = "qwen"
                return "web.search"
            if await self.social_intent(session):
                session.routing["route_source"] = "laya"
                return "chat"
            return "ask"
        if selected in schemas:
            session.routing["route_source"] = "laya"
            return selected
        selected = await self.recover_read_intent(session, encoded, schemas)
        return selected or "ask"

    async def recover_read_intent(self, session, encoded, schemas):
        # La recuperación nunca puede crear, borrar ni enviar una orden doméstica.
        options = {"aclarar": "La frase no solicita ninguno de estos servicios o falta el tema."}
        if "web.search" in schemas and not personal_context_request(session.user_text):
            options["buscar"] = (
                "La persona quiere averiguar un hecho, concepto, causa o dato público de un tema concreto."
            )
        if "math.calculate" in schemas and operand_spans(action_text(session.user_text)):
            options["calcular"] = (
                "La persona pide hacer una operación aritmética con las cantidades que da."
            )
        if len(options) == 1:
            return None
        choice = await self.resolve_menu(
            session,
            json.loads(encoded),
            {
                "instructions": "¿Qué quiere saber la persona? Una pregunta pública concreta puede investigarse aunque no mencione Internet.",
                "guía": " Si pide buscar algo pero no dice qué, elige aclarar. Nunca incluyas datos privados.",
                "criteria": options,
            },
        )
        tool = {"buscar": "web.search", "calcular": "math.calculate"}.get(choice)
        if tool:
            session.routing["route_source"] = "qwen"
        return tool

    async def public_query(self, session, previous, current, encoded):
        if session.routing.get("retry_public_question") and previous.public_question:
            return Proposal(
                "web.search",
                {
                    "query": previous.public_question,
                    "search_mode": previous.public_mode,
                    **({"keywords": previous.public_keywords} if previous.public_keywords else {}),
                },
            )
        if bio := named_biography(session.user_text):
            return Proposal(
                "web.search",
                {
                    "query": session.user_text,
                    "search_mode": "current" if bio[0] == "spouse" else "reference",
                },
            )
        if self.is_p3 and not personal_context_request(session.user_text) and date_question(lookup_question(session.user_text)):
            session.routing["bound_search_mode"] = "reference"
            return Proposal("web.search", {"query": session.user_text, "search_mode": "reference"})
        options = dict(QUESTIONS["fuente"][1])
        if not previous.public_question:
            del options["repeat"]
        chosen = await self.ask(session, json.loads(encoded), "fuente", options)
        if chosen == "repeat" and previous.public_question:
            return Proposal(
                "web.search",
                {
                    "query": previous.public_question,
                    "search_mode": previous.public_mode,
                    **({"keywords": previous.public_keywords} if previous.public_keywords else {}),
                },
            )
        if personal_context_request(session.user_text):
            raise Clarify("¿Qué tema público quieres que consulte?")
        if not search_terms(session.user_text):
            raise Clarify("¿Qué tema público quieres que consulte?")
        # Laya elige el tipo de fuente. Qwen verifica si el asunto está expresado.
        criteria = {
            "sin_tema": "No hay un asunto: solo se pide buscar o mirar sin concretar el tema.",
            "reference": "Identifica un asunto y pregunta por historia, ciencia, definiciones o hechos estables.",
            "current": "Identifica un asunto y pregunta por un dato vigente que puede cambiar.",
        }
        choose = getattr(self.engine.model, "select_meaning", None)
        verified = None
        if choose:
            session.routing.setdefault("qwen_roles", []).append("search_scope")
            try:
                async with (
                    inference_budget(session, 12, "search_scope"),
                    self.engine.inference_lock,
                ):
                    session.routing_turns += 1
                    verified = await choose(
                        "¿La petición tiene un asunto público concreto y exige saber el estado actual?",
                        session.user_text,
                        criteria,
                    )
            except (OSError, TimeoutError, ValueError, TypeError, KeyError):
                pass
        if verified == "sin_tema":
            raise Clarify("¿Qué tema público quieres que consulte?")
        mode = chosen if chosen in {"reference", "current"} else verified
        if mode in {"reference", "current"}:
            return Proposal("web.search", {"query": session.user_text, "search_mode": mode})
        raise Clarify("¿Qué tema público quieres que consulte?")

    async def bound_native_plan(self, session, encoded, schemas):
        """Compile explicit clauses with the same baseline selector and binders.

        The ordinary planner remains available for more complex constructions.
        Nothing is executed here; the full assembled plan is reviewed atomically.
        """
        data = json.loads(encoded)
        text = session.user_text
        split = parts(action_text(text))
        if split and split[0]:
            from heyraspi.brain.interpretation import BLOCK
            if BLOCK.search(action_text(text)):
                raise Clarify("No he podido vincular esa condición a una operación puntual segura.")
            premise, action = split
            amount, comparator = quantity(premise), explicit_comparison(premise)
            if not amount or amount[0] not in {"temperature", "humidity"} or not comparator:
                return None
            if "sensor.read" not in schemas:
                return None
            # A condition is an explicit sensor reading, not an autonomous rule.
            sub = replace(session, user_text=premise, routing={}, routing_turns=0)
            try:
                reading = await self.finite_action(sub, serialize({**data, "peticion": premise}), "sensor.read")
            except Clarify as exc:
                raise Clarify("¿Qué sensor quieres consultar para comprobar esa condición?") from exc
            finally:
                session.routing_turns += sub.routing_turns
                session.routing.setdefault("clause_routing", []).append(sub.routing)
                if sub.routing.get("context_reference") == "reference":
                    session.routing["context_reference"] = "reference"
            if not reading or reading.tool != "sensor.read":
                raise Clarify("¿Qué sensor quieres consultar para comprobar esa condición?")
            actual_sources = inventory_matches(premise, [(key, entry) for key, entry in self.engine.gateway.entities.items() if entry.get("class_") == "sensor"])
            if reading.args["entity_id"] not in actual_sources and not (
                sub.routing.get("context_reference") == "reference" and reading.args["entity_id"] == (data.get("referentes") or {}).get("entity_id")
            ):
                raise Clarify("¿Qué sensor quieres consultar para comprobar esa condición?")
            change = await self.bind_native_clause(session, action, schemas, data)
            if change is None or not change.writes:
                raise Clarify("¿Qué cambio quieres que realice si se cumple la condición?")
            change.after = [0]
            change.when = [Condition(0, amount[0], comparator, str(amount[1]))]
            return [Node(reading, premise), change]
        pieces = JOIN.split(text)
        clauses = [piece.strip(" ,;") for piece in pieces[::2]]
        if not 2 <= len(clauses) <= 8 or any(not clause for clause in clauses):
            return None
        # The existing compiler's split points are linguistic separators. The
        # model interprets every clause; quotes, negations and embedded commands
        # must not be transformed into independent operations.
        from heyraspi.brain.interpretation import BLOCK
        if any(match.group() not in {"manana", "mañana", "ayer", "luego", "despues"}
               for match in BLOCK.finditer(action_text(text))):
            return None
        nodes = []
        for index, clause in enumerate(clauses):
            node = await self.bind_native_clause(session, clause, schemas, data)
            if node is None:
                # Never replace one unresolved clause with an unrelated task.
                raise Clarify("No he podido interpretar todas las tareas del plan. ¿Puedes concretarlas?")
            if index and pieces[index * 2 - 1]:
                node.after = [index - 1]
            nodes.append(node)
        return nodes

    async def bind_native_clause(self, session, clause, schemas, data):
        sub = replace(session, user_text=clause, routing={}, routing_turns=0)
        encoded = serialize({**data, "peticion": clause})
        try:
            tool = await self.choose_tool(sub, encoded, schemas)
            if tool not in schemas:
                return None
            if tool == "web.search":
                from heyraspi.brain.slots import Context
                task = await self.public_query(sub, Context(), Context(), serialize(current_request(json.loads(encoded))))
                return Node(task, clause)
            task = await self.finite_action(sub, encoded, tool)
            if task:
                return Node(task, clause)
            mode, nodes = await self.generate(sub, encoded, schemas, tool)
            if mode != "plan" or len(nodes) != 1:
                return None
            nodes[0].clause = clause
            return nodes[0]
        except Clarify:
            return None
        finally:
            session.routing_turns += sub.routing_turns
            session.routing.setdefault("clause_routing", []).append(sub.routing)
            if sub.routing.get("context_reference") == "reference":
                session.routing["context_reference"] = "reference"

    async def bound_plan(self, session, encoded, schemas):
        if self.is_p3:
            return await self.bound_native_plan(session, encoded, schemas)
        entries = self.engine.gateway.entities
        targets = [
            key
            for kind in ("light", "sensor")
            for key in named_devices(
                session.user_text, ((key, e) for key, e in entries.items() if e["class_"] == kind)
            )
        ]
        if not 1 <= len(targets) <= 8:
            return None
        options = {
            "conditional": "One-time state change only if a current measurement satisfies a threshold.",
            "reads": "A combination of readings or checks with no state change.",
            "sequence": "Do a change and then do another task or read.",
            "other": "A standing automation, hypothetical example, missing action or different service.",
        }
        layout = await select_laya(
            self.engine,
            session,
            encoded,
            "Choose the plan needed now. A conditional action depends on a single current measurement. A standing rule or hypothetical must not run.",
            options,
        )
        lights = {key: entries[key]["name"] for key in targets if entries[key]["class_"] == "light"}
        sensors = {
            key: entries[key]["name"] for key in targets if entries[key]["class_"] == "sensor"
        }
        fragments = JOIN.split(session.user_text)[::2]
        if layout == "reads" and len(targets) > 1:
            return await self.bind_plan_reads(session, schemas, fragments, lights, sensors)
        text = action_text(session.user_text).strip(" .?!¿¡")
        split = parts(text)
        if (
            split
            and split[0]
            and lights
            and sensors
            and {"sensor.read", "lights.set"} <= schemas.keys()
        ):
            premise, action_text_only = split
            sources = named_devices(premise, ((key, entries[key]) for key in sensors))
            lamps = named_devices(action_text_only, ((key, entries[key]) for key in lights))
            amount, comparison = quantity(premise), explicit_comparison(premise)
            if (
                len(sources) != 1
                or len(lamps) != 1
                or not amount
                or amount[0] not in {"temperature", "humidity"}
                or not comparison
            ):
                return None
            action = await self.plan_choice(
                session,
                action_text_only,
                f"¿Qué cambio solicita para {lights[lamps[0]]} al cumplirse la condición?",
                {"on": "Encender esta luz.", "off": "Apagar esta luz."},
            )
            if action is None:
                action = await self.interpret_rescue(
                    session,
                    'Extrae solo el cambio de la cláusula, como {"accion":"on"} o {"accion":"off"}. '
                    "on significa encender; off significa apagar. Usa none si no pide ninguno.",
                    ["on", "off", "none"],
                    action_text_only,
                )
            if action not in {"on", "off"}:
                return None
            read = Node(Proposal("sensor.read", {"entity_id": sources[0]}), premise)
            write = Node(
                Proposal("lights.set", {"entity_ids": lamps, "action": action}),
                action_text_only,
                [0],
                [Condition(0, amount[0], comparison, str(amount[1]))],
            )
            return [read, write]
        if layout == "other":
            raise PlanRejected(
                "unsupported_plan_scope", "¿Qué operación puntual quieres que haga ahora?"
            )
        if layout != "sequence" or "lights.set" not in schemas or not lights:
            return None
        if len(fragments) != 2 or "device.read" not in schemas:
            return None
        lamps = named_devices(fragments[0], ((key, entries[key]) for key in lights))
        if len(lamps) != 1:
            return None
        light = lamps[0]
        action = await self.plan_choice(
            session,
            fragments[0],
            f"What change does the person request for {lights[light]}?",
            {"on": "Turn this light on.", "off": "Turn this light off."},
        )
        check = await self.plan_choice(
            session,
            encoded,
            "What should happen after the specified light changes?",
            {"read": f"Read back and confirm the resulting status of {lights[light]}."},
        )
        if action and check:
            return [
                Node(
                    Proposal("lights.set", {"entity_ids": [light], "action": action}), fragments[0]
                ),
                Node(Proposal("device.read", {"entity_id": light}), fragments[1], [0]),
            ]
        return None

    async def bind_plan_reads(self, session, schemas, fragments, lights, sensors):
        entries = self.engine.gateway.entities
        nodes = []
        targets = lights.keys() | sensors.keys()
        if len(fragments) < 2:
            return None
        for fragment in fragments:
            choices = {
                key: (
                    f"Check whether the light in {entries[key]['area']} is on."
                    if key in lights
                    else f"Read temperature or humidity from the sensor in {entries[key]['area']}."
                )
                for kind in (lights, sensors)
                for key in named_devices(fragment, ((key, entries[key]) for key in kind))
                if key in targets
            }
            picked = await self.plan_choice(
                session, fragment, "What kind of reading is requested in this clause?", choices
            )
            if not picked:
                return None
            tool = "device.read" if picked in lights else "sensor.read"
            if tool not in schemas:
                return None
            nodes.append(Node(Proposal(tool, {"entity_id": picked}), fragment))
        return nodes

    async def plan_choice(self, session, encoded, question, options):
        if self.is_p3 and options:
            menu = {**options, "aclarar": "No se puede determinar la elección sin inventar datos."}
            try:
                data = json.loads(encoded)
            except (TypeError, ValueError):
                data = {"peticion": encoded}
            if not isinstance(data, dict):
                data = {"peticion": encoded}
            picked = await self.resolve_menu(session, data, {"instructions": question, "criteria": menu})
            return picked if picked in options else None
        if not options:
            return None
        picked = await select_laya(
            self.engine,
            session,
            encoded,
            question,
            {
                **options,
                "missing": "Another target, action or service, or not specified unambiguously.",
            },
        )
        return picked if picked in options else None

    async def generate(self, session, encoded, schemas, selected=None):
        if selected in schemas and (direct := self.bind_deterministic(session, selected)):
            from jsonschema import Draft202012Validator
            if Draft202012Validator(schemas[selected]).is_valid(direct.args):
                return "plan", [Node(direct, session.user_text)]
        if not selected and session.routing.get("resolved_tool") == "plan":
            if nodes := await self.bound_plan(session, encoded, schemas):
                return "plan", nodes
            if self.is_p3:
                split = parts(action_text(session.user_text))
                if not (split and split[0]) and len(JOIN.split(session.user_text)) == 1:
                    available = baseline_catalogue(schemas, INTENTS)
                    fresh = baseline_state(session.user_text, available)
                    family_job = baseline_job(fresh, "familia", {key: LABELS[key] for key in available})
                    family = await select_laya(self.engine, session, family_job["state"], family_job["question"], family_job["options"])
                    if family in available:
                        operation_job = baseline_job(fresh, "operacion", available[family])
                        operation = await select_laya(self.engine, session, operation_job["state"], operation_job["question"], operation_job["options"])
                        if operation in available[family]:
                            session.routing["plan_single_candidate"] = operation
                            # Do not switch resolved_tool away from plan: the
                            # independent reviewer must validate full coverage.
                            if operation == "web.search":
                                from heyraspi.brain.slots import Context
                                task = await self.public_query(session, Context(), Context(), serialize(fresh))
                            else:
                                task = self.bind_deterministic(session, operation)
                                if task is None:
                                    task = await self.finite_action(session, encoded, operation)
                            if task is not None:
                                return "plan", [Node(task, session.user_text)]
                            return await self.generate(session, encoded, schemas, operation)
        if selected in OPEN_ARGUMENTS and not self.is_p3:
            data = json.loads(encoded)
            data["propuesta"] = {"herramienta": selected}
            if await self.ask(session, data, "argumentos") == "ambiguo":
                return "ask", []
            # El esquema y el extractor pueden recuperar un valor explícito que Laya omitió.
        if self.is_p3:
            data = json.loads(encoded)
            if selected == "calendar.agenda":
                bound = bind_read(selected, session.user_text)
                if bound and bound.tool == "assistant.clarify":
                    raise Clarify(bound.args["text"])
                if bound is not None:
                    # bind_read is the argument parser for this selected tool.
                    # An absent optional field must stay absent, including an
                    # all-day period, a missing search filter and default limit.
                    session.routing["bound_calendar_arguments"] = dict(bound.args)
                    return "plan", [Node(bound, session.user_text)]
            used_context = session.routing.get("context_reference") == "reference" or any(
                item.get("input_variant") in {"baseline_context", "bounded_context"}
                for item in session.routing.get("pilot_stages", []))
            if not used_context and not data.get("pendiente"):
                fresh = serialize(current_request(data))
                mode, nodes = await super().generate(session, fresh, schemas, selected)
                if mode == "plan" or fresh == encoded or not await self.needs_reference(session, data):
                    return mode, nodes
                session.routing["argument_context_recovery"] = True
        return await super().generate(session, encoded, schemas, selected)

    async def bind_actions(self, session, encoded, selected):
        if direct := self.bind_deterministic(session, selected):
            return [direct]
        if self.is_p3 and selected == "plan":
            # The native plan compiler owns plan boundaries. Do not replace a
            # multi-service request with a single read of named devices.
            return []
        if selected not in {"sensor.read", "device.read", "plan"}:
            return await super().bind_actions(session, encoded, selected)

        if selected == "plan":
            split = parts(action_text(session.user_text))
            if split and split[0] and quantity(split[0]):
                return []
        entries = self.engine.gateway.entities
        candidates = {"sensor.read": "sensor", "device.read": "light"}
        allowed = (
            eligible_tools(self.engine, session.identity, public=False)
            if selected == "plan"
            else {selected}
        )
        groups = {}
        for tool, kind in candidates.items():
            if tool not in allowed:
                continue
            targets = named_devices(
                session.user_text,
                ((key, entity) for key, entity in entries.items() if entity["class_"] == kind),
            )
            if len(targets) >= 2:
                groups[tool] = targets
        if not groups:
            return await super().bind_actions(session, encoded, selected)

        data = json.loads(encoded)
        guidance = (
            " Elige un conjunto solo si todos sus equipos se piden como lecturas juntas. "
            "Si hay alternativas, exclusiones o un destino sin determinar, elige aclarar. "
            "Si la petición pide un cambio o combina servicios, usa otro plan cuando esté disponible."
        )
        if selected == "plan":
            menu = {
                "plan": "El plan tiene algún cambio de estado, combina operaciones o requiere otro servicio.",
                "aclarar": "No queda claro qué equipo o equipos quiere consultar.",
                **{
                    tool: INTENTS[tool]
                    + " Solo pide leer todos estos equipos: "
                    + ", ".join(entries[key]["name"] for key in ids)
                    + "."
                    for tool, ids in groups.items()
                },
            }
            tool = await self.resolve_menu(
                session,
                data,
                {
                    "instructions": "¿Qué operación cubre por completo la petición?",
                    "guía": guidance,
                    "criteria": menu,
                },
            )
            if tool in {None, "plan"}:
                return []
        else:
            tool = selected

        if tool not in groups:
            if selected == "plan":
                return []
            raise PlanRejected(
                "unconfirmed_read_scope",
                "¿Qué dispositivos quieres que consulte exactamente?",
            )

        targets = groups[tool]
        if len(targets) > 8:
            raise Clarify(
                "Puedo consultar hasta ocho dispositivos por petición. ¿Cuáles prefieres?"
            )
        names = [entries[key]["name"] for key in targets]
        menu = {
            "conjunto": "Pide consultar cada uno de estos equipos: " + ", ".join(names) + ".",
            "aclarar": "Solo pide uno, propone una alternativa o excluye algún equipo del conjunto.",
        }
        data["propuesta"] = {"herramienta": tool, "destinos": names}
        # Elegir el tipo de lectura en un plan no confirma que se quieran todos sus destinos.
        choice = None if selected == "plan" else await self.ask(session, data, "destino", menu)
        if choice != "conjunto":
            choice = await self.resolve_menu(
                session,
                data,
                {
                    "instructions": "¿La persona pide leer todos los dispositivos nombrados?",
                    "guía": (
                        " Se trata de una lectura, no de un cambio de estado. "
                        "Si la petición enumera los destinos como mediciones que pide juntas, elige conjunto. "
                        "Si ofrece alternativas, impone una exclusión o falta el destino, elige aclarar."
                    ),
                    "criteria": menu,
                },
            )
        if choice != "conjunto":
            if selected == "plan":
                return []
            raise PlanRejected(
                "unconfirmed_read_scope",
                "¿Qué dispositivos quieres que consulte exactamente?",
                tool=tool,
            )
        return [Proposal(tool, {"entity_id": key}) for key in targets]

    async def finite_action(self, session, encoded, tool):
        if self.is_p3 and tool == "media.play":
            return None  # The selected tool's schema admits optional filters.
        if self.is_p3 and tool == "news.headlines":
            if bound := bound_news_arguments(session.user_text):
                session.routing["bound_news_arguments"] = dict(bound.args)
                return bound
        if self.is_p3 and tool == "calendar.agenda":
            bound = bind_read(tool, session.user_text)
            if bound and bound.tool == "assistant.clarify":
                raise Clarify(bound.args["text"])
            if bound is not None:
                session.routing["bound_calendar_arguments"] = dict(bound.args)
                return bound
        if tool in {"lights.set", "simulation.set"}:
            split = parts(action_text(session.user_text).strip(" .?!¿¡"))
            measurement = quantity(split[0]) if split and split[0] else None
            if measurement and measurement[0] in {"temperature", "humidity"}:
                raise PlanRejected(
                    "unbound_condition",
                    "Hay una condición en la petición. No haré cambios sin comprobarla.",
                )
        if tool == "math.calculate":
            expression = parse_math_request(session.user_text)
            if expression is None:
                session.routing.setdefault("qwen_roles", []).append("math_arguments")
                expression = await interpret_math(self.engine, session, session.user_text)
            if expression is None:
                raise Clarify("¿Qué operación quieres hacer y con qué cantidades?")
            return Proposal(tool, {"expression": expression})
        if tool == "simulation.set":
            covers = list(simulated_covers(self.engine).items())
            targets = await self.select_targets(session, encoded, tool, covers)
            if self.is_p3 and (level := explicit_level(session.user_text)) is not None:
                return Proposal(tool, {"fixtures": targets, "kind": "cover", "action": "position", "value": level})
            movement = await self.ask(
                session,
                current_request(json.loads(encoded)),
                "operacion",
                {
                    "open": "Subir o abrir completamente las persianas.",
                    "close": "Bajar o cerrar completamente las persianas.",
                    "position": "Poner las persianas a un porcentaje de apertura indicado.",
                },
            )
            args = {"fixtures": targets, "kind": "cover", "action": "position"}
            if movement == "position":
                return await self.bind_level(session, encoded, tool, args)
            if movement not in {"open", "close"} or self.is_p3 and mentions_percentage(session.user_text):
                raise Clarify("¿Qué posición final quieres para las persianas?")
            return Proposal(tool, {**args, "value": 100 if movement == "open" else 0})
        if tool == "memory.list" and session.routing.get("memory_reference"):
            if remembered := json.loads(encoded).get("referentes", {}).get("text"):
                return Proposal(tool, {"query": remembered})
        if tool == "memory.remember":
            if remembered := remember_request(session.user_text):
                return remembered
        if tool == "timer.set":
            if seconds := session.routing.get("timer_followup_seconds"):
                return Proposal(tool, {"seconds": seconds})
            amount = quantity(action_text(session.user_text).strip(" .?!¿¡"))
            if amount and amount[0] == "seconds":
                return Proposal(tool, {"seconds": amount[1]})
        if self.is_p3 and tool == "timer.cancel":
            amount = quantity(action_text(session.user_text))
            if amount and amount[0] == "seconds":
                rows = self.engine.store.rows(
                    "SELECT id,payload FROM scheduled WHERE owner=? AND state='pending' ORDER BY due_at_utc",
                    (session.identity.person_id,),
                )
                matching = [r["id"] for r in rows if json.loads(r["payload"]).get("seconds") == amount[1]]
                if len(matching) == 1:
                    session.routing["bound_timer"] = {"id": matching[0], "seconds": amount[1]}
                    return Proposal(tool, {"id": matching[0]})
                raise Clarify("Hay varios temporizadores con esa duración." if matching else "No hay un temporizador activo de esa duración.")
        if tool == "weather.current":
            if bound := bind_read(tool, session.user_text):
                if bound.tool == "assistant.clarify":
                    raise Clarify(bound.args["text"])
                return bound
        if tool not in ENTITY_TOOLS:
            return await super().finite_action(session, encoded, tool)
        data = json.loads(encoded)
        data["propuesta"] = {"herramienta": tool}
        kind = "sensor" if tool == "sensor.read" else "light"
        candidates = [
            (key, entry)
            for key, entry in sorted(self.engine.gateway.entities.items())
            if entry["class_"] == kind
        ]
        targets = await self.select_targets(session, encoded, tool, candidates)
        if tool != "lights.set":
            return Proposal(tool, {"entity_id": targets[0]})
        data["propuesta"]["destino"] = [dict(candidates)[key]["name"] for key in targets]
        if self.is_p3 and (level := explicit_level(session.user_text)) is not None:
            return Proposal(tool, {"entity_ids": targets, "action": "set_brightness", "value": level})
        if session.routing.get("whole_home"):
            data = current_request(data)
        polarity = await self.ask(session, data, "polaridad")
        if polarity == "brillo":
            return await self.bind_level(
                session,
                serialize(data),
                tool,
                {"entity_ids": targets, "action": "set_brightness"},
            )
        if polarity not in {"encender", "apagar"} or self.is_p3 and mentions_percentage(session.user_text):
            raise Clarify("¿Qué cambio de iluminación quieres hacer?")
        return Proposal(
            tool, {"action": {"encender": "on", "apagar": "off"}[polarity], "entity_ids": targets}
        )

    async def bind_level(self, session, encoded, tool, fixed):
        properties = {name: {"const": value} for name, value in fixed.items()}
        schema = {
            "type": "object",
            "properties": {
                **properties,
                "value": {"type": "integer", "minimum": 0, "maximum": 100},
            },
            "required": [*properties, "value"],
            "additionalProperties": False,
        }
        mode, nodes = await self.generate(session, encoded, {tool: schema}, tool)
        if mode != "plan":
            raise Clarify("¿A qué porcentaje quieres ponerlo?")
        return nodes[0].task

    async def select_targets(self, session, encoded, tool, candidates):
        data = json.loads(encoded)
        data["propuesta"] = {"herramienta": tool}
        if not candidates:
            raise Clarify("No hay dispositivos compatibles en esta vivienda.", "UNSUPPORTED")
        writer = tool in DEVICE_GROUPS
        if writer and SCOPE_EXCEPTIONS.intersection(request_words(session.user_text)):
            raise Clarify("¿Qué dispositivos quieres cambiar? No he podido resolver la exclusión.")
        named = named_devices(session.user_text, candidates)
        if self.is_p3:
            reference = session.routing.get("resolved_reference")
            if reference:
                key = reference["entity_id"]
                if key not in dict(candidates):
                    raise Clarify("El dispositivo anterior no es compatible con esta operación.")
                session.routing.setdefault("bound_targets", []).append(key)
                return [key]
            resumed = session.routing.get("resumed_target")
            if resumed and resumed.get("tool") == tool:
                key = resumed.get("id")
                if key not in dict(candidates):
                    raise Clarify("El dispositivo elegido ya no está disponible.")
                session.routing.setdefault("bound_targets", []).append(key)
                return [key]
            literal = inventory_matches(session.user_text, candidates)
            if literal:
                scoped = [(key, entry) for key, entry in candidates if key in literal]
                if len(scoped) == 1:
                    session.routing.setdefault("bound_targets", []).extend(literal)
                    return [scoped[0][0]]
                # A room may contain multiple lights or blinds. Do not select one
                # arbitrarily or expand outside the named area.
                explicit_names = inventory_matches(session.user_text, scoped, fields=("name", "plan_name"))
                plural = DEVICE_GROUPS.get(tool, set()) - {"persiana"}
                group_possible = len(explicit_names) > 1 or bool((plural | UNIVERSAL) & set(request_words(session.user_text)))
                if writer and group_possible:
                    names = [entry["name"] for _, entry in scoped]
                    answer = await self.resolve_menu(session, {
                        **current_request(data), "destinos_disponibles": names,
                    }, {
                        "instructions": "¿La petición pide cambiar el conjunto de equipos identificados o solo uno?",
                        "guía": " Si pide las luces o persianas de una estancia en plural, puede ser el conjunto. Si pide un equipo singular y hay varios, no elijas uno al azar.",
                        "criteria": {
                            "grupo": "Todos los equipos de la clase identificados en el destino solicitado, sin excepciones.",
                            "aclarar": "Solo uno de varios equipos, exclusiones o conjunto no inequívoco.",
                        },
                    })
                    if answer == "grupo" and len(scoped) <= 64:
                        session.routing.setdefault("bound_targets", []).extend(key for key, _ in scoped)
                        return [key for key, _ in scoped]
                session.routing["pending_target"] = {"tool": tool, "request": session.user_text,
                    "candidates": {key: entry["name"] for key, entry in scoped}}
                raise Clarify("Hay varios equipos en ese destino: " + ", ".join(entry["name"] for _, entry in scoped) + ". ¿Cuáles quieres usar?")
            if writer and UNIVERSAL.intersection(request_words(session.user_text)) and housewide_evidence(session.user_text, tool):
                if len(candidates) > 64:
                    raise Clarify("Puedo cambiar hasta 64 dispositivos en cada orden.")
                # Literal universal scope binds real IDs. Qwen still reviews the
                # full action, and every ID is validated again in preflight.
                session.routing["whole_home"] = True
                return [key for key, _ in candidates]
            # Recover a referenced target only from the actual previous proposal,
            # and only after an independent reference check.
            previous = data.get("referentes") or {}
            ids = previous.get("entity_ids", []) if isinstance(previous, dict) else []
            if not isinstance(ids, list):
                ids = []
            prior = set(ids)
            if isinstance(previous, dict) and isinstance(previous.get("entity_id"), str):
                prior.add(previous["entity_id"])
            if isinstance(previous, dict) and isinstance(previous.get("fixtures"), list):
                prior.update(previous["fixtures"])
            found = [key for key, _ in candidates if key in prior]
            if found and (writer or len(found) == 1) and await self.needs_reference(session, data):
                session.routing.setdefault("bound_targets", []).extend(found)
                return found
        if writer and len(candidates) > 1 and not named:
            scope = await self.ask(session, current_request(data), "alcance")
            if scope == "vivienda":
                if not housewide_evidence(session.user_text, tool):
                    if arithmetic_request(session.user_text):
                        raise PlanRejected(
                            "arithmetic_conflict",
                            "La solicitud contiene un cálculo. No he cambiado ningún dispositivo.",
                        )
                    raise Clarify("¿Qué dispositivo o estancia quieres cambiar?")
                permission = await select_laya(
                    self.engine,
                    session,
                    session.user_text,
                    "Is it safe to change every light or blind in the entire home based on this message?",
                    {
                        "yes": "The user explicitly authorizes this change to every device of the relevant kind in the home.",
                        "no": "There is a negation, exception, condition, quote, hypothetical, or the change is not requested.",
                    },
                )
                if permission != "yes":
                    raise Clarify("No puedo confirmar un cambio para toda la vivienda.")
                if len(candidates) > 64:
                    raise Clarify("Puedo cambiar hasta 64 dispositivos en cada orden.")
                session.routing["whole_home"] = True
                return [key for key, _ in candidates]
        if len(candidates) > 10 and named:
            candidates = [(key, entry) for key, entry in candidates if key in named]
        if len(candidates) > 10:
            rooms = sorted({entry.get("area") or "Sin asignar" for _, entry in candidates})
            if len(rooms) > 10:
                raise Clarify("¿Qué estancia o conjunto de equipos quieres usar?")
            room = await self.ask(session, data, "estancia", {r: r for r in rooms})
            candidates = [
                (key, e) for key, e in candidates if (e.get("area") or "Sin asignar") == room
            ]
        if not 1 <= len(candidates) <= 10:
            raise Clarify("¿Qué dispositivo quieres usar?")
        names = {f"e{i}": key for i, (key, _) in enumerate(candidates, 1)}
        options = {
            f"e{i}": f"{e['name']} · {e.get('area') or 'Sin asignar'}"
            for i, (_, e) in enumerate(candidates, 1)
        }
        if len(set(options.values())) != len(options):
            raise Clarify("Hay dispositivos con el mismo nombre. ¿Puedes concretar el destino?")
        picked = await self.ask(
            session, data, "destino", {**options, "ninguno": "No hay un dispositivo compatible."}
        )
        if picked not in names:
            raise Clarify("¿Qué dispositivo quieres usar?")
        return [names[picked]]
