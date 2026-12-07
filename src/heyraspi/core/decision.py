# SPDX-License-Identifier: CC0-1.0
"""Selector doméstico en español. El corpus y el clasificador se distribuyen bajo CC0.

Un vecino más próximo por clase, con similitud coseno TF-IDF. Los ejemplos se
ajustan una vez en memoria. La puntuación es una similitud, no una probabilidad.
Para ejecutar una acción se exige además que todos sus argumentos estén ligados
a la petición y que su alcance esté completamente resuelto.
"""

import math
import re
from collections import Counter
from functools import lru_cache
from typing import Any

from heyraspi.core.calculator import parse_math_request
from heyraspi.core.models import Proposal
from heyraspi.core.router import (
    GENERIC_LIGHT,
    NUMBER,
    PREFIX,
    ROOM_ALIASES,
    action_text,
    normalize,
    remember_request,
    route,
)

DIRECT_PATTERNS = {
    "calendar.agenda": r"(?:(?:abre|lee|dime|consulta|muestra(?:me)?|ensename) )?(?:(?:mi|la|el) )?(?:agenda|calendario|proximas citas)|que (?:tengo en (?:el|mi) calendario|citas tengo|hay en mi agenda)",
    "stocks.quote": r"(?:a cuanto cotiza |cuanto (?:vale|cuesta) (?:una )?accion de |cotizacion (?:de |del )?)(?P<symbol>[a-z][a-z0-9.-]{0,12})",
    "media.play": r"(?:pon(?:me)?|reproduce|quiero escuchar) (?:la |algo de )?(?:musica|cancion)(?: (?:de )?(?P<query>[\w -]{1,80}))?",
    "memory.remember": r"(?:recuerda|guarda|anota) que (?P<text>.+)",
    "memory.forget": r"(?:olvida|borra|elimina) (?:el )?recuerdo (?:numero |n[º°] ?)?(?P<id>[1-9]\d{0,8})",
    "timer.cancel": r"(?:cancela|elimina) (?:el )?temporizador (?P<id>[a-z0-9_-]{4,80})",
}
DIRECT_MEANING = {
    "system.greeting": "saludar al asistente",
    "math.calculate": "resolver una operación matemática o aritmética",
    "system.capabilities": "consultar funciones del asistente",
    "lights.set": "cambiar el estado de una luz",
    "sensor.read": "leer un sensor de la casa",
    "timer.set": "programar un temporizador",
    "timer.list": "listar temporizadores",
    "timer.cancel": "cancelar un temporizador identificado",
    "memory.list": "consultar recuerdos personales",
    "memory.remember": "guardar un recuerdo",
    "memory.forget": "borrar un recuerdo identificado",
    "media.play": "reproducir música",
    "media.stop": "detener la música",
    "shopping.list": "consultar la lista de la compra",
    "shopping.add": "añadir productos a la lista de la compra",
    "shopping.check": "marcar productos como comprados en la lista",
    "calendar.agenda": "leer mis próximas citas",
    "stocks.quote": "consultar la cotización de una acción",
    "weather.current": "consultar el tiempo meteorológico",
    "news.headlines": "leer titulares de noticias",
    "web.search": "buscar información en internet",
}


READ_TOPICS = {
    "timer.list": r"temporizadores|cuentas atras",
    "memory.list": r"mis recuerdos|mi memoria|preferencias guardadas",
    "calendar.agenda": r"mi agenda|en mi calendario|proximas citas",
    "system.capabilities": r"tus funciones|tus capacidades|puedes hacer|sabes hacer|puedes ayudar",
}


def implicit_calendar(text: str) -> Proposal | None:
    """Candidato de lectura para Laya cuando la persona habla de sus planes."""
    phrase = action_text(text)
    match = re.fullmatch(
        r"(?:que me (?:espera|toca)|(?:tengo|me queda) (?:algo|algun compromiso|algun plan)"
        r"(?: (?:previsto|pendiente|programado|apuntado))?|como (?:tengo|se presenta) (?:mi|el) dia)"
        r"(?: (?:para )?(hoy|manana|pasado manana|esta semana))?",
        phrase,
    )
    if not match:
        return None
    period = {
        "manana": "tomorrow",
        "pasado manana": "day_after_tomorrow",
        "esta semana": "week",
    }.get(match[1] or "", "today")
    return Proposal("calendar.agenda", {"period": period})


def reading_options(text: str) -> dict[str, str]:
    phrase = action_text(text)
    if len(phrase) > 140 or not re.fullmatch(r"[a-z0-9 ]+", phrase):
        return {}
    intro = re.match(
        r"(?:podrias (?:mostrarme|decirme)|me (?:dices|ensenas|muestras|puedes decir)|quisiera (?:ver|consultar)|quiero (?:ver|consultar)|muestrame|ensename|dime|que tengo|cuales son|hay) ",
        phrase,
    )
    if not intro:
        return {}
    # Solo admitimos modificadores de listado. Una fecha, persona o filtro adicional
    # cambia el alcance y necesita el agente con contexto.
    tail = phrase[intro.end() :]
    options = {}
    for tool, pattern in READ_TOPICS.items():
        for match in re.finditer(r"\b(?:" + pattern + r")\b", tail):
            modifiers = (tail[: match.start()] + " " + tail[match.end() :]).split()
            if all(
                word
                in {
                    "todos",
                    "todas",
                    "los",
                    "las",
                    "mis",
                    "tengo",
                    "que",
                    "hay",
                    "pendientes",
                    "activos",
                    "activas",
                    "guardados",
                    "guardadas",
                    "ahora",
                }
                for word in modifiers
            ):
                options[tool] = DIRECT_MEANING[tool]
    return options


def direct_candidate(text: str, entities: dict) -> Proposal | None:
    """Liga todos los argumentos antes de presentar la alternativa a Laya."""
    if remembered := remember_request(text):
        return remembered
    if basic := decide(text, entities):
        return basic
    if expression := parse_math_request(text):
        return Proposal("math.calculate", {"expression": expression})
    phrase = action_text(text)
    if len(phrase) > 180 or re.search(
        r"\b(?:y|o|si|luego|cuando|excepto|pero|sin|no)\b|[,;!?]", phrase
    ):
        return None
    for tool, pattern in DIRECT_PATTERNS.items():
        match = re.fullmatch(pattern, phrase)
        if not match:
            continue
        args: dict[str, Any] = {k: v for k, v in match.groupdict().items() if v is not None}
        if tool == "memory.remember":
            original = re.fullmatch(r"(?:recuerda|guarda|anota) que (.+)", text.strip(), re.I)
            if not original:
                return None
            args["text"] = original[1]
        if tool == "memory.forget":
            args["id"] = int(args["id"])
        if tool == "timer.cancel" and not re.fullmatch(r"[a-f0-9]{8,32}", args["id"]):
            return None
        if tool == "stocks.quote":
            aliases = {"apple": "AAPL", "microsoft": "MSFT", "tesla": "TSLA", "nvidia": "NVDA"}
            symbol = aliases.get(args["symbol"]) or text.strip(" ¿?!.").split()[-1]
            if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", symbol):
                return None
            args["symbol"] = symbol
        return Proposal(tool, args)
    return None


EXAMPLES = {
    "system.greeting": (
        "hola",
        "buenos días",
        "buenas tardes",
        "buenas noches",
        "buenas",
        "qué tal",
    ),
    "system.capabilities": (
        "qué puedes hacer",
        "cuáles son tus funciones",
        "qué funciones tienes",
        "qué herramientas tienes disponibles",
        "para qué sirves",
        "en qué me puedes ayudar",
        "ayuda",
        "qué sabes hacer",
        "qué opciones tengo",
        "muéstrame tus capacidades",
    ),
    "timer.list": (
        "mis temporizadores",
        "lista de temporizadores",
        "qué temporizadores tengo",
        "enséñame los temporizadores",
        "hay temporizadores activos",
        "cuántos temporizadores hay",
        "dime mis temporizadores pendientes",
        "muéstrame las cuentas atrás activas",
    ),
    "memory.list": (
        "mis recuerdos",
        "qué recuerdas de mí",
        "muéstrame mis recuerdos",
        "qué recuerdos tienes",
        "dime mis recuerdos guardados",
        "lista mis preferencias guardadas",
        "qué tienes guardado sobre mí",
        "qué has guardado en mi memoria",
    ),
    "timer.set": (
        "pon un temporizador de cinco minutos",
        "programar un temporizador de dos horas",
        "avísame dentro de tres minutos",
        "avísame en unos segundos",
        "inicia una cuenta atrás",
        "temporizador de noventa segundos",
        "crea un temporizador",
        "programa una cuenta atrás",
    ),
    "lights.set": (
        "enciende la luz del salón",
        "prende la lámpara de la cocina",
        "apaga la lámpara",
        "apagar la luz del dormitorio",
        "encender la luz",
        "ajusta la luz al 50 %",
        "pon la luz de la cocina al 10 %",
        "sube la luz al 80 por ciento",
        "ilumina el salón",
        "apagues la luz",
        "enciendas la lámpara",
    ),
    "sensor.read": (
        "qué temperatura hay en la cocina",
        "dime la temperatura del salón",
        "qué humedad hay en el salón",
        "cuántos grados hace en la habitación",
        "dime la humedad de la cocina",
        "lee el sensor de la cocina",
        "temperatura del salón",
        "humedad en la habitación",
    ),
    "media.stop": (
        "para la música",
        "detén la música",
        "pausa la música",
        "quita la música",
        "parar la reproducción",
        "detener la música",
        "silencia la música",
    ),
    "other": (
        "dime las noticias",
        "pon música",
        "qué temperatura hará fuera mañana",
        "busca en internet",
        "explícame cómo funciona",
        "cancela el temporizador",
        "qué tiempo hace",
        "borra un recuerdo",
        "recuerda que me gusta",
        "qué es una lámpara",
        "cómo configuro un temporizador",
    ),
}


def _features(words: list[str]) -> set[str]:
    return {*words, *(f"{left} {right}" for left, right in zip(words, words[1:], strict=False))}


@lru_cache(maxsize=1)
def _fit() -> tuple[dict[str, float], dict[str, list[dict[str, float]]], dict[str, set[str]]]:
    vectors: dict[str, list[set[str]]] = {}
    vocabulary: dict[str, set[str]] = {}
    frequency: Counter[str] = Counter()
    for label, examples in EXAMPLES.items():
        tokens = [normalize(example).split() for example in examples]
        vocabulary[label] = set().union(*tokens)
        vectors[label] = [_features(words) for words in tokens]
        for features in vectors[label]:
            frequency.update(features)
    size = sum(map(len, vectors.values()))
    idf = {term: 1 + math.log((size + 1) / (freq + 1)) for term, freq in frequency.items()}
    # Vectores unitarios: al precomputarlos la inferencia solo necesita productos escalares.
    fitted: dict[str, list[dict[str, float]]] = {}
    for label, rows in vectors.items():
        fitted[label] = []
        for row in rows:
            norm = math.sqrt(sum(idf[f] ** 2 for f in row))
            fitted[label].append({f: idf[f] / norm for f in row})
    return idf, fitted, vocabulary


def _classify(words: list[str]) -> str | None:
    idf, examples, _ = _fit()
    query = {feature: idf[feature] for feature in _features(words) if feature in idf}
    norm = math.sqrt(sum(weight * weight for weight in query.values()))
    if not norm:
        return None
    scores = []
    for label, vectors in examples.items():
        similarity = max(
            sum(weight * query.get(term, 0) for term, weight in vector.items()) / norm
            for vector in vectors
        )
        scores.append((similarity, label))
    (best, label), (second, _) = sorted(scores, reverse=True)[:2]
    if label == "other" or best < 0.36 or best - second < 0.07:
        return None
    return label


LIGHT_ORDER = re.compile(
    PREFIX + r"(?P<verb>enciende|encender|enciendas|prende|prender|apaga|apagar|apagues|"
    r"ilumina|ajusta|pon|sube|baja) (?P<target>.+?)(?: (?:a|al) (?P<value>"
    + NUMBER
    + r")\s*(?:%|por ciento))?"
)
SENSOR_QUERY = re.compile(
    r"(?:(?:dime|lee) (?:el |la )?|que |cuantos )?"
    r"(?:temperatura|humedad|grados|sensor)(?: hay| hace)? "
    r"(?:del?|en) (?:el |la )?(?P<target>.+)"
)
DEVICE_PREFIX = re.compile(
    r"^(?:(?:la |el )?(?:luz|lampara|sensor) (?:del? |en )"
    r"(?:la |el )?|(?:la |el ))"
)
MEDIA_ORDER = re.compile(
    PREFIX + r"(?:para|parar|deten|detener|pausa|quita|silencia) la (?:musica|reproduccion)"
)
GUARD = re.compile(r"[^\w %]|(?:^| )(?:no|nunca|sin|si|cuando|luego|excepto|salvo|pero)(?: |$)")


def _target(phrase: str, kind: str, entities: dict[str, dict[str, Any]]) -> str | None:
    target = DEVICE_PREFIX.sub("", phrase)
    generic = kind == "light" and GENERIC_LIGHT.fullmatch(phrase)
    found = []
    for key, item in entities.items():
        if item.get("class_") != kind:
            continue
        labels = {
            normalize(value).strip()
            for field in ("name", "device_id", "area")
            if isinstance(value := item.get(field), str) and value.strip()
        }
        labels.update(DEVICE_PREFIX.sub("", label) for label in tuple(labels))
        if generic or target in labels or ROOM_ALIASES.get(target) in labels:
            found.append(key)
    return found[0] if len(found) == 1 else None


def decide(text: str, entities: dict[str, dict[str, Any]]) -> Proposal | None:
    """Propone una sola herramienta o cede el turno al agente con contexto."""
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 180:
        return None
    phrase = action_text(text)
    phrase = re.sub(r"^(?:oye |hey )?raspi[, ]+|[, ]+raspi$", "", phrase)
    phrase = re.sub(r"^por favor[, ]+", "", phrase)
    if not phrase or GUARD.search(phrase):
        return None
    words = phrase.split()
    label = _classify(words)
    if not label:
        return None
    if label == "lights.set":
        match = LIGHT_ORDER.fullmatch(phrase)
        if not match or not (key := _target(match["target"], "light", entities)):
            return None
        # El parser compartido valida el verbo y el porcentaje. El selector anterior
        # ya ha exigido que el destino completo corresponda a una sola luz.
        bound = route(phrase, {key: entities[key]})
        if not bound or bound.tool != "device.set_state" or bound.args.get("value", 0) > 100:
            return None
        args = {k: v for k, v in bound.args.items() if k != "entity_id"}
        return Proposal(label, {"entity_ids": [key], "except_ids": [], **args})
    if label == "timer.set":
        timer = route(phrase, {})
        return (
            timer if timer and timer.tool == label and 1 <= timer.args["seconds"] <= 86400 else None
        )
    if label == "sensor.read":
        request = SENSOR_QUERY.fullmatch(phrase)
        key = _target(request["target"], "sensor", entities) if request else None
        return Proposal(label, {"entity_id": key}) if key else None
    if label == "media.stop":
        return Proposal(label, {}) if MEDIA_ORDER.fullmatch(phrase) else None
    # En lecturas personales y preguntas breves, cada palabra debe pertenecer al
    # vocabulario de esa intención. Los modificadores desconocidos pueden cambiar el alcance.
    vocabulary = _fit()[2][label]
    return Proposal(label, {}) if all(word in vocabulary for word in words) else None
