import httpx

from heyraspi.core.models import Identity
from heyraspi.integrations.internet import InternetTools
from heyraspi.integrations.public_sources import resolve_organization
from heyraspi.memory.store import Store


def directory(person="Nerea Prueba", role="Directora General de EJIE"):
    return (
        '<div class="grid_item politician"><div class="item_content"><a class="name" href="/es/politicians/999-persona">'
        + person
        + '</a><div class="position">'
        + role
        + "</div></div></div>"
    )


async def test_director_is_retrieved_again_and_not_taken_from_a_fixed_answer(tmp_path):
    people = iter(["Nerea Prueba", "Jon Inventado"])
    visits = []

    def answer(request):
        visits.append(str(request.url))
        return httpx.Response(200, text=directory(next(people)))

    transport = httpx.MockTransport(answer)
    first = await resolve_organization("EJIE", transport)
    second = await resolve_organization("EJIE", transport)
    assert "Nerea Prueba" in first["text"]
    assert "Jon Inventado" in second["text"]
    assert first["verified_fact"] and second["verified_fact"]
    assert len(visits) == 2
    assert "euskadi.eus" in first["sources"][0]["url"]
    assert first["evidence"]["response_cached"] is False


async def test_spelled_acronym_uses_the_same_live_directory(tmp_path):
    store = Store(tmp_path / "lookup.sqlite")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=directory()))
    try:
        answer = await InternetTools(store, transport).call(
            "web.search",
            {"query": "Quién es la directora de e jota i e"},
            Identity("local", "member", "web"),
        )
        assert answer["state"] == "APPLIED"
        assert "Nerea Prueba" in answer["text"]
        assert answer["query_resolution"]["organization"] == "EJIE"
    finally:
        store.close()


async def test_similar_sounding_acronym_requires_a_clarification():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=directory()))
    answer = await resolve_organization("EGIE", transport)
    assert answer["state"] == "NEEDS_INPUT"
    assert "EJIE" in answer["text"] and "Nerea" not in answer["text"]


async def test_ambiguous_or_missing_office_is_not_invented():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, text=directory() + directory("Otra Persona"))
    )
    answer = await resolve_organization("EJIE", transport)
    assert answer["state"] == "NEEDS_INPUT"
    assert not answer.get("verified_fact")


async def test_spelling_can_mix_written_letters_and_spanish_letter_names(tmp_path):
    store = Store(tmp_path / "mixed.sqlite")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=directory()))
    try:
        answer = await InternetTools(store, transport).call(
            "web.search",
            {"query": "Quién es la directora de e J i e"},
            Identity("local", "member", "web"),
        )
        assert answer["state"] == "APPLIED"
        assert answer["query_resolution"]["organization"] == "EJIE"
    finally:
        store.close()


async def test_confirming_the_suggested_acronym_runs_a_new_lookup(tmp_path):
    from heyraspi.core.engine import Engine
    from heyraspi.gateway.simulated import SimulatedGateway

    class NoGeneration:
        async def turn(self, messages, tools):
            raise AssertionError("La confirmación de la sigla no necesita inferencia")

    store = Store(tmp_path / "confirm.sqlite")
    identity = Identity("voice_local", "voice_local", "voice")
    try:
        engine = Engine(store, SimulatedGateway())
        engine.model = NoGeneration()
        engine.internet.transport = httpx.MockTransport(
            lambda request: httpx.Response(200, text=directory())
        )
        first = await engine.handle(identity, "Quién es el director de EGIE")
        assert first["state"] == "NEEDS_INPUT"
        second = await engine.handle(identity, "Sí, EJIE")
        assert second["state"] == "APPLIED"
        assert "Nerea Prueba" in second["text"]
        assert store.verify_audit()
    finally:
        store.close()


async def test_best_acronym_suggestion_survives_a_less_similar_candidate():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, text=directory() + directory("Otra Persona", "Directora General de EVE")
        )
    )
    answer = await resolve_organization("EGIE", transport)
    assert answer["state"] == "NEEDS_INPUT"
    assert answer["query_resolution"]["suggested"] == "EJIE"
