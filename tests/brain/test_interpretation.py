"""Las propuestas del modelo se prueban como datos, incluida una propuesta defectuosa."""

import pytest

from heyraspi.core.models import Identity
from heyraspi.preferences import save_value

ANA = Identity("ana", "member", "web")
BEA = Identity("bea", "member", "web")


class Decoder:
    def __init__(self, value):
        self.value = value
        self.seen = []

    async def interpret(self, payload, options, *, on_turn):
        on_turn()
        self.seen.append((payload, options))
        return self.value

    async def turn(self, messages, tools):
        return {"content": "El mundo imaginario tiene veinte habitantes."}


async def test_grounded_condition_rechecks_at_assent(house):
    house.model = Decoder({"operacion": "encender"})
    text = "Si en el taller rebasamos los dieciocho grados, déjame el salón iluminado"
    before = await house.handle(ANA, text)
    assert (
        before.get("interpretation")
        and "18" in before["text"]
        and "salón" in before["text"].lower()
    )
    assert not house.gateway.applied_count and not before["results"]
    assert not (await house.handle(BEA, "Sí"))["results"]
    house.gateway.entities["sensor.lab"]["state"]["temperature"] = 15
    confirmed = await house.handle(ANA, "Sí")
    assert [r["name"] for r in confirmed["results"]] == ["sensor.read"]
    assert not house.gateway.applied_count and confirmed["state"] == "REPLY"


async def test_new_threshold_and_destination(house):
    house.model = Decoder({"operacion": "apagar"})
    text = "Deja a oscuras el taller si en el dormitorio bajamos de veintisiete grados"
    plan = await house.handle(ANA, text)
    assert plan.get("interpretation") and "27" in plan["text"]
    answer = await house.handle(ANA, "Sí")
    assert [r["name"] for r in answer["results"]] == ["sensor.read", "lights.set"]
    assert answer["results"][0]["entity_id"] == "sensor.bed"
    assert answer["results"][1]["changed_ids"] == ["light.lab"]


@pytest.mark.parametrize(
    "value", [{"operacion": "apagar", "entity_id": "light.fake"}, {"operacion": "nuclear"}, None]
)
async def test_model_cannot_supply_a_destination_or_tool(house, value):
    house.model = Decoder(value)
    r = await house.handle(ANA, "Me vendría bien algo de claridad en el taller")
    assert not r.get("interpretation") and not r["results"] and not house.gateway.applied_count


async def test_confirmed_semantic_timer(house):
    house.model = Decoder({"operacion": "temporizador"})
    r = await house.handle(ANA, "Dame un toque dentro de trece minutos")
    assert r.get("interpretation") and not r["results"]
    assert (await house.handle(ANA, "Sí"))["results"][0]["seconds"] == 780


async def test_unknown_fact_never_uses_ungrounded_generated_text(house):
    house.model = Decoder({})
    save_value(house.store, "app.preferences", {"internet_enabled": False})
    for text in (
        "¿Cómo funciona el núcleo del satélite Serturio?",
        "Cuéntame la historia del cometa Erbalar",
    ):
        r = await house.handle(ANA, text)
        assert r["state"] == "UNKNOWN" and not r["results"] and not house.internet.calls
        assert "veinte" not in r["text"]


async def test_other_topic_discards_pending_interpretation(house):
    house.model = Decoder({"operacion": "encender"})
    assert (await house.handle(ANA, "Necesito algo de claridad en el taller")).get("interpretation")
    await house.handle(ANA, "Calcula ocho por cuatro")
    await house.handle(ANA, "Sí")
    assert not house.gateway.applied_count


async def test_group_and_negation_cannot_save_pending_action(house):
    house.model = Decoder({"operacion": "encender"})
    for who, text in [
        (ANA, "Nunca me dejes el salón iluminado"),
        (Identity("ana", "member", "telegram_group"), "Necesito más claridad en el salón"),
    ]:
        result = await house.handle(who, text)
        assert not result.get("interpretation") and not house.gateway.applied_count


async def test_unrelated_public_passage_never_authorizes_a_generated_fact(house):
    class SourceModel(Decoder):
        def __init__(self):
            super().__init__({})
            self.generated = 0

        async def turn(self, messages, tools):
            self.generated += 1
            return {"content": '{"out":"El cometa fue descubierto por una bailarina."}'}

    model = house.model = SourceModel()

    async def news(tool, args, identity):
        rows = [
            {
                "title": "Observaciones en invierno",
                "publisher": "Libro público",
                "url": "https://example.org/ref",
                "snippet": "Durante las noches de enero se observaron varias estrellas nuevas desde el desierto.",
            }
        ]
        return {
            "state": "APPLIED",
            "text": "Localicé una fuente.",
            "results": rows,
            "sources": rows,
        }

    house.internet.call = news
    r = await house.handle(ANA, "Busca información sobre el cometa Nubernal")
    assert r["state"] in {"PARTIAL", "UNKNOWN"}
    assert model.generated == 0 and "bailarina" not in r["text"]


async def test_local_knowledge_changes_with_document_not_prompt(house):
    save_value(house.store, "app.preferences", {"internet_enabled": False})
    for value in ("grafito", "platino"):
        house.store.replace_knowledge_source(
            "local/ficha.md",
            "Ficha de taller",
            [f"El laminatoide es una pieza construida en {value}."],
        )
        r = await house.handle(ANA, "¿Qué es el laminatoide?")
        assert value in r["text"] and "Ficha de taller" in r["text"] and not house.internet.calls


async def test_question_does_not_offer_write(house):
    house.model = Decoder({"operacion": "encender"})
    r = await house.handle(ANA, "¿Sigue encendida la lámpara del taller?")
    assert not r.get("interpretation") and not house.gateway.applied_count


async def test_fractional_timer_preserves_entire_duration(house):
    house.model = Decoder({"operacion": "temporizador"})
    r = await house.handle(ANA, "Dame un toque dentro de un minuto y medio")
    assert r.get("interpretation")
    assert (await house.handle(ANA, "Sí"))["results"][0]["seconds"] == 90


@pytest.mark.parametrize(
    "text",
    [
        "Si el taller está entre 16 y 24 grados, deja el salón iluminado",
        "Dame un toque dentro de 9 minutos y otro dentro de 3 horas",
    ],
)
async def test_ambiguous_quantities_never_offer_one_effect(house, text):
    house.model = Decoder({"operacion": "temporizador"})
    r = await house.handle(ANA, text)
    assert not r.get("interpretation") and not r["results"]


async def test_an_incidental_mention_cannot_verify_a_definition(house):
    save_value(house.store, "app.preferences", {"internet_enabled": False})
    house.store.replace_knowledge_source(
        "local/ensayo.md",
        "Pruebas",
        ["| Definición de geodina | Se oyó la respuesta en dos segundos |"],
    )
    result = await house.handle(ANA, "¿Qué es una geodina?")
    assert result["state"] == "UNKNOWN" and "dos segundos" not in result["text"]


@pytest.mark.parametrize(
    "text",
    ["¿Podrías dejar la luz del taller apagada?", "¿Me harías el favor de darme luz en el taller?"],
)
async def test_polite_requests_reach_the_intended_light_operation(house, text):
    house.model = Decoder({"operacion": "apagar" if "apagada" in text else "encender"})
    result = await house.handle(ANA, text)
    if result.get("interpretation"):
        assert not result["results"]
        result = await house.handle(ANA, "Sí")
    assert [r["name"] for r in result["results"]] == ["lights.set"]
    assert result["results"][0]["changed_ids"] == ["light.lab"]
    assert house.gateway.entities["light.lab"]["state"]["on"] == ("apagada" not in text)


async def test_a_polite_request_for_information_stays_read_only(house):
    house.model = Decoder({"operacion": "encender"})
    result = await house.handle(ANA, "¿Podrías decirme qué luz hay encendida en el taller?")
    assert not result.get("interpretation") and not house.gateway.applied_count


async def test_spoken_condition_without_punctuation(house):
    house.model = Decoder({"operacion": "encender"})
    result = await house.handle(ANA, "si el taller rebasa veinte grados dejame el salon con luz")
    assert result.get("interpretation")
    house.gateway.entities["sensor.lab"]["state"]["temperature"] = 20
    answer = await house.handle(ANA, "si")
    assert [r["name"] for r in answer["results"]] == ["sensor.read"]
    assert not house.gateway.applied_count


@pytest.mark.parametrize(
    "text",
    ["Me gustaría saber qué es un refractorio", "Tengo curiosidad por saber qué es el refractorio"],
)
async def test_indirect_questions_use_the_same_source(house, text):
    save_value(house.store, "app.preferences", {"internet_enabled": False})
    house.store.replace_knowledge_source(
        "local/ficha.md", "Ficha", ["El refractorio es un conjunto de tres piezas de cuarzo."]
    )
    result = await house.handle(ANA, text)
    assert result["state"] == "APPLIED" and "tres piezas de cuarzo" in result["text"]


async def test_a_definition_does_not_explain_a_mechanism(house):
    save_value(house.store, "app.preferences", {"internet_enabled": False})
    house.store.replace_knowledge_source(
        "local/ficha.md", "Ficha", ["El refractorio es un conjunto de tres piezas de cuarzo."]
    )
    result = await house.handle(ANA, "¿Cómo funciona el refractorio?")
    assert result["state"] == "UNKNOWN"


async def test_personal_conversation_has_no_tools_and_retains_its_followup(house):
    model = house.model
    text = "¿Charlamos un rato? Estoy nerviosa por la entrevista."
    first = await house.handle(ANA, text)
    assert first["state"] == "REPLY" and not first["results"] and not house.internet.calls
    follow = await house.handle(ANA, "Continúa")
    assert follow["state"] == "REPLY" and not follow["results"]
    assert text in str(model.calls[-1][0]) and all(not tools for _, tools in model.calls)
    assert (await house.handle(ANA, "¿Qué combustible usa la nave Kerbelia?"))["state"] != "REPLY"


@pytest.mark.parametrize("transcript", ["Aguora.", "El acuora."])
async def test_unclear_spoken_assent_keeps_the_proposal_without_extending_expiry(house, transcript):
    voice = Identity("voice_local", "voice_local", "voice")
    house.model = Decoder({"operacion": "apagar"})
    first = await house.handle(voice, "Déjame el taller a oscuras")
    assert first.get("interpretation")
    deadline = house.brain.context[voice].expires
    unclear = await house.handle(voice, transcript)
    assert unclear.get("interpretation_retry") and not unclear["results"]
    assert house.brain.context[voice].expires == deadline and not house.gateway.applied_count
    answer = await house.handle(voice, "Sí, confirmo.")
    assert [r["name"] for r in answer["results"]] == ["lights.set"]
    assert house.gateway.applied_count == 1


@pytest.mark.parametrize(
    "text, hallucinated_read",
    [
        ("Pon el horno del salón a trescientos veinte grados", "temperatura"),
        ("Solo te aviso de que la lámpara del taller está prendida", "estado de luz"),
    ],
)
async def test_a_mention_or_unsupported_order_does_not_authorize_a_sensor_read(
    house, text, hallucinated_read
):
    house.model = Decoder({"operacion": hallucinated_read})
    response = await house.handle(ANA, text)
    assert not response["results"]
    assert not house.gateway.applied_count
