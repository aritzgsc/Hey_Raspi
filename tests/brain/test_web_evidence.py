import pytest

from heyraspi.core.models import Identity

WHO = Identity("ana", "member", "web")


def reference(title, snippet):
    return {
        "title": title,
        "snippet": snippet,
        "publisher": "Referencia",
        "kind": "reference",
        "url": "https://example.org/doc",
    }


async def search(house, question, *sources):
    async def lookup(tool, args, identity):
        if tool == "web.search":
            return {
                "state": "APPLIED",
                "text": "Referencias.",
                "results": list(sources),
                "sources": list(sources),
            }
        return {"state": "UNAVAILABLE", "text": "Sin acceso."}

    house.internet.call = lookup
    return await house.handle(WHO, question)


async def test_date_resolves_the_requested_event_in_another_topic(house):
    source = reference(
        "Viaducto de Navela",
        "El tramo de acceso se inauguró en 1983. El viaducto de Navela se inauguró en 1991.",
    )
    result = await search(house, "¿En qué año se inauguró el viaducto de Navela?", source)
    assert result["state"] == "APPLIED"
    assert "1991" in result["text"] and "1983" not in result["text"]
    assert result["sources"][0]["url"] == source["url"]
    assert not house.model.calls


@pytest.mark.parametrize(
    "snippet",
    [
        "El viaducto de Navela estaba en obras en 1991. El tramo de acceso se inauguró en 1983.",
        "El viaducto de Navela no se inauguró en 1991.",
        "En 1991 se proyectó el viaducto de Navela y se inauguró el tramo de acceso.",
    ],
)
async def test_date_from_other_event_or_a_denial_does_not_answer(house, snippet):
    result = await search(
        house, "¿En qué año se inauguró el viaducto de Navela?", reference("Archivo", snippet)
    )
    assert result["state"] in {"PARTIAL", "UNKNOWN"}
    assert "1991" not in result["text"] and "1983" not in result["text"]
    assert not house.model.calls


async def test_two_incompatible_dates_for_the_same_event(house):
    a = reference("Viaducto de Navela", "El viaducto de Navela se inauguró en 1991.")
    b = {
        **a,
        "url": "https://example.org/otra",
        "snippet": "El viaducto de Navela se inauguró en 1994.",
    }
    result = await search(house, "¿En qué año se inauguró el viaducto de Navela?", a, b)
    assert result["state"] == "PARTIAL"
    assert "1991" not in result["text"] and "1994" not in result["text"]


async def test_procedure_quotes_a_source_fragment_with_provenance(house):
    passage = (
        "Para almacenar semillas de cedro, se recomienda usar sobres de papel en un lugar seco."
    )
    hit = reference("Almacenamiento de semillas de cedro", passage)
    hit["kind"] = "web"
    result = await search(house, "Busca cómo almacenar semillas de cedro", hit)
    assert result["state"] == "PARTIAL" and passage in result["text"]
    assert "extracto" in result["text"].lower() and result["sources"][0]["url"] == hit["url"]
    assert not house.model.calls


async def test_procedure_rejects_an_incidental_mention(house):
    hit = reference(
        "Almacenar semillas de cedro",
        "El taller para almacenar semillas de cedro tiene plazas disponibles los martes.",
    )
    result = await search(house, "Busca cómo almacenar semillas de cedro", hit)
    assert "martes" not in result["text"] and result["state"] in {"PARTIAL", "UNKNOWN"}


async def test_date_allows_the_subject_after_the_event(house):
    source = reference("Archivo municipal", "Se inauguró el centro cultural de Anvela en 2004.")
    result = await search(house, "¿Qué año se inauguró el centro cultural de Anvela?", source)
    assert result["state"] == "APPLIED" and "2004" in result["text"]


async def test_a_nearby_subject_does_not_identify_the_event(house):
    source = reference(
        "Viaducto de Navela",
        "El informe del viaducto de Navela especifica que el túnel se inauguró en 1991.",
    )
    result = await search(house, "¿Cuándo se inauguró el viaducto de Navela?", source)
    assert result["state"] == "PARTIAL" and "1991" not in result["text"]


@pytest.mark.parametrize("question", ["¿Cuándo nació Lina Cordel?", "cuando nacio lina cordel."])
async def test_birth_date_after_a_name_and_place(house, question):
    source = reference(
        "Biografía de Lina Cordel",
        "Lina Cordel nació como Paulina Vargas en Laredo el 12 de marzo de 1936.",
    )
    result = await search(house, question, source)
    assert result["state"] == "APPLIED" and "12 de marzo de 1936" in result["text"]


async def test_birth_does_not_take_a_date_from_the_next_event(house):
    source = reference(
        "Biografía de Lina Cordel",
        "Lina Cordel nació en Laredo y se trasladó a Madrid el 12 de marzo de 1936.",
    )
    result = await search(house, "¿Cuándo nació Lina Cordel?", source)
    assert result["state"] == "PARTIAL" and "1936" not in result["text"]


async def test_procedure_with_local_room_stays_inside_house_without_model(house):
    house.model = None
    result = await house.handle(WHO, "¿Cómo conservar cebollas en el taller?")
    assert result["state"] == "NEEDS_INPUT"
    assert not house.internet.calls
