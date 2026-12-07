"""Planes internos acíclicos. No se deserializan instrucciones del modelo."""

import operator
import re
from dataclasses import dataclass, field
from decimal import Decimal

from heyraspi.brain.numbers import number
from heyraspi.brain.readings import age, valid_measure
from heyraspi.core.models import Proposal
from heyraspi.core.router import action_text
from heyraspi.core.tools import TOOLS

OPS = {
    "gt": operator.gt,
    "ge": operator.ge,
    "lt": operator.lt,
    "le": operator.le,
    "eq": operator.eq,
    "ne": operator.ne,
}
COMPARISONS = {
    "supera": "gt",
    "sobrepasa": "gt",
    "es superior a": "gt",
    "es mayor que": "gt",
    "es mayor de": "gt",
    "esta por encima de": "gt",
    "es menor de": "lt",
    "es menor que": "lt",
    "es inferior a": "lt",
    "esta por debajo de": "lt",
    "baja de": "lt",
    "es al menos": "ge",
    "es mayor o igual que": "ge",
    "es menor o igual que": "le",
    "es como maximo": "le",
    "es igual a": "eq",
    "es distinta de": "ne",
    ">": "gt",
    ">=": "ge",
    "<": "lt",
    "<=": "le",
    "=": "eq",
}


@dataclass(frozen=True)
class Condition:
    source: int
    field: str
    op: str
    threshold: str

    def evaluate(self, receipt: dict) -> bool | None:
        data = receipt.get("device_state", {})
        elapsed = age(data) if "ts" in data else receipt.get("age_s")
        value = data.get(self.field)
        if receipt.get("state") != "APPLIED" or elapsed is None or not 0 <= elapsed <= 120:
            return None
        if not valid_measure(self.field, value):
            return None
        return OPS[self.op](Decimal(str(value)), Decimal(self.threshold))


def predicate(text: str, source: int) -> tuple[str, Condition] | None:
    if room_first := re.fullmatch(
        r"en (.+) (?:hay|hace) (mas|menos) de (.+ grados)", action_text(text)
    ):
        compare = "supera" if room_first[2] == "mas" else "es inferior a"
        text = f"temperatura en {room_first[1]} {compare} {room_first[3]}"
    pattern = "|".join(sorted(COMPARISONS, key=len, reverse=True))
    match = re.fullmatch(
        r"(?:la )?(temperatura|humedad) ((?:del?|en) .+?) ("
        + pattern
        + r") (.+?)(?:\s*(grados(?: celsius)?|°c|%|por ciento))?",
        action_text(text),
    )
    if not match:
        return None
    measure, room, comparison, amount, unit = match.groups()
    humidity = measure == "humedad"
    if unit and (unit in {"%", "por ciento"}) != humidity:
        return None
    threshold = number(re.sub(r"^(?:el|los) ", "", amount))
    if threshold is None or not (0 <= threshold <= 100 if humidity else -100 <= threshold <= 150):
        return None
    return measure + " " + room, Condition(
        source, "humidity" if humidity else "temperature", COMPARISONS[comparison], str(threshold)
    )


@dataclass
class Node:
    task: Proposal
    clause: str
    after: list[int] = field(default_factory=list)
    when: list[Condition] = field(default_factory=list)

    confirm: bool = False

    def resources(self) -> set[str]:
        args = self.task.args
        if "entity_id" in args:
            return {args["entity_id"]}
        if self.task.tool == "simulation.set":
            return set(args.get("fixtures", []))
        if self.task.tool == "lights.set":
            return set(args.get("entity_ids", [])) | {
                c["entity_id"] for c in args.get("changes", [])
            }
        return {self.task.tool.split(".")[0]}

    @property
    def writes(self) -> bool:
        spec = TOOLS[self.task.tool]
        return spec.get(
            "mutates",
            self.task.tool in {"timer.set", "timer.cancel", "memory.remember", "memory.forget"}
            or spec["risk"] > 0
            and self.task.tool
            not in {"calendar.agenda", "memory.list", "shopping.list", "timer.list"},
        )


class Clarify(ValueError):
    def __init__(
        self,
        text="No he podido identificar todas las tareas. ¿Puedes concretarlas?",
        state="NEEDS_INPUT",
        *,
        local_only=False,
    ):
        super().__init__(text)
        self.state = state
        self.local_only = local_only


# Conservar los nombres compuestos, las listas y las cantidades con «y».
CHECK_VERB = r"(?:dime|comprueba|mira)"
INDIRECT_READ = re.compile(r"^" + CHECK_VERB + r" si ")
HEAD = r"(?:¿|enciende|apaga|ilumina|sube|baja|ajusta|abre|cierra|pon(?:me)?|programa|calcula|dime|comprueba|mira|consulta|lee|busca|cancela|av[ií]same|a[nñ]ade|reproduce|det[eé]n|qu[eé]|est[aá]|(?:el )?tiempo|(?:la )?temperatura|(?:las )?noticias|(?:un )?temporizador)\b"
JOIN = re.compile(
    r"(?:,\s*(?:y\s+)?|\s+y\s+|\s*;\s*|\s+(?=luego |despu[eé]s ))(?:(?P<seq>luego|despu[eé]s|a continuaci[oó]n)\s+)?(?="
    + HEAD
    + r")",
    re.I,
)


def compile_plan(text: str, bind) -> list[Node]:
    nodes: list[Node] = []
    conditions: list[Condition] = []
    text = text.strip()
    if re.match(
        r"^(?:cuando|cada vez que|avisame si)\b", action_text(text)
    ) and not text.lstrip().lower().startswith(("¿cuándo", "cuándo")):
        raise Clarify(
            "Todavía no puedo vigilar una condición de forma permanente. Puedo comprobarla ahora.",
            "UNSUPPORTED",
        )
    suffix = re.fullmatch(r"((?:enciende|apaga|pon|sube|baja|ajusta) .+?) si (.+)", text, re.I)
    if suffix and not re.fullmatch(CHECK_VERB, action_text(JOIN.split(suffix[1])[-1])):
        text = "si " + suffix[2] + ", " + suffix[1]
    if re.match(r"^si\s", text, re.I):
        parts = re.split(
            r",\s*(?!\d)|\s+entonces\s+|\s+(?=(?:enciende|apaga|pon|baja|sube)\b)",
            text[3:],
            maxsplit=1,
            flags=re.I,
        )
        if len(parts) != 2:
            raise Clarify("¿Qué condición quieres comprobar y qué debo hacer si se cumple?")
        condition_text, text = parts
        text = re.sub(r"^entonces\s+", "", text, flags=re.I)
        for test in re.split(
            r"\s+y\s+(?=(?:la )?(?:temperatura|humedad))", condition_text, flags=re.I
        ):
            parsed = predicate(test, len(nodes))
            if not parsed:
                raise Clarify(
                    "No puedo verificar esa condición. Indica una medida, una estancia y un umbral."
                )
            clause, condition = parsed
            task = bind(clause, False)
            if not task or task.tool != "sensor.read":
                raise Clarify("Necesito un sensor identificado para comprobar esa condición.")
            nodes.append(Node(task, clause))
            conditions.append(condition)
    # Un topónimo adelantado pertenece a la misma lectura.
    prefix = re.fullmatch(r"en ([\w '-]+),\s*¿?(qu[eé] .+)", text, re.I)
    if prefix and not conditions:
        task = bind(text, True)
        if task and task.tool == "weather.current":
            return [Node(task, text)]
    pieces = JOIN.split(text)
    if len(pieces) > 15 or len(nodes) + (len(pieces) + 1) // 2 > 8:
        raise Clarify("Pide como máximo ocho tareas a la vez.")
    # El contenido de un recuerdo, una consulta o una cita no puede aportar órdenes.
    guarded = " ".join(INDIRECT_READ.sub("", action_text(piece)) for piece in pieces[::2])
    if len(pieces) > 1 and re.search(
        r'\b(?:recuerda|guarda|anota|busca|explica|ejemplo|no|nunca|sin|si|cuando)\b|["«»“”]',
        guarded,
    ):
        raise Clarify("Separa la orden del texto que quieres consultar o guardar.")
    barrier = list(range(len(nodes)))
    for i in range(0, len(pieces), 2):
        if i and pieces[i - 1]:
            barrier = list(range(len(nodes)))
        clause = pieces[i].strip()
        task = bind(clause, not nodes and len(pieces) == 1)
        if not task:
            if len(pieces) == 1 and not nodes:
                return []
            raise Clarify()
        confirm = task.tool == "assistant.confirm_light"
        if confirm:
            task = Proposal("lights.set", task.args)
        if task.tool.startswith("assistant."):
            raise Clarify(task.args.get("text", "Indica el nombre exacto del dispositivo."))
        node = Node(task, clause, list(barrier), conditions, confirm=confirm)
        if node.writes and INDIRECT_READ.match(action_text(clause)):
            raise Clarify("¿Qué estado quieres comprobar?")
        for j, previous in enumerate(nodes):
            if (node.writes or previous.writes) and node.resources() & previous.resources():
                if node.writes and previous.task == task:
                    raise Clarify("La misma acción aparece dos veces. ¿Quieres hacerla una vez?")
                if j not in node.after:
                    node.after.append(j)
        nodes.append(node)
    return nodes
