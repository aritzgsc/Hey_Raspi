"""Resolución de lecturas de una sola intención antes de exponer el catálogo general."""

import asyncio
import re
import time
import unicodedata
from typing import Any

from heyraspi.core.models import Proposal
from heyraspi.core.router import CALENDAR_DATE, action_text, calendar_day, strip_courtesy

READS = {
    "weather.current": "tiempo atmosférico exterior, lluvia, previsión, paraguas o temperatura de una localidad; nunca sensores de casa ni palabras sueltas",
    "calendar.agenda": "leer mis compromisos ya previstos, disponibilidad o citas personales",
    "news.headlines": "oír un boletín de actualidad o las noticias sobre un tema",
    "memory.list": "recuperar algo que ya conté, un recuerdo o una preferencia personal",
}

FALLBACK_INTENTS = {
    "conversation": "saludo, agradecimiento o conversación sin necesidad de herramientas",
    "knowledge": "explicar un concepto o responder una pregunta general con conocimiento local",
    "calculation": "resolver una operación matemática o aritmética",
    "home_action": "dar una orden para controlar dispositivos o equipos de casa",
    "home_read": "consultar el estado de un dispositivo o un sensor de casa",
    "research": "buscar información pública o actual en Internet",
    "composite": "resolver una petición que combina varias tareas o herramientas",
}


async def choose_laya(
    laya, text: str, question: str, options: dict[str, str], timings=None, metadata=None
):
    """Usa la decisión detallada y conserva compatibilidad con selectores sencillos."""
    if laya is None:
        return None
    started = time.perf_counter()
    detailed = getattr(laya, "choose_with_metrics", None)
    if callable(detailed):
        result = await detailed(text, question, options)
        choice = result.choice
        elapsed = result.elapsed_ms
        status = result.status
        top_score = result.top_probability
        margin = result.margin
    else:
        choice = await laya.choose(text, question, options)
        elapsed = (time.perf_counter() - started) * 1000
        status = "selected" if choice is not None else "abstained"
        top_score = margin = None
    if timings is not None:
        timings["laya_ms"] = timings.get("laya_ms", 0.0) + elapsed
    if metadata is not None:
        decisions = metadata.setdefault("decisions", [])
        decisions.append(
            {
                "question": question,
                "choice": choice,
                "status": status,
                "elapsed_ms": round(elapsed, 3),
                "top_score": round(top_score, 4) if top_score is not None else None,
                "margin": round(margin, 4) if margin is not None else None,
                "scores_calibrated": False,
            }
        )
    return choice

CUES = {
    "weather.current": r"\b(?:paraguas|chubasquero|impermeable|meteorolog\w*|prevision|pronostico|clima|llov\w*|lluev\w*|lluvia|nevar\w*|nevando|hara (?:frio|calor|fresco|sol)|temperaturas?|maxima|minima|viento|grados|(?:buen|mal) tiempo|(?:el )?tiempo (?:hace|hara|en|de|que|para|manana|hoy))\b",
    "calendar.agenda": r"\b(?:mi (?:agenda|calendario|dia)|mis (?:planes|compromisos|citas|reuniones)|(?:ando|estoy|tengo|quedo|estare) (?:el dia |la tarde )?libre|(?:he|hemos) quedado|tengo (?:algo|apuntado|previsto|programado|pendiente)|compromisos|agendad[oa]s?|reunion(?:es)?|citas?|(?:algun |un )hueco|toca hacer)\b",
    "news.headlines": r"\b(?:titulares|notici[ao]s|prensa|periodicos|portadas|actualidad|ponme al (?:dia|corriente)|que (?:esta pasando|ha pasado|se cuece) (?:hoy|en))\b",
    "memory.list": r"\b(?:te (?:conte|dije|comente|acuerdas|hable|habia (?:dicho|contado))|(?:tienes|tenias) (?:apuntado|guardado)|que (?:recuerdas|sabes) (?:de|sobre)|mi \w+ favorit[oa]|(?:que|cual) (?:\w+ ){0,2}(?:es|era|tiene|tenia|lleva) mi|(?:acuerdas|recuerdas) (?:de )?mi)\b",
}
# Un tema mencionado dentro de una explicación o una orden no autoriza una lectura independiente.
OTHER_TASK = re.compile(
    r"\b(?:como (?:funciona|se (?:hace|organiza|forma))|por que|explica(?:me|rme)?|"
    r"que (?:es|significa)|historia de|causas de|recomiend\w*|recomen\w*|sugier\w*|"
    r"recuerdame (?:a|llamar)|(?:crea|anade|agrega|programa|cancela|borra|"
    r"elimina|aplaza|mueve|cambia|enciende|apaga|avisa(?:me)?|reserva|anota|guarda)\b|"
    r"dame (?:ideas|consejos)|que (?:puedo|podria) (?:cocinar|preparar|hacer|cenar)|como (?:puedo|podria) |no (?:quiero|consultes|mires|busques|leas)|y (?:dime|pon|mira|lee|consulta))\b"
)
DATE_WORD = re.compile(
    r"\b(pasado manana|la semana que viene|la proxima semana|esta semana|mi semana|"
    r"fin de semana|ultimos (?:7|siete|30|treinta) dias|este mes|ayer|hoy|manana|ahora|"
    r"lunes|martes|miercoles|jueves|viernes|sabado|domingo)\b"
)
PERIOD = {
    "pasado manana": "day_after_tomorrow",
    "manana": "tomorrow",
    "hoy": "today",
    "ahora": "now",
    "ayer": "yesterday",
    "la semana que viene": "next_week",
    "la proxima semana": "next_week",
    "esta semana": "week",
    "mi semana": "week",
    "fin de semana": "weekend",
    "este mes": "month",
    "ultimos 7 dias": "last7",
    "ultimos siete dias": "last7",
    "ultimos 30 dias": "last30",
    "ultimos treinta dias": "last30",
    "miercoles": "miércoles",
    "sabado": "sábado",
}
WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
PERIODS = {
    "weather.current": {"now", "today", "tomorrow", "day_after_tomorrow", *WEEKDAYS},
    "calendar.agenda": {
        "today",
        "tomorrow",
        "day_after_tomorrow",
        "week",
        "weekend",
        "next_week",
        *WEEKDAYS,
    },
    "news.headlines": {"today", "yesterday", "week", "month", "last7", "last30"},
}


def compound_request(text: str) -> bool:
    plain = action_text(text)
    linked = re.search(r"\b(?:y|ademas|tambien|luego)\b", plain)
    actions = re.findall(
        r"\b(?:enciende|apaga|prende|pon|anade|agrega|incluye|sube|baja|abre|cierra|activa|desactiva|"
        r"ajusta|programa|cancela|guarda|anota|mueve|reserva|reproduce)\b",
        plain,
    )
    secondary = re.search(
        r"\b(?:dime|consulta|lee|busca|mira|que|quien|cuando|donde|cuanto|como|"
        r"por que|explica|recomiend\w*|noticias|tiempo|agenda|sensor)\b",
        plain,
    )
    return bool(linked and (len(actions) > 1 or (actions and secondary)))


def other_task(text: str) -> bool:
    plain = action_text(text)
    # Una petición enlazada se reserva al planificador; no se reduce a una lectura aislada.
    if compound_request(text):
        return False
    if OTHER_TASK.search(plain):
        return True
    # «Recuérdame qué ...» recupera un dato. «Recuérdame que ...» puede pedir
    # un aviso futuro; no convertirlo en una lectura porque mencione el tiempo.
    return bool(
        re.search(r"\brecu[eé]rdame que\b", text, re.I)
        and not re.search(CUES["memory.list"], plain)
    )


def read_hint(text: str) -> str | None:
    plain = action_text(text)
    if (
        len(plain) > 400
        or other_task(text)
        or compound_request(text)
        or re.search(r"\b(?:cuanto tiempo|tiempo tarda|tiempo dura)\b", plain)
    ):
        return None
    # Las preguntas prácticas sobre ropa para salir y disponibilidad de una
    # persona necesitan un dato externo aunque no nombren la herramienta.
    dated = DATE_WORD.search(plain)
    if (dated or re.search(r"\b(?:al salir|salgo|para salir)\b", plain)) and re.search(
        r"\b(?:abrig\w*|manga (?:corta|larga)|chubasquero|chaqueta|dan agua)\b", plain
    ):
        return "weather.current"
    if dated and re.search(
        r"\b(?:tengo|tendre|estoy|estare)\b.*\b(?:libre|ocupad[oa]|despejad[oa]|hueco)\b", plain
    ):
        return "calendar.agenda"
    matches = [name for name, cue in CUES.items() if re.search(cue, plain)]
    return matches[0] if len(matches) == 1 else None


def weather_evidence(text: str) -> bool:
    """A current request must contain evidence, not merely a model-selected domain."""
    plain = action_text(text)
    if re.search(CUES["weather.current"], plain):
        return True
    if re.fullmatch(r"(?:el )?tiempo", plain.strip(" .¿?¡!")):
        return True
    return bool(
        re.search(r"\b(?:abrig\w*|manga (?:corta|larga)|chaqueta|dan agua|frio|calor|soleado|nublado)\b", plain)
        and re.search(r"\b(?:hoy|manana|fuera|salir|salgo|hace|hara|llevar|llevo)\b", plain)
    )


def span_after(text: str, prefix: str) -> str:
    """Extrae un fragmento literal respetando los acentos de nombres y temas."""
    plain = action_text(text)
    match = re.search(prefix, plain)
    if not match:
        return ""
    tail = text[match.end() :].strip(" ,")
    tail = re.split(
        r"[?¿!.;:]|,\s*(?:¿|qué|que|por favor)|\s+(?:por favor|si (?:llueve|hace)|(?:el |este )?(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo))\b",
        tail,
        maxsplit=1,
        flags=re.I,
    )[0]
    date = DATE_WORD.search(action_text(tail))
    if date:
        tail = tail[: date.start()]
    return re.sub(r"\s+(?:para|de|el|este|la)$", "", tail.strip(" ,¿?!.:")).strip(" ,")


def explain(tool: str) -> Proposal:
    text = {
        "weather.current": "¿Para qué localidad y día quieres la previsión?",
        "calendar.agenda": "¿Qué día o periodo quieres consultar en tu agenda?",
        "news.headlines": "¿Sobre qué tema y de qué periodo quieres las noticias?",
        "memory.list": "¿Qué dato de tu memoria quieres recuperar?",
    }[tool]
    return Proposal("assistant.clarify", {"text": text})


def bind_read(tool: str, text: str, *, extracted: str | None = None) -> Proposal | None:
    raw = strip_courtesy(" ".join(unicodedata.normalize("NFC", text).strip(" .¿?¡!").split()))
    plain = action_text(raw)
    part = (
        re.search(r"\b(?:esta|esa|(?:por |a |de )?la) (tarde|noche|manana)\b", plain)
        if tool in {"weather.current", "calendar.agenda"}
        else None
    )
    if part:
        raw = (raw[: part.start()] + raw[part.end() :]).strip(" ,")
        plain = action_text(raw)
    specific = None
    if tool == "calendar.agenda" and (match := CALENDAR_DATE.search(plain)):
        try:
            specific = calendar_day(match)
        except ValueError:
            return explain(tool)
        raw = (raw[: match.start()] + " " + raw[match.end() :]).strip()
        plain = action_text(raw)
        if CALENDAR_DATE.search(plain) or DATE_WORD.search(plain):
            return explain(tool)
    dates = [PERIOD.get(m[1], m[1]) for m in DATE_WORD.finditer(plain)]
    if tool != "memory.list" and (
        len(set(dates)) > 1
        or re.search(
            r"\b(?:\d{1,2}[/-]\d{1,2}|\d+ de \w+|dentro de|semana pasada|mes pasado|"
            r"proximo mes|proximos \d+|entre .+ y |a las \d+)\b",
            plain,
        )
    ):
        return explain(tool)
    period = dates[0] if dates else ""
    if period == "now" and tool in {"news.headlines", "calendar.agenda"}:
        period = "today"
    if period and tool in PERIODS and period not in PERIODS[tool]:
        return explain(tool)
    args: dict[str, Any] = {"period": period} if period and tool in PERIODS else {}
    if part:
        if period in {"week", "weekend", "next_week"}:
            return explain(tool)
        args["daypart"] = {"tarde": "afternoon", "noche": "evening", "manana": "morning"}[part[1]]
        args.setdefault("period", "today")
    if tool == "weather.current":
        value = (
            extracted
            if extracted is not None
            else span_after(
                raw, r"\b(?:en|por(?! favor\b)|hacia|desde|viajo a|voy(?: manana)? a)\s+"
            )
        )
        if extracted is None and not value:
            # Una frase libre sin preposición puede empezar por un topónimo. Solo
            # usamos la casa cuando todos los términos restantes son meteorológicos.
            words = set(re.findall(r"[a-z]+", plain))
            known = set(
                "que me llevo necesito el la los las un una de hace hara va a llover llovera llueve lluvia frio calor fresco sol salir hay hoy ahora manana pasado paraguas impermeable temperatura temperaturas maxima minima dan pronostico prevision tiempo clima aqui casa esta tarde noche por si se espera viento como estara estare deberia llevar tengo coger sacar hay para y buen mal".split()
            )
            if words - known:
                return None
        if value and extracted is None:
            # «En tren a ...» y «en manga corta por ...» describen el modo antes del lugar.
            # Dos destinos separados por una conjunción no son una única localidad.
            if re.search(r"\b(?:o|y|hasta) (?:en |por |a )?", action_text(value)):
                return explain(tool)
            inner = list(re.finditer(r"\s+(?:por|hacia|en|a)\s+", value, re.I))
            if inner:
                if value[: inner[0].start()][:1].isupper():
                    return None
                value = value[inner[-1].end() :].strip()
        if value and action_text(value) not in {"casa", "mi casa", "aqui", "mi ciudad"}:
            if not re.fullmatch(r"[^\W\d_][\w .,'’-]{0,79}", value) or re.search(
                r"\b(?:si|voy|va|que|tengo|tendra|hara|estara|hace|soplara|sopla|llovera|llueve|paraguas|impermeable|por favor|esta tarde|la tarde|la noche|la manana|la calle|encuentro)\b",
                action_text(value),
            ):
                return None
            args["location"] = re.sub(
                r"^(?:la ciudad|el municipio|la localidad) de ", "", value, flags=re.I
            )
        args.setdefault(
            "period",
            "today"
            if re.search(
                r"\b(?:hara|dan|paraguas|impermeable|pronostico|prevision|llovera|clima|va a estar)\b",
                plain,
            )
            else "now",
        )
    elif tool == "calendar.agenda":
        if specific:
            args.pop("period", None)
            args["date"] = specific
        value = (
            extracted
            if extracted is not None
            else span_after(raw, r"\b(?:con|sobre)\s+(?!quien\b)")
        )
        if value and not re.search(
            r"\b(?:alguien|quien|tengo|puedo|podre|cualquiera)\b", action_text(value)
        ):
            args["query"] = value
        if re.search(r"\b(?:proxim[oa]|primer[ao]?|siguiente)\s+(?:cita|evento|reunion)\b", plain):
            args["limit"] = 1
    elif tool == "news.headlines":
        value = (
            extracted
            if extracted is not None
            else span_after(
                raw,
                r"\b(?:sobre|acerca de|en(?! la prensa\b)|(?:prensa|periodicos) de|mundo del?)\s+",
            )
        )
        if value:
            value = re.sub(
                r"^(?:el mundo|el sector|el tema) (?:de la |del? )", "", value, flags=re.I
            )
            args["topic"] = value
        elif extracted is None:
            return None
    elif tool == "memory.list":
        value = (
            extracted
            if extracted is not None
            else span_after(
                raw,
                r"\b(?:sobre|acerca de|de (?:cual (?:es|era) )?|(?:cual (?:es|era)|como se llama)\s+)\s*",
            )
        )
        args = {"query": value or raw[:80]}
    else:
        return None
    if any(isinstance(v, str) and len(v) > (100 if k == "topic" else 80) for k, v in args.items()):
        return None
    return Proposal(tool, args)


async def resolve_read(
    engine,
    text: str,
    hint: str | None,
    context: str,
    *,
    timings: dict | None = None,
    chooser=None,
) -> tuple[Proposal | None, str, int]:
    """Laya selecciona el dominio. El ejecutor solo recibe lecturas y valores de la petición."""
    if other_task(text) or len(text) > 400:
        return None, "", 0
    laya = engine.laya
    selected = None
    if laya and laya.installed:
        # La pista léxica solo sirve como fallback. Laya siempre puede escoger entre
        # todos los dominios de lectura, razonar o ceder el turno a otra ruta.
        options = dict(READS)
        question = "¿Qué lectura pide explícitamente el mensaje actual? Si no pide ninguna, elige reason u other."
        candidates = {
            **options,
            "reason": "razonar o responder con conocimiento local, sin consultar Internet",
            "other": "sensores o acciones de casa, petición múltiple, otra intención, palabra aislada o mensaje incompleto; no forzar una lectura",
        }
        selected = (
            await chooser(question, candidates)
            if chooser
            else await choose_laya(laya, context, question, candidates, timings)
        )
    if selected == "reason":
        return Proposal("assistant.reason", {}), "Laya", 0
    if selected == "other":
        # Una pista léxica no puede imponerse a la decisión explícita de Laya.
        return None, "Laya", 0
    domain = selected if selected in READS else hint if selected is None else None
    # Una elección del clasificador no es evidencia suficiente para consultar.
    # Conserva la lectura semántica de preguntas indirectas, pero no ejecutes
    # meteorología sin evidencia explícita o una continuación ya validada.
    spoken_question = re.search(
        r"\b(?:que|quien|cuando|donde|cuanto|como|puedes|podrias|quisiera|necesito|dime)\b",
        action_text(text),
    )
    weather_supported = weather_evidence(text)
    if domain == "weather.current" and not weather_supported and not (
        text.rstrip().endswith("?") or spoken_question
    ):
        return None, "Laya" if selected else "", 0
    if not domain and not (text.rstrip().endswith("?") or spoken_question):
        return None, "", 0
    label = (
        "Laya"
        if selected == domain and domain
        else "Fallback determinista"
        if domain
        else "Selector doméstico"
    )
    if (
        domain
        and (domain != "weather.current" or weather_supported)
        and (bound := bind_read(domain, text))
        and (
            hint
            or (
                not hasattr(engine.model or engine.research_model, "extract_read")
                and selected == domain
                and domain in {"weather.current", "calendar.agenda"}
                and (
                    bound.args.get("location")
                    or bound.args.get("period") not in {None, "now", "today"}
                )
            )
        )
    ):
        return bound, label, 0
    model_turns = 0
    # Para expresiones libres un segundo lector local puede identificar el fragmento
    # literal. No tiene acceso a herramientas, historial, credenciales ni Internet.
    model = engine.model or engine.research_model
    if hasattr(model, "extract_read"):
        lock = engine.research_lock if model is engine.research_model else engine.inference_lock
        fallback_started = time.perf_counter()
        try:
            async with asyncio.timeout(16), lock:
                model_turns = 1
                item = await model.extract_read(text, hint)
            if compound_request(text) and item.get("kind") in READS:
                return None, "Qwen fallback: composite", model_turns
            if item.get("kind") == "weather.current" and not weather_supported:
                return (
                    Proposal("assistant.clarify", {
                        "text": "¿Te refieres a la previsión meteorológica? Indica la localidad y el día."
                    }),
                    "Lector local",
                    model_turns,
                )
            if hint is None and item.get("kind") in READS:
                if selected in READS and selected != item["kind"]:
                    return (
                        Proposal(
                            "assistant.clarify",
                            {"text": f"¿Quieres {READS[selected]} o {READS[item['kind']]}?"},
                        ),
                        "Lector local",
                        model_turns,
                    )
                domain = item["kind"]
            if item.get("kind") in FALLBACK_INTENTS:
                return None, f"Qwen fallback: {item['kind']}", model_turns
            if item.get("kind") == "other":
                return (explain(hint) if hint else None), label, model_turns
            value = item["value"]
            if (
                domain in READS
                and item.get("kind") == domain
                and isinstance(value, str)
                and (not value or value.casefold() in text.casefold())
                and (
                    value
                    or not re.search(r"\b(?:en|por|hacia|desde|para)\s+\w+", action_text(text))
                    or domain != "weather.current"
                )
            ):
                return (
                    bind_read(domain, text, extracted=value) or explain(domain),
                    "Lector local",
                    model_turns,
                )
        except (TimeoutError, OSError, ValueError, TypeError, KeyError, AttributeError):
            pass
        finally:
            if timings is not None:
                timings["fallback_ms"] = timings.get("fallback_ms", 0.0) + (
                    time.perf_counter() - fallback_started
                ) * 1000
    return (explain(domain) if domain in READS else None), label, model_turns


def continuation(text: str, previous: Proposal | None) -> Proposal | None:
    if not previous:
        return None
    raw = text.strip(" ¿?¡!.")
    phrase = action_text(raw)
    date = DATE_WORD.fullmatch(re.sub(r"^(?:y )?(?:(?:el|este|para el|para) )?", "", phrase))
    if date and previous.tool in PERIODS:
        period = PERIOD.get(date[1], date[1])
        if period not in PERIODS[previous.tool]:
            return explain(previous.tool)
        return Proposal(previous.tool, {**previous.args, "period": period})
    prefix = {
        "weather.current": r"y (?:en|para) ",
        "news.headlines": r"y (?:sobre|de|en) ",
        "memory.list": r"y (?:sobre|de) ",
    }.get(previous.tool)
    if prefix and (lead := re.match(prefix, phrase)) and not other_task(text):
        value = raw[lead.end() :].strip()
        if not re.fullmatch(r"[\wÀ-ÿ][\wÀ-ÿ '’-]{0,70}", value) or re.search(
            r"\b(?:si|y|como|que|cuando)\b", action_text(value)
        ):
            return None
        field = {"weather.current": "location", "news.headlines": "topic", "memory.list": "query"}[
            previous.tool
        ]
        if DATE_WORD.search(action_text(value)):
            return bind_read(previous.tool, raw)
        return Proposal(previous.tool, {**previous.args, field: value})
    return None
