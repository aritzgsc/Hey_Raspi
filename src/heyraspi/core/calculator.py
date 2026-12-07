"""Cálculo aritmético determinista y parser conservador de peticiones en español."""

import ast
import re
from decimal import Decimal, localcontext
from fractions import Fraction

from heyraspi.brain.numbers import number
from heyraspi.core.router import NUMBER, action_text, spoken_int

MAX_EXPRESSION_LENGTH = 120
MAX_AST_NODES = 48
MAX_ABSOLUTE_RESULT = 10**18
MAX_DENOMINATOR = 10**12
NUMBER_TOKEN = rf"(?:\d{{1,12}}(?:[.,]\d+)?|{NUMBER})"


WORD_OPERATORS = {
    "mas": "+",
    "menos": "-",
    "por": "*",
    "multiplicado por": "*",
    "x": "*",
    "×": "*",
    "÷": "/",
    "entre": "/",
    "dividido entre": "/",
    "dividido por": "/",
    "elevado a": "**",
}


def _operator(sign: str, command: str) -> str:
    if sign == "por" and command == "divide":
        return "/"
    return WORD_OPERATORS.get(sign, sign)


def _number(token: str) -> str:
    if token[:1].isdigit():
        return token.replace(",", ".")
    return str(spoken_int(token))


def parse_math_request(text: str) -> str | None:
    """Convierte únicamente operaciones explícitas y completas; no interpreta prosa libre."""
    if not isinstance(text, str) or not 1 <= len(text) <= 180:
        return None
    phrase = action_text(text)
    phrase = re.sub(r"^(?:oye )?raspi[, ]+", "", phrase)
    prefix = re.match(
        r"^(?:cuant[oa]s?(?: es| son| da| resulta)?|"
        r"calcula(?: cuanto es)?|resuelve|multiplica|suma|resta|divide)\s+",
        phrase,
    )
    if not prefix:
        return None
    command = prefix[0].split()[0]
    phrase = phrase[prefix.end() :].strip()

    phrase = re.sub(r"\s*(?:euros?|eur|€)$", "", phrase)
    if percent_of := re.fullmatch(r"(?:el )?(.+?)\s*(?:%|por ciento) de (.+)", phrase):
        rate, base = number(percent_of[1]), number(percent_of[2])
        if rate is not None and base is not None:
            return f"({rate:f} / 100) * {base:f}"
        return None
    if change := re.fullmatch(
        r"(.+?)(?: euros?| €)? (mas|menos) (?:el )?(.+?)\s*(?:%|por ciento)(?: de iva)?", phrase
    ):
        base, rate = number(change[1]), number(change[3])
        if rate is not None and base is not None:
            return f"{base:f} {'+' if change[2] == 'mas' else '-'} ({rate:f} / 100) * {base:f}"
        return None
    square = re.fullmatch(rf"(?P<a>{NUMBER_TOKEN})\s+(?:al cuadrado|elevado al cuadrado)", phrase)
    cube = re.fullmatch(rf"(?P<a>{NUMBER_TOKEN})\s+(?:al cubo|elevado al cubo)", phrase)
    if square or cube:
        item = square or cube
        assert item
        expression = f"{_number(item['a'])} ** {2 if square else 3}"
    else:
        binary = re.fullmatch(
            rf"(?P<a>{NUMBER_TOKEN})\s+"
            r"(?P<op>multiplicado por|dividido entre|dividido por|elevado a|mas|menos|por|entre)"
            rf"\s+(?P<b>{NUMBER_TOKEN})",
            phrase,
        )
        symbolic = re.fullmatch(
            rf"(?P<a>{NUMBER_TOKEN})\s*(?P<op>\*\*|[+*/x×÷-])\s*(?P<b>{NUMBER_TOKEN})",
            phrase,
        )
        match = binary or symbolic
        if match:
            left, right = _number(match["a"]), _number(match["b"])
            operator = _operator(match["op"], command)
            expression = f"{left} {operator} {right}"
        elif words := re.fullmatch(
            r"(.+?) (mas|menos|por|entre|multiplicado por|dividido entre) (.+)", phrase
        ):
            a, b = number(words[1]), number(words[3])
            if a is None or b is None:
                return None
            operator = _operator(words[2], command)
            expression = f"{a:f} {operator} {b:f}"
        elif re.fullmatch(r"[0-9.()+\-*/%\s]+", phrase) and re.search(r"[+*/%-]", phrase):
            expression = phrase.replace(",", ".")
        else:
            return None

    # La sintaxis explícita identifica la intención incluso cuando el cálculo es inválido.
    # El ejecutor devuelve el error real (p. ej. división por cero), no otra herramienta.
    return expression


def _bounded(value: Fraction) -> Fraction:
    if abs(value.numerator) > MAX_ABSOLUTE_RESULT * value.denominator:
        raise ValueError("El resultado excede el límite permitido")
    if value.denominator > MAX_DENOMINATOR:
        raise ValueError("La precisión del resultado excede el límite permitido")
    return value


def _evaluate(node: ast.AST) -> Fraction:
    if isinstance(node, ast.Constant) and type(node.value) in {int, float}:
        try:
            return _bounded(Fraction(str(node.value)))
        except (ValueError, ZeroDivisionError, OverflowError) as exc:
            raise ValueError("Número no válido") from exc
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = _evaluate(node.operand)
        return _bounded(value if isinstance(node.op, ast.UAdd) else -value)
    if not isinstance(node, ast.BinOp):
        raise ValueError("La expresión contiene elementos no permitidos")

    left, right = _evaluate(node.left), _evaluate(node.right)
    try:
        if isinstance(node.op, ast.Add):
            value = left + right
        elif isinstance(node.op, ast.Sub):
            value = left - right
        elif isinstance(node.op, ast.Mult):
            value = left * right
        elif isinstance(node.op, ast.Div):
            value = left / right
        elif isinstance(node.op, ast.FloorDiv):
            value = Fraction(left // right)
        elif isinstance(node.op, ast.Mod):
            value = left % right
        elif isinstance(node.op, ast.Pow):
            if right.denominator != 1 or abs(right.numerator) > 12:
                raise ValueError("El exponente debe ser un entero entre -12 y 12")
            value = left**right.numerator
        else:
            raise ValueError("Operador no permitido")
    except ZeroDivisionError as exc:
        raise ValueError("No se puede dividir entre cero") from exc
    except OverflowError as exc:
        raise ValueError("Operación fuera de rango") from exc
    return _bounded(value)


def _format(value: Fraction) -> str:
    if value.denominator == 1:
        return str(value.numerator)

    remainder = value.denominator
    twos = fives = 0
    while remainder % 2 == 0:
        remainder //= 2
        twos += 1
    while remainder % 5 == 0:
        remainder //= 5
        fives += 1

    with localcontext() as context:
        context.prec = 32
        decimal = Decimal(value.numerator) / Decimal(value.denominator)
        if remainder == 1 and max(twos, fives) <= 10:
            rendered = format(decimal, "f").rstrip("0").rstrip(".")
            return rendered.replace(".", ",")
        approximate = format(decimal, ".10f").rstrip("0").rstrip(".")
    return f"{value.numerator}/{value.denominator} (aprox. {approximate.replace('.', ',')})"


def calculate_expression(expression: str) -> str:
    """Evalúa una expresión numérica limitada sin eval(), nombres ni llamadas."""
    if not isinstance(expression, str) or not 1 <= len(expression.strip()) <= MAX_EXPRESSION_LENGTH:
        raise ValueError("La expresión está vacía o es demasiado larga")
    normalized = expression.strip().replace(",", ".")
    if not re.fullmatch(r"[0-9.()+\-*/%\s]+", normalized):
        raise ValueError("La expresión contiene caracteres no permitidos")
    try:
        tree = ast.parse(normalized, mode="eval")
    except SyntaxError as exc:
        raise ValueError("La expresión no tiene un formato válido") from exc
    if len(list(ast.walk(tree))) > MAX_AST_NODES:
        raise ValueError("La expresión es demasiado compleja")
    return _format(_evaluate(tree.body))


async def calculate_tool(identity, arguments: dict) -> dict:
    result = calculate_expression(arguments["expression"])
    return {
        "state": "APPLIED",
        "expression": arguments["expression"],
        "value": result,
        "text": f"El resultado es {result}.",
    }
