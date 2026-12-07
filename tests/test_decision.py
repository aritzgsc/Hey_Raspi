"""Ejemplos de evaluación del selector doméstico, independientes de su corpus."""

import pytest

from heyraspi.core import decision
from heyraspi.core.models import Proposal
from heyraspi.gateway.simulated import SimulatedGateway


@pytest.fixture
def devices():
    gateway = SimulatedGateway()
    gateway.add_node("desk", "Escritorio", "Estudio")
    gateway.add_node("hall", "Entrada", "Vestíbulo")
    return gateway.entities


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("¡Hola, Raspi!", Proposal("system.greeting", {})),
        ("¿Qué funciones tienes disponibles?", Proposal("system.capabilities", {})),
        ("Enséñame mis temporizadores activos", Proposal("timer.list", {})),
        ("Dime qué recuerdos tienes guardados", Proposal("memory.list", {})),
        (
            "¿Me puedes programar un temporizador de siete minutos?",
            Proposal("timer.set", {"seconds": 420}),
        ),
        ("Avísame dentro de treinta y dos segundos", Proposal("timer.set", {"seconds": 32})),
        (
            "¿Qué temperatura hay en el vestíbulo?",
            Proposal("sensor.read", {"entity_id": "sensor.hall"}),
        ),
        ("Dime la humedad del despacho", Proposal("sensor.read", {"entity_id": "sensor.desk"})),
        (
            "Enciende la lámpara del escritorio",
            Proposal(
                "lights.set", {"entity_ids": ["light.desk"], "except_ids": [], "action": "on"}
            ),
        ),
        (
            "Apaga la luz de la entrada, por favor",
            Proposal(
                "lights.set", {"entity_ids": ["light.hall"], "except_ids": [], "action": "off"}
            ),
        ),
        (
            "Pon la luz del estudio al 43 %",
            Proposal(
                "lights.set",
                {
                    "entity_ids": ["light.desk"],
                    "except_ids": [],
                    "action": "set_brightness",
                    "value": 43,
                },
            ),
        ),
        ("Por favor, detén la música", Proposal("media.stop", {})),
    ],
)
def test_decides_single_supported_intents(phrase, expected, devices):
    assert decision.decide(phrase, devices) == expected


@pytest.mark.parametrize(
    "phrase",
    [
        "Enciende la luz del estudio y dime el tiempo",
        "Si hace falta, apaga la luz de la entrada",
        "Pon la luz del estudio al 500 %",
        "Enciende la luz del estudio excepto la del escritorio",
        "Enciende la luz que está entre el estudio y el garaje",
        "Apaga la luz",  # Hay dos luces.
        "Pon un temporizador de cinco días",
        "Pon un temporizador de cero segundos",
        "¿Puedes decir 'apaga la luz del estudio'?",
        "Apaga la música cuando termine esta canción",
        "La luz del estudio está apagada",
        "No pongas un temporizador de diez minutos",
        "Quiero aprender a programar un temporizador",
        "Muéstrame los temporizadores de otra persona",
        "Enciende la luz de la habitación junto al estudio",
        "¿Qué tiempo hará en el estudio mañana?",
        "¿Qué temperatura hubo ayer en el estudio?",
        "¿Qué temperatura hay en París?",
        "Noticias de hoy",
        "¿Qué recuerdas sobre las noticias que acabas de leer?",
        "Busca la función de un temporizador en la Wikipedia",
        "Haz lo mismo en la otra habitación",
        "Y ahora apágala",
        "Quiero tres minutos más",
        "Temporalmente deja de escuchar música",
    ],
)
def test_abstains_on_complex_ambiguous_or_unbound_requests(phrase, devices):
    assert decision.decide(phrase, devices) is None
