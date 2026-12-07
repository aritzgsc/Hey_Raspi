"""Cantidades habladas. Solo se aceptan segmentos completos."""

import re
from decimal import Decimal

from heyraspi.core.router import NUMBER, action_text, spoken_int

HUNDREDS = dict(
    zip(
        "ciento doscientos trescientos cuatrocientos quinientos seiscientos setecientos ochocientos novecientos".split(),
        range(100, 1000, 100),
        strict=True,
    )
)


def _small(text: str) -> int:
    head, _, rest = text.partition(" ")
    if head in HUNDREDS:
        if rest and re.fullmatch(NUMBER, rest) and 0 < spoken_int(rest) < 100:
            return HUNDREDS[head] + spoken_int(rest)
        if not rest and head != "ciento":
            return HUNDREDS[head]
    if re.fullmatch(NUMBER, text) and spoken_int(text) < 1000:
        return spoken_int(text)
    raise ValueError


def _integer(text: str) -> int:
    total = 0
    for marker, factor in [(r"millones|millon", 1000000), ("mil", 1000)]:
        parts = re.split(r"\b(?:" + marker + r")\b", text)
        if len(parts) == 2:
            group, text = map(str.strip, parts)
            n = _small(group or ("uno" if factor == 1000 else ""))
            if not n:
                raise ValueError
            total += n * factor
    return total + (_small(text) if text else 0)


def number(text: str) -> Decimal | None:
    text = action_text(text)
    if not text or len(text) > 180:
        return None
    if re.fullmatch(r"-?\d{1,12}(?:[.,]\d{1,8})?", text):
        return Decimal(text.replace(",", "."))
    sign = -1 if text.startswith("menos ") else 1
    text = text.removeprefix("menos ")
    try:
        for suffix, part in [(" y medio", ".5"), (" y media", ".5"), (" y cuarto", ".25")]:
            if text.endswith(suffix):
                return sign * (Decimal(_integer(text.removesuffix(suffix))) + Decimal(part))
        first, sep, last = text.partition(" coma ")
        value = Decimal(_integer(first))
        if sep:
            digits = last.split()
            if len(digits) <= 8 and all(
                re.fullmatch(NUMBER, d) and spoken_int(d) < 10 for d in digits
            ):
                fraction = "".join(str(spoken_int(d)) for d in digits)
            else:
                fraction = str(_small(last))
            value += Decimal("0." + fraction)
        return sign * value
    except ValueError:
        return None


UNIT = re.compile(r"(?<![a-z])(?:horas?|minutos?|segundos?|min|h|s)(?!\w)")
SECONDS_PER = {"h": 3600, "m": 60, "s": 1}


def duration(text: str) -> int | None:
    phrase = action_text(text)
    if len(phrase) > 180:
        return None
    units = list(UNIT.finditer(phrase))
    if not units or len({match[0][0] for match in units}) != len(units):
        return None

    total = Decimal(0)
    start = 0
    modifier = phrase[units[-1].end() :]
    if modifier not in {"", " y medio", " y media", " y cuarto"}:
        return None
    for i, unit in enumerate(units):
        part = phrase[start : unit.start()].strip()
        if i:
            part = part.removeprefix("y ").strip()
        if not part and len(units) > 1:
            return None
        if part in {"medio", "media"}:
            count = Decimal("0.5") if not modifier or i < len(units) - 1 else None
        else:
            amount = (part or "un") + (modifier if i == len(units) - 1 else "")
            count = number(amount)
        if count is None or count < 0:
            return None
        total += count * SECONDS_PER[unit[0][0]]
        start = unit.end()
    return int(total) if 0 < total <= 86400 and total == int(total) else None
