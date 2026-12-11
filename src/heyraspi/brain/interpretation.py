"""Interpretación local limitada a operaciones ligables al texto y al inventario."""

import asyncio
import re
import time
from dataclasses import dataclass

from heyraspi.brain.model_routing import laya_available, select_laya
from heyraspi.brain.numbers import duration, number
from heyraspi.brain.plan import COMPARISONS, Clarify, Condition, Node
from heyraspi.brain.receipts import interval
from heyraspi.core.models import Proposal
from heyraspi.core.router import action_text

COMPARE = {
    "superior": ("gt", "más de"),
    "inferior": ("lt", "menos de"),
    "como mínimo": ("ge", "al menos"),
    "como máximo": ("le", "como máximo"),
    "igual": ("eq", "exactamente"),
    "distinta": ("ne", "un valor distinto de"),
}
MEANINGS = {
    "encender": "encender la luz para que haya iluminación",
    "apagar": "apagar la luz para que quede oscuro",
    "estado de luz": "consultar si la luz está encendida o apagada",
    "temperatura": "consultar la temperatura actual medida por el sensor",
    "humedad": "consultar la humedad actual medida por el sensor",
    "temporizador": "crear una cuenta atrás y avisar al acabar el intervalo",
    "superior": "la medida debe ser estrictamente mayor que el límite",
    "inferior": "la medida debe ser estrictamente menor que el límite",
    "como mínimo": "la medida puede ser igual al límite o mayor",
    "como máximo": "la medida puede ser igual al límite o menor",
    "distinta": "la medida debe diferir del límite",
    "igual": "la medida debe coincidir exactamente con el límite",
    "otra": "una mención, un estado comunicado, una petición ambigua o una operación sin opción compatible",
}
BLOCK = re.compile(
    r'["«»“”;]|\b(?:no|nunca|jamas|excepto|salvo|sin|aunque|cada vez|cuando|ejemplo|imagina|supongamos|digamos|cita textual|hipotetic\w*|recuerda|busca|explica\w*|automatiz\w*|programacion|fahrenheit|kelvin|kelvins|luego|despues|mañana|manana|ayer|ojala)\b'
)
READ_REQUEST = re.compile(
    r"\b(?:dime|decirme|consult[ao]r?|comprueb[ae]|comprobar|lee|leer|mira|muestra|verifica|saber)\b"
)
UNITS = re.compile(r"(?<!\w)(grados?(?: celsius)?|°c|%|por ciento|minutos?|segundos?|horas?)(?!\w)")


def percentage_text(text):
    return re.sub(r"(?<=\d)%", " %", action_text(text))


def explicit_level(text):
    """Bind an absolute target value, never a relative change or an observed level."""
    plain = percentage_text(text)
    amount = quantity(plain)
    if not amount or amount[0] != "humidity":
        return None
    # Do not mistake a restriction or observed measurement for the new value.
    if re.search(r"\b(?:si|que (?:esta|este|tiene|tenia|marca|mide)|cuando|excepto|salvo)\b", plain):
        return None
    spans = (re.match(r"(?:(?:un|el)\s+)?(.+?)\s*(?:%|por ciento)(?!\w)", plain[prep.end():])
             for prep in re.finditer(r"\b(?:al|a|hasta|en)\s+", plain))
    if not any(match and number(match[1]) == amount[1] for match in spans):
        return None
    value = amount[1]
    if value != int(value):
        raise Clarify("Indica un porcentaje entero entre 0 y 100.")
    return int(value)


def mentions_percentage(text):
    return bool(re.search(r"%|\bpor ciento\b", percentage_text(text)))



def polite_request(text):
    """Una petición de cortesía puede llevar signos de interrogación."""
    match = re.match(
        r"^(?:me )?(?:puedes|podrias|harias el favor de|te importaria) ([a-z]+?(?:ar|er|ir))(?:me|nos|la|lo)?\b",
        text,
    )
    return bool(
        match
        and match[1]
        not in {
            "decir",
            "saber",
            "consultar",
            "mirar",
            "comprobar",
            "mostrar",
            "explicar",
            "ver",
            "contar",
            "indicar",
            "preguntar",
            "confirmar",
            "averiguar",
            "informar",
        }
    )


def mentions(text, entity):
    normalized = action_text(text)
    for field in ("plan_name", "name", "area"):
        name = action_text(entity.get(field) or "")
        if name and re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", normalized):
            return True
    return False


def quantity(clause):
    matches = list(UNITS.finditer(clause))
    if len(matches) != 1:
        return None
    match = matches[0]
    unit = match[1]
    tail = clause[match.end() :]
    fraction = re.match(r"^ y (?:medi[oa]|cuarto)\b", tail)
    modifier = fraction[0] if fraction else ""
    tail = tail[len(modifier) :]
    if re.match(r"^\s+(?:y|o)\b", tail):
        return None
    before = clause[: match.start()].split()
    for start in range(max(0, len(before) - 12), len(before)):
        amount = " ".join(before[start:])
        value = number(amount + modifier)
        if value is not None:
            # Una cantidad no ligada en el mismo predicado podría cambiar el umbral.
            rest = before[:start] + tail.split()
            if any(w not in {"un", "una"} and number(w) is not None for w in rest):
                return None
            if unit.startswith(("segundo", "minuto", "hora")):
                seconds = duration(amount + " " + unit + modifier)
                return ("seconds", seconds) if seconds else None
            field = "humidity" if unit in {"%", "por ciento"} else "temperature"
            low, high = (0, 100) if field == "humidity" else (-100, 150)
            return (field, value) if low <= value <= high else None
    return None


@dataclass
class Interpretation:
    nodes: list[Node]
    description: str
    # El dispositivo ha de seguir correspondiendo al mismo nombre al confirmar.
    bindings: tuple[tuple[str, str], ...]

    def valid(self, entities):
        for key, clause in self.bindings:
            candidates = [
                k
                for k, e in entities.items()
                if e.get("class_") == key.split(".", 1)[0] and mentions(clause, e)
            ]
            if candidates != [key]:
                return False
        return True


def explicit_comparison(text):
    # La sintaxis de un comparador explícito prevalece sobre la inferencia.
    for phrase in sorted(COMPARISONS, key=len, reverse=True):
        if re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text):
            return COMPARISONS[phrase]
    patterns = {
        "ge": r"al menos|como minimo",
        "le": r"a lo sumo|como maximo",
        "gt": r"(?:por )?encima de|mas de|(?:pasamos|pasa|pasara) de|(?:rebas|sobrepas|super)\w*",
        "lt": r"(?:por )?debajo de|menos de|(?:baja|bajamos|desciende) de",
    }
    for op, pattern in patterns.items():
        if re.search(r"\b(?:" + pattern + r")\b", text):
            return op
    return None


def parts(text):
    if not re.search(r"\bsi\b", text):
        return "", text
    if len(re.findall(r"\bsi\b", text)) != 1:
        return None
    prefix, _, conditional = text.partition("si ")
    if not prefix or prefix.strip() in {"solo", "solamente", "unicamente"}:
        clauses = re.split(r",\s*(?!\d)|\s+entonces\s+", conditional, maxsplit=1)
        if len(clauses) == 2:
            return tuple(clauses)
        # En una transcripción sin comas, una medida completa puede cerrar la premisa.
        clause = conditional
        units = list(UNITS.finditer(clause))
        if len(units) == 1:
            end = units[0].end()
            fraction = re.match(r"^ y (?:medi[oa]|cuarto)\b", clause[end:])
            end += len(fraction[0]) if fraction else 0
            action = clause[end:].strip()
            if action and not re.match(
                r"^(?:y|o|en|de|del|durante|con|a|por|antes|hasta|para)\b", action
            ):
                return clause[:end], action
    elif " si " in text:
        action, condition = text.split(" si ", 1)
        return condition, action
    return None


async def interpret(engine, session, text, progress):
    model = getattr(engine.model, "interpret", None)
    normalized = action_text(text)
    if (
        (not model and not laya_available(engine))
        or len(normalized) > 250
        or BLOCK.search(normalized)
    ):
        return None
    split = parts(normalized)
    if not split:
        return None
    premise, request = split
    entities = engine.gateway.entities

    def unique(clause, kind):
        ids = [
            key for key, e in entities.items() if e.get("class_") == kind and mentions(clause, e)
        ]
        return ids[0] if len(ids) == 1 else None

    measured = quantity(premise) if premise else None
    source = unique(premise, "sensor") if premise else None
    if premise and (not source or not measured or measured[0] == "seconds"):
        return None
    lamp = unique(request, "light")
    sensor = unique(request, "sensor")
    timed = quantity(request)
    options = []
    question = bool(
        "?" in text
        or "¿" in text
        or re.match(
            r"^(?:hay|esta|cuant[oa]\w*|sigue (?:encendida|apagada)|me dices|dime si|sabes si|por que|como)\b",
            normalized,
        )
    )
    question = question and not polite_request(normalized)
    asks_for_read = question or bool(READ_REQUEST.search(request))
    if timed and timed[0] == "seconds" and not premise and not lamp and not sensor and not question:
        options.append("temporizador")
    thermal = bool(re.search(r"\b(?:grados|temperatura|termometro)\b", request))
    moisture = bool(re.search(r"\b(?:humedad|higrometro)\b", request))
    if lamp and not timed and not (thermal or moisture):
        if not question:
            options.extend(["encender", "apagar"])
        if not premise and asks_for_read:
            options.append("estado de luz")
    if sensor and not premise and not timed and asks_for_read:
        if thermal or moisture:
            options.extend(
                k for k, wanted in (("temperatura", thermal), ("humedad", moisture)) if wanted
            )
        else:
            options.extend(["temperatura", "humedad"])
    if not options:
        return None
    fields = {"operacion": [*options, "otra"]}
    comparison_op = explicit_comparison(premise) if premise else None
    if premise and comparison_op is None:
        fields["comparacion"] = [*COMPARE, "otra"]
    payload = {"petición": request}
    if premise:
        payload["condición"] = premise

    def record_turn():
        session.routing_turns += 1

    result = {}
    if laya_available(engine):
        for field, labels in fields.items():
            value = await select_laya(
                engine,
                session,
                payload["petición" if field == "operacion" else "condición"],
                "¿Qué operación pide la persona?"
                if field == "operacion"
                else "¿Qué comparación pide la condición?",
                {label: MEANINGS[label] for label in labels},
            )
            if value is None:
                break
            if value == "otra":
                return None
            result[field] = value
        if set(result) == set(fields):
            session.routing["operation_selector"] = "laya"

    if set(result) != set(fields) and model:
        session.routing["operation_selector"] = "qwen"
        started = time.monotonic()
        try:
            async with asyncio.timeout(12), engine.inference_lock:
                if progress:
                    await engine.agent.notify(
                        session, "", [], progress, status="Estoy interpretando la petición."
                    )
                result = await model(payload, fields, on_turn=record_turn)
        except (ValueError, TypeError, TimeoutError, OSError):
            return None
        finally:
            session.timings["fallback_ms"] = (
                session.timings.get("fallback_ms", 0) + (time.monotonic() - started) * 1000
            )
    if (
        not isinstance(result, dict)
        or set(result) != set(fields)
        or any(result[k] not in allowed or result[k] == "otra" for k, allowed in fields.items())
    ):
        return None
    op = result["operacion"]
    if op == "temporizador":
        task = Proposal("timer.set", {"seconds": timed[1]})
        return Interpretation(
            [Node(task, request)], "crear un temporizador de " + interval(timed[1]), ()
        )
    if op in {"estado de luz", "temperatura", "humedad"}:
        key = lamp if op == "estado de luz" else sensor
        tool = "device.read" if op == "estado de luz" else "sensor.read"
        return Interpretation(
            [Node(Proposal(tool, {"entity_id": key}), op + " " + request)], "", ((key, request),)
        )
    direction = "on" if op == "encender" else "off"
    change = Proposal("lights.set", {"entity_ids": [lamp], "except_ids": [], "action": direction})
    entity = entities[lamp]
    label = entity.get("plan_name") or entity["name"]
    description = f"{op} «{label}»"
    binding = ((lamp, request),)
    if not premise:
        return Interpretation([Node(change, request)], description, binding)
    if not source or not measured:
        return None
    field, value = measured
    operator, comparison = next(
        (pair for pair in COMPARE.values() if pair[0] == comparison_op), (None, None)
    )
    if operator is None:
        operator, comparison = COMPARE[result["comparacion"]]
    measure, unit = ("temperatura", "°C") if field == "temperature" else ("humedad", "%")
    src = entities[source]
    label = src.get("plan_name") or src["name"]
    description += f" solo si la {measure} de «{label}» es {comparison} {value} {unit}"
    nodes = [
        Node(Proposal("sensor.read", {"entity_id": source}), measure + " " + premise),
        Node(change, request, [0], [Condition(0, field, operator, str(value))]),
    ]
    return Interpretation(nodes, description, binding + ((source, premise),))
