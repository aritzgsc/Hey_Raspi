"""Decisión de intención del modelo mediante funciones de clasificación sin efectos."""

import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass

from heyraspi.core.models import Proposal
from heyraspi.core.read_intent import choose_laya
from heyraspi.core.router import action_text
from heyraspi.integrations.search_query import attribute_request, reference_subject


@asynccontextmanager
async def inference_budget(session, seconds, role, *, configurable=True):
    """Configura solo el plazo del modelo y distingue su vencimiento del de una herramienta."""
    limit = seconds
    if configurable and (configured := os.getenv("HEYRASPI_QWEN_TIMEOUT_S")):
        try:
            requested = float(configured)
        except ValueError:
            requested = 0
        if 1 <= requested <= 120:
            limit = requested
    try:
        async with asyncio.timeout(limit):
            yield limit
    except TimeoutError:
        session.routing.setdefault("inference_timeouts", []).append(
            {"role": role, "seconds": limit}
        )
        raise


ROUTES = {
    "search_web": "web",
    "local_service": "local",
    "chat": "chat",
    "follow_up_search": "repeat",
    "clarify": "clarify",
}
SEARCH_ARGS = {
    "keywords": {"type": "string", "maxLength": 120},
    "current": {"type": "boolean"},
}
DESCRIPTIONS = {
    "search_web": (
        "Public facts, reference questions, scientific explanations, prices, timetables, results and public officeholders. "
        "Write concise search keywords with the named subject and the specific fact. Do not "
        "invent the answer, a source, or a date in the query. Set current for a changeable fact."
    ),
    "local_service": (
        "Use an assistant service for a device, arithmetic, alarms, weather forecasts for any city, "
        "headlines, personal calendar, music, lists, memories, or help with Raspi."
    ),
    "chat": (
        "Use for greetings, emotions, jokes, fictional scenes and creative writing, including requests phrased as commands. "
        "An imagined or quoted action is part of the text, not an instruction to operate a service."
    ),
    "follow_up_search": "Search the previous public question when no new topic is requested.",
    "clarify": "The intended topic is missing or ambiguous. Do not use for a clear public question.",
}
PROMPT = (
    "Choose one function for the latest Spanish request. Use a public web search "
    "for public facts and assistant services for household tasks, math, and weather even away from home. "
    "A compatible capability is a hint for an actual service request. Mentioning a device, an action or a weather word is not a request to use it. "
    "Context assists in resolving references and may be empty. "
    "Do not give a factual answer or execute an action."
)


SEMANTIC_ROUTES = {
    "web": "Consultar un dato público, pedir documentación o explicar un tema del mundo.",
    "current": "Comprobar un dato público que cambia, como un cargo, precio o versión vigente.",
    "chat": "Responder a un saludo, comentario personal, emoción, despedida, ficción o humor.",
    "local": "Usar la casa, una previsión meteorológica, una alarma, una lista, recuerdos, "
    "cálculos, agenda o música. Incluye órdenes a dispositivos aunque falte el destino.",
    "clarify": "Pedir el tema o aclarar una petición incompleta.",
}


def search_keywords(text):
    if attribute := attribute_request(text):
        subject, keyword, _ = attribute
        return f"{subject} {keyword}"[:120]
    if reference := reference_subject(text):
        return reference[:120]
    return re.sub(
        r"^(?:busca(?:me)?|investiga|averigua|verifica|consulta)\s+",
        "",
        text.strip(" ¿?¡!."),
        flags=re.I,
    )[:120]


@dataclass(frozen=True)
class Decision:
    route: str
    keywords: str = ""
    mode: str = "reference"
    task: Proposal | None = None


def options(previous):
    return [
        {
            "type": "function",
            "function": {
                "name": label,
                "description": text,
                "parameters": {
                    "type": "object",
                    "properties": SEARCH_ARGS if label == "search_web" else {},
                    "required": list(SEARCH_ARGS) if label == "search_web" else [],
                    "additionalProperties": False,
                },
            },
        }
        for label, text in DESCRIPTIONS.items()
        if label != "follow_up_search" or previous
    ]


def needs_search_topic(text):
    """Ligadura de un argumento ausente, aplicada únicamente después de elegir búsqueda."""
    return (
        re.fullmatch(
            r"(?:busca(?:lo|la|me)?|mira(?:lo|la)?|comprueba(?:lo|la)?|verifica(?:lo|la)?|"
            r"consulta(?:lo|la)?|investiga(?:lo|la)?|averigua(?:lo|la)?|haz una busqueda)"
            r"(?: (?:eso|esto|lo anterior|(?:el|ese|este) dato(?: anterior)?))?"
            r"(?: (?:(?:en|por) (?:la web|internet)|la web|online|en linea))?(?: por favor)?",
            action_text(text).strip("¿?¡!., "),
        )
        is not None
    )


def laya_available(engine):
    return engine.laya is not None and engine.laya.installed


async def select_laya(engine, session, text, question, choices):
    async with engine.inference_lock:
        picked = await choose_laya(
            engine.laya, text, question, choices, session.timings, session.routing
        )
    return picked if picked in choices else None


def decision_for(label, text):
    if label in {"web", "current"}:
        return Decision(
            "web", search_keywords(text), "current" if label == "current" else "reference"
        )
    return Decision(label)


async def choose(
    engine,
    session,
    text,
    previous,
    *,
    pending=False,
    local=(),
    public=True,
    factual=False,
    bound=False,
    exchange=None,
):
    call = getattr(engine.model, "route_intent", None)
    compact = getattr(engine.model, "select_meaning", None)
    structured = getattr(engine.model, "route_tools", None)
    if not call and not compact and not structured and not laya_available(engine):
        return None
    context = {}
    if previous:
        context["pregunta pública anterior"] = previous[:600]
    if pending:
        context["hay una propuesta pendiente de confirmación"] = True
    if local:
        context["capacidades locales compatibles"] = local
    messages = [
        {"role": "system", "content": PROMPT},
        {"role": "user", "content": text[:600]},
    ]
    if context:
        messages[1]["content"] += "\nContexto: " + json.dumps(context, ensure_ascii=False)
    choices = {"local": SEMANTIC_ROUTES["local"], **SEMANTIC_ROUTES}
    if not public:
        choices.pop("web")
        choices.pop("current")
    if factual:
        choices.pop("chat")
        if public and not local and laya_available(engine):
            choices.pop("local")
    if bound:
        choices.pop("chat", None)
    if previous:
        choices["repeat"] = (
            "Consultar la pregunta pública anterior cuando se pide buscarla sin un tema nuevo."
        )
    question = (
        "Elige la intención del mensaje. Si trae una capacidad compatible y pide "
        "realmente usarla, elige servicio. Si solo cita o imagina una acción, "
        "es conversación. Sin servicio compatible, una pregunta sobre el mundo "
        "se investiga y un comentario casual se conversa."
    )
    if laya_available(engine):
        laya_choices = dict(choices)
        if not local:
            laya_choices["delegate"] = (
                "La intención es compleja, reúne peticiones distintas o no está clara."
            )
        label = await select_laya(engine, session, messages[1]["content"], question, laya_choices)
        if label and label != "delegate":
            session.routing["route_selector"] = "laya"
            return decision_for(label, text)
        if bound and session.routing["decisions"][-1]["status"] == "abstained":
            # Ya existía un plan íntegro ligado por el compilador antes de inferir.
            # El ejecutor sigue comprobando permisos, argumentos y confirmaciones.
            session.routing["route_selector"] = "bound"
            return Decision("local")

    if not call and not compact and not structured:
        return None
    session.routing["route_selector"] = "qwen"
    try:
        async with asyncio.timeout(18), engine.inference_lock:
            session.routing_turns += 1
            if structured:
                from heyraspi.brain.tool_routing import build_request, validate_decision

                if exchange:
                    context["turno anterior"] = {"pregunta": exchange[0], "respuesta": exchange[1]}
                if factual and public and not local:
                    context["pista de intención"] = (
                        "Pregunta factual del mundo. Usa web.search para comprobarla; "
                        "los titulares y los documentos internos tienen otros usos."
                    )
                routing = build_request(
                    engine, session.identity, text, context, public=public, local=local
                )
                prompt, schema, catalog_tools, relevant = routing
                reply = await structured(prompt, schema)
                mode, task = validate_decision(reply, schema, catalog_tools, relevant)
                if (
                    factual
                    and not local
                    and "web.search" in catalog_tools
                    and (
                        task is not None
                        and task.tool in {"knowledge.search", "news.headlines"}
                        or task is None
                        and mode in {"answer_no_tool", "abstain"}
                    )
                ):
                    session.routing["public_evidence_fallback"] = True
                    return Decision("web", search_keywords(text))
                if task and task.tool == "web.search":
                    args = task.args
                    return Decision(
                        "web",
                        args.get("keywords") or args["query"],
                        args.get("search_mode", "reference"),
                    )
                if task:
                    return Decision("tool", task=task)
                return Decision({"plan": "local", "answer_no_tool": "chat"}.get(mode, "clarify"))
            if compact:
                label = await compact(question, messages[1]["content"], choices)
                return decision_for(label, text) if label in choices else None
            if not call:
                return None
            reply = await call(messages, options(previous))
        calls = reply.get("tool_calls") or []
        if len(calls) != 1:
            return None
        function = calls[0]["function"]
        route = ROUTES[function["name"]]
        args = json.loads(function.get("arguments") or "{}")
        if route != "web":
            return Decision(route) if args == {} and (route != "repeat" or previous) else None
        if not isinstance(args, dict) or set(args) != {"keywords", "current"}:
            return None
        q, current = args["keywords"], args["current"]
        if (
            not isinstance(q, str)
            or not 1 <= len(q) <= 120
            or not re.fullmatch(r"[\w .,'’¿?()%+-]+", q)
            or not q.strip()
            or type(current) is not bool
        ):
            return None
        supplied_numbers = set(re.findall(r"\b\d+\b", text))
        if not set(re.findall(r"\b\d+\b", q)) <= supplied_numbers:
            q = text
        return Decision(route, " ".join(q.split())[:120], "current" if current else "reference")
    except (TimeoutError, OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
