"""El modelo propone operaciones; los operandos proceden de la frase original."""

import ast
import asyncio
import json
import re
from collections import Counter
from decimal import Decimal

from heyraspi.brain.numbers import number
from heyraspi.core.router import action_text

TOKEN = re.compile(r"(?<!\w)-\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)?|[a-z]+")
REFERENCE = re.compile(r"\bq[1-8]\b")
GUARD = re.compile(r'["«»;]|\b(?:no|nunca|imagina|supongamos|ejemplo|recuerda|busca)\b')
OPERATIONS = {
    ast.Add: r"\+|\b(?:mas|sum\w*|anad\w*|aument\w*)\b",
    ast.Sub: r"-|\b(?:menos|rest\w*|quit\w*|descuent\w*|descont\w*)\b",
    ast.Mult: r"[*×]|\b(?:por|multipli\w*|veces)\b",
    ast.Div: r"[/÷]|\b(?:entre|dividi\w*|repart\w*)\b",
    ast.Pow: r"\*\*|\b(?:elev\w*|potencia)\b",
    ast.Mod: r"\b(?:resto|residuo|modulo)\b",
}
PERCENT = re.compile(r"%|\b(?:por ciento|porcentaje)\b")
MATH_COMMAND = re.compile(
    r"^(?:cuanto (?:es|da|sum\w*)|calcul\w*|sum\w*|rest\w*|multipli\w*|divid\w*|"
    r"repart\w*|(?:aplica|quita|anade)\s+.+?\s*(?:%|por ciento))\b|"
    r"^(?:aplica|quita|anade)\s+.+?%"
)
MACROS = {
    "percent": ("({a} / 100) * {b}", PERCENT),
    "decrement": ("{b} - ({a} / 100) * {b}", re.compile(OPERATIONS[ast.Sub])),
    "increment": ("{b} + ({a} / 100) * {b}", re.compile(OPERATIONS[ast.Add])),
}


SYMBOLS = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.Pow: "**",
    ast.Mod: "%",
}
POWERS = {
    "square": (2, re.compile(r"\bcuadrado\b")),
    "cube": (3, re.compile(r"\bcubo\b")),
}

SCHEMA = {
    "type": "object",
    "properties": {"formula": {"type": "string", "maxLength": 85}},
    "required": ["formula"],
    "additionalProperties": False,
}
PROMPT = (
    "Translate a Spanish arithmetic request into a formula using only the listed operand IDs "
    "exactly once each. Keep operand order faithful. Operators: +, -, *, /, %, ** and parentheses. "
    "Use percent(rate,base), increment(rate,base), decrement(rate,base), square(q1) or cube(q1) when applicable. "
    "Never calculate a result or add numbers. If the person did not ask for arithmetic or "
    'if their intent is unclear, return {"formula":""}.'
)


def operand_spans(text: str) -> dict[str, tuple[Decimal, int, int]]:
    tokens = list(TOKEN.finditer(text))
    found: dict[str, tuple[Decimal, int, int]] = {}
    i = 0
    previous_end = None
    while i < len(tokens) and len(found) < 9:
        start = tokens[i].start()
        adjacent = previous_end is not None and not text[previous_end:start].strip()
        if adjacent and tokens[i][0] == "menos":
            i += 1
            continue
        if adjacent and tokens[i][0].startswith("-"):
            start += 1
        for stop in range(min(i + 12, len(tokens)), i, -1):
            segment = text[start : tokens[stop - 1].end()]
            if segment not in {"un", "una"} and (value := number(segment)) is not None:
                previous_end = tokens[stop - 1].end()
                found[f"q{len(found) + 1}"] = value, start, previous_end
                i = stop
                break
        else:
            i += 1
    return found if len(found) <= 8 else {}


def constrained_formulas(parts: dict[str, tuple[Decimal, int, int]], text: str) -> list[str] | None:
    if len(parts) == 1:
        return [f"{name}(q1)" for name, (_, marker) in POWERS.items() if marker.search(text)]
    if len(parts) != 2:
        return None

    _, first_start, first_end = parts["q1"]
    _, second_start, second_end = parts["q2"]
    between = text[first_end:second_start].strip()
    wording = " ".join((text[:first_start], between, text[second_end:]))

    percents = list(PERCENT.finditer(text))
    if len(percents) > 1:
        return []
    if percents:
        percent = percents[0]
        rate = next(
            (
                key
                for key, (_, _, end) in parts.items()
                if end <= percent.start() and not text[end : percent.start()].strip()
            ),
            None,
        )
        if rate is None:
            return []
        base = "q2" if rate == "q1" else "q1"
        changes = [name for name in ("decrement", "increment") if MACROS[name][1].search(wording)]
        if len(changes) > 1:
            return []
        macro = changes[0] if changes else "percent"
        return [f"{macro}({rate},{base})"]

    explicit_division = re.fullmatch(r"entre|por|dividid[oa] (?:por|entre)|[/÷]", between)
    if re.search(OPERATIONS[ast.Mod], wording):
        return ["q1 % q2"] if explicit_division else ["q1 % q2", "q2 % q1"]
    forms = []
    for operation, marker in OPERATIONS.items():
        if re.search(marker, wording):
            symbol = SYMBOLS[operation]
            forms.append(f"q1 {symbol} q2")
            asymmetric = operation not in {ast.Add, ast.Mult}
            if asymmetric and not (operation is ast.Div and explicit_division):
                forms.append(f"q2 {symbol} q1")
    return forms


def bind_formula(formula: str, amounts: dict[str, Decimal], text: str) -> str | None:
    if len(formula) > 85 or Counter(REFERENCE.findall(formula)) != Counter(amounts.keys()):
        return None
    if unary := re.fullmatch(r"(square|cube)\(q1\)", formula):
        exponent, marker = POWERS[unary[1]]
        return f"({amounts['q1']:f}) ** {exponent}" if marker.search(text) else None
    if macro := re.fullmatch(
        r"(percent|increment|decrement)\s*\((q[1-8])\s*,\s*(q[1-8])\)", formula
    ):
        literal, marker = MACROS[macro[1]]
        if PERCENT.search(text) and marker.search(text):
            return literal.format(a=f"({amounts[macro[2]]:f})", b=f"({amounts[macro[3]]:f})")
        return None
    if not re.fullmatch(r"[+\-*/%() ]+", REFERENCE.sub("", formula)):
        return None
    try:
        root = ast.parse(formula, mode="eval").body
    except SyntaxError:
        return None
    if not isinstance(root, ast.BinOp) or any(
        not isinstance(node, (ast.BinOp, ast.Name, ast.Load, *OPERATIONS))
        for node in ast.walk(root)
    ):
        return None
    if any(
        not re.search(OPERATIONS[type(node.op)], text)
        for node in ast.walk(root)
        if isinstance(node, ast.BinOp)
    ):
        return None
    return REFERENCE.sub(lambda match: f"({amounts[match[0]]:f})", formula)


def arithmetic_request(raw: str) -> bool:
    text = action_text(raw)
    if len(text) > 180 or GUARD.search(text) or not MATH_COMMAND.search(text):
        return False
    parts = operand_spans(text)
    return bool(parts and constrained_formulas(parts, text))


async def interpret_math(engine, session, raw: str) -> str | None:
    model = getattr(engine.model, "route_request", None)
    if not model or len(raw) > 180:
        return None
    text = action_text(raw)
    if GUARD.search(text):
        return None
    spans = operand_spans(text)
    if not spans:
        return None
    amounts = {key: value for key, (value, _, _) in spans.items()}
    forms = constrained_formulas(spans, text)
    if (
        forms == []
        or forms is None
        and not any(re.search(marker, text) for marker in OPERATIONS.values())
    ):
        return None
    schema = (
        SCHEMA if forms is None else {**SCHEMA, "properties": {"formula": {"enum": [*forms, ""]}}}
    )
    data: dict[str, object] = {
        "petición": raw,
        "operandos": {label: f"{value:f}" for label, value in amounts.items()},
    }
    if forms is not None:
        data["fórmulas compatibles"] = forms
    try:
        async with asyncio.timeout(9), engine.inference_lock:
            session.routing_turns += 1
            reply = await model(
                [
                    {"role": "system", "content": PROMPT},
                    {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
                ],
                schema,
            )
        if reply.get("tool_calls"):
            return None
        parsed = json.loads(reply.get("content") or "null")
        if (
            isinstance(parsed, dict)
            and set(parsed) == {"formula"}
            and isinstance(parsed["formula"], str)
        ):
            formula = parsed["formula"].strip()
            if forms is None or formula in forms:
                return bind_formula(formula, amounts, text)
    except (TimeoutError, OSError, ValueError, TypeError, KeyError):
        return None
    return None
