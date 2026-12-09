from decimal import Decimal

import pytest

from heyraspi.brain.numbers import duration, number
from heyraspi.brain.semantic_math import operand_spans
from heyraspi.core.calculator import parse_math_request


@pytest.mark.parametrize(
    "phrase,expected",
    [
        ("mil doscientos once", "1211"),
        ("un millón nueve mil veinte", "1009020"),
        ("tres coma cero cinco", "3.05"),
        ("dos y medio", "2.5"),
        ("menos veintidós", "-22"),
        ("cien tres", None),
        ("ciento", None),
        ("mil mil", None),
        ("no cinco", None),
    ],
)
def test_numbers(phrase, expected):
    assert number(phrase) == (Decimal(expected) if expected else None)


def test_quantities():
    assert duration("minuto y medio") == 90
    assert duration("veinticinco horas") is None
    assert parse_math_request("Calcula el 18 % de 950 €") == "(18 / 100) * 950"


@pytest.mark.parametrize(
    "phrase, seconds",
    [
        ("un minuto y treinta y cinco segundos", 95),
        ("una hora diez minutos y doce segundos", 4212),
        ("media hora", 1800),
        ("dos horas cuarenta y cinco minutos", 9900),
        ("medio minuto", 30),
        ("90s", 90),
        ("dos minutos y 0 segundos", 120),
        ("un minuto y dos minutos", None),
        ("un minuto o treinta segundos", None),
        ("un minuto y segundos", None),
        ("un minuto menos treinta segundos", None),
        ("cero segundos", None),
        ("veinticuatro horas y un segundo", None),
    ],
)
def test_composed_duration_requires_complete_quantities(phrase, seconds):
    assert duration(phrase) == seconds


@pytest.mark.parametrize(
    "utterance, expected",
    [
        ("divide -28 entre siete", ["-28", "7"]),
        ("suma 8 y -3", ["8", "-3"]),
        ("calcula menos cinco menos dos", ["-5", "2"]),
        ("calcula 8 -3", ["8", "3"]),
        ("suma cuarenta y uno y veinte", ["41", "20"]),
    ],
)
def test_operands_preserve_the_difference_between_sign_and_subtraction(utterance, expected):
    assert [str(value) for value, _, _ in operand_spans(utterance).values()] == expected


@pytest.mark.parametrize("phrase", ["Divide 28 por 7", "Divide veintiocho por siete"])
def test_division_command_controls_the_meaning_of_por(phrase):
    assert parse_math_request(phrase) == "28 / 7"
