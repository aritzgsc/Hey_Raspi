"""Única entrada v2, dentro del bloqueo de identidad del agente."""

import asyncio
import copy
import hashlib
import json
import os
import re
import time
from contextlib import AsyncExitStack, asynccontextmanager
from weakref import WeakValueDictionary

from heyraspi.brain import advice
from heyraspi.brain.conversation import conversation_request, converse, definition
from heyraspi.brain.evidence import local_definition, requests_definition
from heyraspi.brain.interpretation import interpret, mentions, polite_request
from heyraspi.brain.model_routing import choose, laya_available, needs_search_topic, select_laya
from heyraspi.brain.plan import Clarify, Node, compile_plan
from heyraspi.brain.runner import preflight, run_plan
from heyraspi.brain.semantic_math import arithmetic_request, interpret_math
from heyraspi.brain.semantic_plan import choose_plan
from heyraspi.brain.slots import CONCEPT, FRESH, PRIVATE, Context, bind, social, timer_targets
from heyraspi.brain.tool_routing import bound_writes, is_write
from heyraspi.brain.trace import record
from heyraspi.brain.web_evidence import date_question, procedure_question
from heyraspi.core.agent import Session, local_knowledge_query, personal_context_request
from heyraspi.core.catalog import sync_rooms
from heyraspi.core.home_orders import clean, light_order
from heyraspi.core.models import Identity, PolicyError, Proposal
from heyraspi.core.read_intent import resolve_read, weather_evidence
from heyraspi.core.router import (
    action_text,
    light_inference_candidate,
    matching_entities,
    mixed_lights,
)
from heyraspi.integrations.internet import PRIVATE_DATA, direct_question
from heyraspi.integrations.search_query import attribute_request, freshness_days
from heyraspi.preferences import preferences


class Brain:
    profile = "v2"

    def __init__(self, engine):
        self.engine = engine
        self.capacity = asyncio.Semaphore(3)
        self.writes: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self.context: dict[Identity, Context] = {}
        self.recent: dict[tuple[Identity, str], tuple[float, bytes, dict]] = {}

    @asynccontextmanager
    async def lock_resources(self, node):
        async with AsyncExitStack() as stack:
            for name in sorted(node.resources()):
                lock = self.writes.setdefault(name, asyncio.Lock())
                await stack.enter_async_context(lock)
            yield

    def confirmed(self, session, result):
        result["brain"] = self.profile
        if len(result.get("results", [])) == 1:
            inner = result["results"][0].get("results", [])
            if len(inner) == 1 and "device_state" in inner[0]:
                result["device_state"] = inner[0]["device_state"]
        key = session.identity, session.request_id
        if key in self.recent:
            stamp, digest, _ = self.recent[key]
            self.recent[key] = stamp, digest, copy.deepcopy(result)
        if result["state"] == "APPLIED" and session.identity.channel != "telegram_group":
            call = session.steps[0]["tools"][0]
            self.context[session.identity] = Context(
                task=Proposal(call["name"], call["arguments"]),
                expires=time.monotonic() + 120,
                summary=result["text"][:500],
            )

    def claim_mutation(self, session):
        # Reserva durable previa al primer efecto. Un corte de corriente impide reenvíos ciegos.
        store = self.engine.store
        scope = [session.identity.person_id, session.identity.channel, session.request_id]
        fingerprint = hashlib.sha256(json.dumps(scope).encode()).hexdigest()
        now = time.time()
        store.execute("DELETE FROM brain_request WHERE expires<=?", (now,))
        if not store.execute(
            "INSERT OR IGNORE INTO brain_request VALUES(?,?)", (fingerprint, now + 86400)
        ).rowcount:
            raise Clarify(
                "Ya recibí esta petición. Comprueba el estado antes de enviar otra.", "UNKNOWN"
            )

    def reset(self, identity):
        for actor in tuple(self.context):
            if (actor.person_id, actor.channel) == (identity.person_id, identity.channel):
                del self.context[actor]
        # No volver a mostrar texto privado ni repetir acciones tras un reset.
        for key, (stamp, digest, _) in list(self.recent.items()):
            if (key[0].person_id, key[0].channel) == (identity.person_id, identity.channel):
                self.recent[key] = (stamp, digest, {})

    def plan(self, identity, text, previous, current):
        if date_question(text):
            return [Node(Proposal("web.search", {"query": text}), text)]
        if tasks := timer_targets(self.engine, identity, clean(text), previous, current):
            return [Node(task, text, list(range(i))) for i, task in enumerate(tasks)]
        if (
            re.search(r"\b(?:enciend\w*|apag\w*|prend\w*|ilumin\w*)\b", clean(text))
            and re.search(r",|\by\b", text, re.I)
            and not re.search(
                r"[¿?]|\b(?:si|cuando|sensor|temperatura|humedad|dime|tiempo|consulta|calcula|temporizador|esta|estado|brillo)\b",
                clean(text),
            )
        ):
            sync_rooms(self.engine)
            batch = light_order(text, self.engine.gateway.entities, strict=True)
            if not batch or batch.tool == "assistant.clarify":
                batch = mixed_lights(text, self.engine.gateway.entities)
            if batch:
                if batch.tool == "assistant.clarify":
                    raise Clarify(batch.args["text"])
                return [Node(batch, text)]
        return compile_plan(
            text, lambda clause, follow: bind(self.engine, identity, clause, previous, follow)
        )

    def shadow(self, identity, text, result):
        # Solo compila. Nunca llama al ejecutor, al modelo ni a un proveedor.
        try:
            preview = copy.copy(self.engine)
            preview.gateway = copy.copy(self.engine.gateway)
            preview.gateway.entities = copy.deepcopy(self.engine.gateway.entities)
            compiler = copy.copy(self)
            compiler.engine = preview
            nodes = compiler.plan(identity, text, Context(), Context())
            proposed = [n.task.tool for n in nodes]
        except Exception:
            proposed = ["abstain"]
        observed = [r.get("name") for r in result.get("results", [])]
        result["shadow"] = {"proposed": proposed, "observed": observed}
        record(self.engine.store.path.parent, "shadow", result["shadow"])

    async def handle(self, identity, text, request_id, progress, source):
        agent = self.engine.agent
        session = Session(
            identity,
            request_id,
            [],
            [],
            {},
            user_text=text,
            route="decision",
            selector="Plan local",
        )
        key = identity, request_id
        digest = hashlib.sha256(text.encode()).digest()
        now = time.monotonic()
        for k, (stamp, _, _) in tuple(self.recent.items()):
            if now - stamp > 600:
                del self.recent[k]
        if key in self.recent:
            _, prior, response = self.recent[key]
            if prior != digest or not response:
                return agent.result(
                    session, "Identificador ya utilizado. No he repetido la petición.", "DENIED"
                )
            return copy.deepcopy(response)
        if len(self.recent) >= 128:
            self.recent.pop(next(iter(self.recent)))
        self.recent[key] = now, digest, {}
        previous = self.context.pop(identity, Context())
        if previous.expires < now:
            previous = Context()
        current = Context(expires=now + 180)
        pair = identity.person_id, identity.channel
        if not previous.task or previous.task.tool not in {"lights.set", "device.read"}:
            self.engine.last_lights.pop(pair, None)
        try:
            result = await self.resolve(session, previous, current, progress, source)
        except Clarify as exc:
            result = agent.result(session, str(exc), exc.state)
        except PolicyError as exc:
            result = agent.result(session, str(exc), "DENIED", error="DENIED")
        except (OSError, TimeoutError, ValueError, KeyError, TypeError):
            result = agent.result(
                session,
                "No he podido confirmar el resultado. Comprueba el estado antes de repetir la petición.",
                "UNKNOWN",
            )
        if identity.channel != "telegram_group":
            if result["state"] == "NEEDS_INPUT" and session.routing.get("pending_target"):
                current.pending_target = copy.deepcopy(session.routing["pending_target"])
            current.exchange = (text[:400], result["text"][:400])
            if len(self.context) >= 128:
                self.context.pop(next(iter(self.context)))
            self.context[identity] = current
        if not current.task or current.task.tool not in {"lights.set", "device.read"}:
            self.engine.last_lights.pop(pair, None)
        if not current.task:
            agent.last_reads.pop(identity, None)
        metrics = result["timings_ms"]
        metrics.update(
            total=round((time.monotonic() - now) * 1000, 2),
            generative=metrics["qwen_total"],
            routing=round(session.timings.get("route_ms", 0), 2),
        )
        result["brain"] = self.profile
        if os.getenv("HEYRASPI_TRACE") == "1":
            record(
                self.engine.store.path.parent,
                "traces",
                {
                    "state": result["state"],
                    "timings_ms": metrics,
                    "model_turns": result["model_turns"],
                },
            )
        # Tamaño acotado. Un resultado grande deja una marca para impedir el reenvío.
        if len(json.dumps(result, ensure_ascii=False)) < 32000:
            self.recent[key] = now, digest, copy.deepcopy(result)
        return result

    async def plan_turn(self, session, text, previous, current, progress):
        engine, identity = self.engine, session.identity
        normalized = action_text(text)
        from heyraspi.voice.pipeline import confirmation_answer

        assent = confirmation_answer(text) if previous.interpretation else None
        if previous.interpretation and assent is True:
            sync_rooms(engine)
            if not previous.interpretation.valid(engine.gateway.entities):
                raise Clarify("Ha cambiado el dispositivo. Dime de nuevo qué quieres hacer.")
            return previous.interpretation.nodes
        if previous.interpretation and (assent is False or normalized == "cancelar"):
            raise Clarify("De acuerdo. He descartado la propuesta.", "REPLY")
        failure = None
        try:
            nodes = self.plan(identity, text, previous, current)
        except Clarify as exc:
            if exc.state not in {"NEEDS_INPUT", "UNSUPPORTED"}:
                raise
            nodes, failure = [], exc
        # Una localidad o un término recuperado por el lector heredado puede ser
        # un destino doméstico. No entregues esa frase al proveedor público.
        external = any(
            n.task.tool in {"web.search", "weather.current", "news.headlines"} for n in nodes
        )
        if len(nodes) == 1 and nodes[0].task.tool == "device.read" and polite_request(normalized):
            nodes = []
        if nodes and not external:
            return nodes
        sync_rooms(engine)

        def names_home(clause):
            return any(mentions(clause, e) for e in engine.gateway.entities.values())

        local = names_home(text)
        if nodes and not any(
            n.task.tool in {"web.search", "news.headlines", "weather.current"}
            and names_home(n.clause)
            for n in nodes
        ):
            return nodes
        if (local or not nodes and not failure) and not CONCEPT.match(normalized):
            inferred = await interpret(engine, session, text, progress)
            if inferred:
                preflight(engine, identity, inferred.nodes)
                if any(node.writes for node in inferred.nodes):
                    if identity.channel == "telegram_group":
                        raise Clarify("Pídemelo desde un canal personal.", "DENIED")
                    current.interpretation = inferred
                    current.expires = time.monotonic() + 90
                    return inferred
                return inferred.nodes
        if failure:
            raise failure
        if local and (
            external
            or CONCEPT.match(normalized)
            or date_question(text)
            or procedure_question(text)
            or hasattr(engine.model, "interpret")
        ):
            raise Clarify("¿Qué quieres consultar o cambiar en esa estancia?")
        return []

    async def route_with_model(self, session, text, previous, current, progress):
        engine, identity = self.engine, session.identity
        started = time.monotonic()
        preview_context = Context()
        try:
            preview = self.plan(identity, text, previous, preview_context)
        except Clarify as exc:
            if (exc.local_only or preview_context.choices) and hasattr(
                engine.model, "select_meaning"
            ):
                current.choices = preview_context.choices
                raise
            preview = []
        if engine.laya is not None:
            sync_rooms(engine)
            complex_nodes = await choose_plan(
                engine,
                session,
                text,
                preview,
                lambda clause, follow: bind(engine, identity, clause, previous, follow),
                progress,
            )
            if complex_nodes:
                return complex_nodes
        capabilities = sorted(
            {node.task.tool for node in preview if node.task.tool != "web.search"}
        )
        lookup_without_topic = needs_search_topic(text)
        plain = action_text(text)
        if (
            hasattr(engine.model, "select_meaning")
            and re.search(r"\b(?:(?:en|por) (?:internet|la web)|en linea|online)\b", plain)
            and (
                personal_context_request(text) or PRIVATE.search(plain) or PRIVATE_DATA.search(text)
            )
        ):
            raise PolicyError(
                "No envío datos personales ni referencias de casa a servicios públicos."
            )
        bound = (
            bool(capabilities)
            and not lookup_without_topic
            and all(node.task.tool != "web.search" for node in preview)
        )
        math_frame = not preview and arithmetic_request(text)
        if hasattr(engine.model, "select_meaning") and bound and not laya_available(engine):
            session.selector = "Plan validado"
            session.routing["model_route"] = "bound"
            return None
        if math_frame and (hasattr(engine.model, "select_meaning") or laya_available(engine)):
            if laya_available(engine):
                await select_laya(
                    engine,
                    session,
                    text,
                    "¿Qué operación pide la persona?",
                    {"calc": "Una operación aritmética.", "delegate": "Una petición ambigua."},
                )
            session.selector = "Interpretación matemática"
            session.routing["model_route"] = "math_frame"
            return None
        session.selector = "Modelo local"
        await engine.agent.notify(session, "", [], progress, status="Interpretando la petición…")
        private_scope = (
            personal_context_request(text)
            or PRIVATE.search(plain)
            or PRIVATE_DATA.search(text)
            or any(mentions(text, entity) for entity in engine.gateway.entities.values())
        )
        follows_exchange = lookup_without_topic or plain.startswith(("y ", "entonces "))
        if follows_exchange and previous.exchange and not previous.public_question:
            private_scope = private_scope or personal_context_request(previous.exchange[0])
        proposal = await choose(
            engine,
            session,
            text,
            previous.public_question if lookup_without_topic else "",
            pending=previous.interpretation is not None,
            local=capabilities,
            public=(
                (not preview or any(node.task.tool == "web.search" for node in preview))
                and not (
                    private_scope
                    and (laya_available(engine) or hasattr(engine.model, "route_tools"))
                )
            ),
            bound=bound and laya_available(engine),
            exchange=previous.exchange if follows_exchange else None,
            factual=bool(
                direct_question(text)
                or ("?" in text and freshness_days(text))
                or re.match(
                    r"^(?:en|de|desde|hasta|a) (?:que|cual) (?:pais|provincia|ciudad|ano|siglo|fecha|lugar)\b",
                    plain,
                )
            ),
        )
        session.timings["route_ms"] = (time.monotonic() - started) * 1000
        session.routing["model_route"] = proposal.route if proposal else "invalid"
        if session.routing.get("route_selector") == "laya":
            session.selector = "Laya"
        elif session.routing.get("route_selector") == "bound":
            session.selector = "Plan validado"
        if proposal is None:
            raise Clarify("No he podido interpretar la petición con el modelo local.", "UNKNOWN")
        if proposal.task:
            if (
                proposal.task.tool == "weather.current"
                and not weather_evidence(text)
                and (
                    not follows_exchange
                    or not previous.task
                    or previous.task.tool != "weather.current"
                )
            ):
                return await converse(
                    engine, session, previous, current, progress, social_only=True
                )
            if is_write(proposal.task):
                if not bound_writes(proposal.task, preview):
                    raise Clarify("¿Puedes concretar qué quieres cambiar y en qué destino?")
                return preview
            if not any(node.writes for node in preview):
                return [Node(proposal.task, text)]
            raise Clarify("¿Quieres consultar el estado o cambiarlo?")
        if proposal.route == "local":
            return None
        if proposal.route == "chat":
            if session.routing.get("route_selector") == "laya" and (
                response := social(clean(text))
            ):
                return engine.agent.result(session, response, "REPLY")
            return await converse(engine, session, previous, current, progress, social_only=True)
        if proposal.route == "clarify":
            raise Clarify("¿Qué quieres que consulte o haga?")
        repeat = proposal.route == "repeat" or lookup_without_topic
        question = previous.public_question if repeat else text
        if not question or not repeat and not proposal.keywords:
            raise Clarify("¿Qué tema quieres que busque?")
        keywords = previous.public_keywords if repeat else proposal.keywords
        mode = previous.public_mode if repeat else proposal.mode
        attribute = attribute_request(question)
        if freshness_days(question):
            mode = "current"
        elif (
            date_question(question)
            or attribute
            and attribute[1] in {"nacimiento", "lugar de nacimiento"}
        ):
            mode = "reference"
        session.routing["search_scope"] = mode
        session.routing["reused_public_question"] = repeat
        sync_rooms(engine)
        for value in (question, text, keywords):
            if (
                personal_context_request(value)
                or PRIVATE.search(action_text(value))
                or PRIVATE_DATA.search(value)
                or any(mentions(value, entity) for entity in engine.gateway.entities.values())
            ):
                raise PolicyError(
                    "No envío datos personales ni referencias de casa a servicios públicos."
                )
        args = {"query": question, "search_mode": mode}
        if keywords:
            args["keywords"] = keywords
        node = Node(Proposal("web.search", args), question)
        preflight(engine, identity, [node])
        current.public_question = question
        current.public_keywords = keywords
        current.public_mode = mode
        session.route = "research"
        async with asyncio.timeout(45):
            return await engine.agent.research(session, question, progress, node.task)

    async def resolve(self, session, previous, current, progress, source):
        engine = self.engine
        identity = session.identity
        agent = engine.agent
        text = " ".join(session.user_text.split())
        text = re.sub(r"^(?:(?:oye|hey)[, ]+)?raspi[, ]+", "", text, flags=re.I)
        text = re.sub(r"^por favor[, ]+", "", text, flags=re.I)
        # Conserva el enunciado original en la sesión. Solo desenvuelve preguntas informativas.
        text = re.sub(
            r"^[¿ ]*(?:(?:me gustar[ií]a|quisiera|quer[ií]a|quiero|tengo curiosidad por) saber|me pregunto)\s+(?=(?:qu[eé] (?:es|son|significa)|c[oó]mo funciona|por qu[eé]|para qu[eé] sirve|cu[aá]l es|qui[eé]n es)\b)",
            "",
            text,
            flags=re.I,
        )
        t = clean(text)
        resolved = agent.followup_query(identity, text)
        agent.lookup_clarifications.pop((identity.person_id, identity.channel), None)
        if repeated := re.fullmatch(
            r"en ((?:el |la )?[\w -]{1,60}),\s*(apaga|enciende|prende) (?:la )?(luz|lampara)", t
        ):
            text = f"{repeated[2]} la {repeated[3]} de {repeated[1]}"
            t = clean(text)
        if source and source.tool == "assistant.clarify":
            raise Clarify(source.args["text"])
        semantic = os.getenv("HEYRASPI_MODEL_ROUTING") == "1"
        model_plan = None
        if semantic:
            from heyraspi.voice.pipeline import confirmation_answer

            answering_plan = previous.interpretation is not None and (
                confirmation_answer(text) is not None or t == "cancelar"
            )
            if answering_plan:
                session.selector = "Confirmación local"
            else:
                answer = await self.route_with_model(session, text, previous, current, progress)
                if isinstance(answer, list):
                    model_plan = answer
                elif answer:
                    return answer
        if not semantic and (response := social(t)):
            return agent.result(session, response, "REPLY")
        if not semantic and conversation_request(action_text(text), previous):
            return await converse(engine, session, previous, current, progress)
        if previous.summary and t in {"que has hecho", "que hiciste", "repite", "repitelo"}:
            return agent.result(session, previous.summary, "REPLY")
        if (
            not semantic
            and (requests_definition(text) or "diferencia" in t)
            and CONCEPT.match(t)
            and (answer := definition(text))
        ):
            current.chat = (text[:450], answer)
            return agent.result(session, answer, "REPLY")
        analysis_nodes = advice.inputs(engine, identity, text)
        if model_plan:
            nodes = model_plan
        elif analysis_nodes:
            nodes = analysis_nodes
        elif resolved:
            nodes = [Node(Proposal("web.search", {"query": resolved}), text)]
        else:
            planned = await self.plan_turn(session, text, previous, current, progress)
            if isinstance(planned, list):
                nodes = planned
            else:
                return agent.result(
                    session,
                    "He entendido que quieres " + planned.description + ". ¿Lo hago?",
                    "NEEDS_INPUT",
                    interpretation=planned.description,
                )
        agent.last_reads.pop(identity, None)
        session.timings["route_ms"] = (time.monotonic() - session.started) * 1000
        if not nodes and light_inference_candidate(text):
            candidates = matching_entities(
                text, engine.gateway.entities, "light", require_mention=True
            )
            classifier = getattr(engine.model, "classify_light", None)
            if len(candidates) == 1 and classifier:
                async with asyncio.timeout(8), engine.inference_lock:
                    session.routing_turns += 1
                    started = time.monotonic()
                    direction = await classifier(text)
                    session.timings["fallback_ms"] = (time.monotonic() - started) * 1000
                if direction in {"on", "off"}:
                    nodes = [
                        Node(
                            Proposal(
                                "lights.set",
                                {
                                    "entity_ids": [candidates[0]["entity_id"]],
                                    "except_ids": [],
                                    "action": direction,
                                },
                            ),
                            text,
                            confirm=True,
                        )
                    ]
            if not nodes:
                raise Clarify("¿Qué luz quieres encender o apagar?")
        if (
            not nodes
            and hasattr(engine.model, "extract_read")
            and (
                semantic
                and weather_evidence(text)
                or re.search(r"\b(?:salida|viaje|excursion|trayecto|escapada)\b", t)
            )
            and not any(mentions(text, item) for item in engine.gateway.entities.values())
            and "?" in text
        ):
            task, _, calls = await resolve_read(engine, text, None, text, timings=session.timings)
            session.routing_turns += calls
            if task and task.tool in {"weather.current", "calendar.agenda"}:
                nodes = [Node(task, text)]
            else:
                raise Clarify(
                    "¿Para qué localidad y día quieres la previsión?"
                    if semantic and weather_evidence(text)
                    else "¿Qué quieres consultar sobre esa salida?"
                )
        if semantic and not nodes and (expression := await interpret_math(engine, session, text)):
            nodes = [Node(Proposal("math.calculate", {"expression": expression}), text)]
        if (
            semantic
            and not nodes
            and re.search(r"\b(?:hey raspi|del proyecto|documentacion local)\b", t)
        ):
            nodes = [
                Node(Proposal("knowledge.search", {"query": local_knowledge_query(text)}), text)
            ]
        if semantic and (not nodes or any(node.task.tool == "web.search" for node in nodes)):
            raise Clarify(
                "He interpretado que era una petición local. ¿Qué quieres que haga o consulte?"
            )
        if not nodes:
            short_fragment = re.fullmatch(r"[a-z]+", t) and not previous.chat
            if short_fragment and not previous.interpretation:
                raise Clarify("¿Qué quieres que haga o consulte?")
            if re.search(r"\b(?:hey raspi|del proyecto|documentacion local)\b", t):
                query = re.sub(
                    r"\b(?:hey raspi|del proyecto|documentacion local)\b",
                    "",
                    local_knowledge_query(text),
                ).strip()
                nodes = [Node(Proposal("knowledge.search", {"query": query or "HEY RASPI"}), text)]
            elif not CONCEPT.match(t) and re.search(
                r"\b(?:luz|luces|sensor|puerta|cerradura|temporizador|temporizadores|enciend\w*|apag\w*|cancela|enciendela|guarda|recuerda|persiana)\b",
                t,
            ):
                raise Clarify(
                    "¿Puedes concretar qué quieres consultar o cambiar? No he cambiado nada."
                )
            elif (
                CONCEPT.match(t)
                and identity.role in {"admin", "member"}
                and not FRESH.search(t)
                and not PRIVATE.search(t)
            ):
                query = local_knowledge_query(text)
                rows = engine.store.search_knowledge(query)
                if local_definition(rows, query, text):
                    nodes = [Node(Proposal("knowledge.search", {"query": query}), text)]
                elif re.search(r"\b(?:luz|lampara|sensor|temporizador) (?:de|del|en)\b", t):
                    raise Clarify("¿Qué dato quieres consultar sobre ese dispositivo?")
                elif preferences(engine.store).internet_enabled:
                    nodes = [Node(Proposal("web.search", {"query": text}), text)]
                else:
                    raise Clarify(
                        "No tengo una fuente local que me permita comprobarlo.", "UNKNOWN"
                    )
            elif PRIVATE.search(t):
                raise Clarify("¿Qué dato de casa o recuerdo quieres consultar?")
            elif (
                FRESH.search(t)
                and (
                    "?" in text
                    or re.match(r"^(?:dime|busca|consulta|cual|quien|que|precio|ultima)\b", t)
                )
            ) or (
                not CONCEPT.match(t)
                and (
                    date_question(text)
                    or procedure_question(text)
                    or (not previous.chat and direct_question(text))
                )
            ):
                nodes = [Node(Proposal("web.search", {"query": text}), text)]
            elif re.match(
                r"^(?:inventa\w*|imagina\w*|escribe\w*|redacta\w*|crea\w*|cuenta\w*)\b", t
            ) and re.search(r"\b(?:cuento|relato|poema|ficcion|chiste|cancion|dialogo|haiku)\b", t):
                return await converse(engine, session, previous, current, progress)
            else:
                unclear_voice_reply = (
                    identity.channel == "voice"
                    and 1 <= len(t.split()) <= 3
                    and not direct_question(text)
                    and "?" not in text
                )
                if (
                    previous.interpretation
                    and not previous.repeated_confirmation
                    and (short_fragment or unclear_voice_reply)
                ):
                    current.interpretation = previous.interpretation
                    current.repeated_confirmation = True
                    current.expires = previous.expires
                    return agent.result(
                        session,
                        f"Sigue pendiente {previous.interpretation.description}. ¿Lo confirmas? Puedes decir «sí, confirmo» o «cancela».",
                        "NEEDS_INPUT",
                        interpretation_retry=True,
                    )
                if short_fragment:
                    raise Clarify("¿Qué quieres que haga o consulte?")
                raise Clarify("No tengo información comprobada para responder a eso.", "UNKNOWN")
        if len(nodes) == 1:
            node = nodes[0]
            task = node.task
            if task.tool in {"weather.current", "news.headlines", "stocks.quote"}:
                session.route = "research"
            if task.tool == "news.headlines" and "count" not in task.args and engine.research_model:
                preflight(engine, identity, nodes)
                current.task = task
                return await agent.research(session, text, progress, task)
            if task.tool == "web.search":
                preflight(engine, identity, nodes)
                session.route = "research"
                async with asyncio.timeout(35):
                    return await agent.research(session, task.args["query"], progress, task)
            if task.tool == "math.calculate":
                if previous.currency and "total" in t:
                    node.clause += " euros"
                current.currency = bool(re.search(r"€|\beur(?:os?)?\b", action_text(node.clause)))
                current.expires = time.monotonic() + 300
        result = await run_plan(self, session, nodes, progress)
        if len(nodes) == 1:
            task = nodes[0].task
            if (
                result["state"] == "APPLIED"
                or task.tool in {"weather.current", "calendar.agenda", "news.headlines"}
                and result["state"] in {"NEEDS_INPUT", "UNAVAILABLE"}
            ):
                current.task = task
                if task.tool == "device.read":
                    engine.remember_lights(identity, [task.args["entity_id"]])
                if task.tool == "lights.set":
                    engine.remember_lights(identity, result["results"][0]["changed_ids"])
        if analysis_nodes and result["state"] == "APPLIED":
            response = await converse(
                engine, session, Context(), current, progress, evidence=result["text"]
            )
            accepted = response["state"] == "REPLY"
            out = (
                result["text"]
                + " "
                + (
                    "Sugerencia. " + response["text"]
                    if accepted
                    else "No he podido interpretar esas lecturas."
                )
            )
            result = agent.result(
                session,
                out,
                "REPLY" if accepted else "PARTIAL",
                plan=result.get("plan"),
                verification={"status": "READINGS_CONFIRMED", "interpretation": "unverified"},
            )
        if result["state"] == "APPLIED":
            current.summary = result["text"][:500]
        return result
