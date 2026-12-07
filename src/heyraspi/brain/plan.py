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
