import httpx

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.integrations.internet import search_sources
from heyraspi.memory.store import Store

VOICE = Identity("voice_local", "voice_local", "voice")
MINISTRY = "Transportes y Movilidad Sostenible"
PORTFOLIO = "¿Quién es el actual ministro de Transportes en España?"


class NoGeneration:
    async def turn(self, messages, tools):
        raise AssertionError("Un dato oficial resuelto no necesita generación")


def xml(title, snippet, url):
    return (
        "<rss><channel><item>"
        f"<title>{title}</title><description>{snippet}</description><link>{url}</link>"
        "</item></channel></rss>"
    )


def test_lengths_compare_independent_sources_after_unit_conversion():
    from heyraspi.core.agent import length_disagreement

    question = "¿Qué longitud tiene el canal Boreal?"
    rows = [
        {
            "source": "Atlas",
            "title": "Canal Boreal",
            "passage": "El canal Boreal tiene una longitud de 8 km.",
        },
        {
            "source": "Observatorio",
            "title": "Canal Boreal",
            "passage": "El canal Boreal mide 8000 metros de extremo a extremo.",
        },
    ]
    assert length_disagreement(question, rows) == ""
    rows[1]["passage"] = "El canal Boreal mide 8500 metros de extremo a extremo."
    result = length_disagreement(question, rows)
    assert "Atlas indica 8 km" in result and "Observatorio indica 8500 metros" in result


async def test_search_keeps_numbers_and_rejects_unrelated_entity_matches():
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200, text=xml("Sala Apolo", "Próximos conciertos", "https://example.org/sala")
        )
    )
    assert await search_sources("¿Cuándo llegó el Apolo 11 a la Luna?", transport) == []


async def test_search_discards_results_missing_the_organization():
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200,
            text=xml(
                "El director explica el videojuego", "Unreal Engine", "https://example.org/play"
            ),
        )
    )
    assert await search_sources("¿Quién es el director de EGIE?", transport) == []


async def test_current_ministry_uses_dated_official_transfer_before_old_headline(tmp_path):
    # El nombre de prueba obliga a resolver el dato desde la fuente.
    news = (
        '<a href="/presidente/actividades/Paginas/2026/041126-cambio.aspx">'
        f"El presidente del Gobierno anuncia que Irene Soto asumirá de forma transitoria el "
        f"Ministerio de {MINISTRY}, tras la renuncia de Luis Díaz</a>"
    )

    def answer(request):
        if "/composiciondelgobierno/" in request.url.path.lower():
            return httpx.Response(
                200,
                text='<li><div typeof="Person" property="member"><meta property="name" content="Luis Díaz"><meta property="jobTitle" content="Ministro de Transportes y Movilidad Sostenible"></div></li>',
            )
        if "/presidente/actividades/" in request.url.path.lower():
            return httpx.Response(200, text=news)
        if "/sumario/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "sumario": {
                            "diario": [
                                {
                                    "item": [
                                        {
                                            "titulo": f"Real Decreto 1/2026, por el que se dispone que se asuma el despacho ordinario de los asuntos del Ministerio de {MINISTRY}.",
                                            "url_html": "https://www.boe.es/diario_boe/txt.php?id=BOE-A-2026-123",
                                        }
                                    ],
                                }
                            ]
                        }
                    }
                },
            )
        return httpx.Response(
            200,
            text=xml("Luis Díaz, ministro de Transportes", "Anterior", "https://example.org/old"),
        )

    store = Store(tmp_path / "fact.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        engine.model = NoGeneration()
        engine.internet.transport = httpx.MockTransport(answer)
        engine.internet.today = lambda: __import__("datetime").date(2026, 11, 8)
        result = await engine.handle(VOICE, PORTFOLIO)
        assert result["state"] == "APPLIED" and "Irene Soto" in result["text"]
        assert "interin" in result["text"] or "temporal" in result["text"]
        assert any("boe.es" in source["url"] for source in result["sources"])
        assert result["results"][0]["name"] == "web.search"
        assert not engine.gateway.entities
        assert store.verify_audit()
    finally:
        store.close()


async def test_ambiguous_director_question_asks_for_the_organization(tmp_path):
    store = Store(tmp_path / "fact.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        engine.model = NoGeneration()
        engine.internet.transport = httpx.MockTransport(lambda _: httpx.Response(404))
        result = await engine.handle(VOICE, "¿Quién es el director de EGIE?")
        assert result["state"] == "NEEDS_INPUT"
        assert "EGIE" in result["text"] and "nombre completo" in result["text"]
        assert not result["sources"]
    finally:
        store.close()


async def test_same_office_question_reads_the_changed_source_on_each_request(tmp_path):
    current = {"name": "Persona Uno"}
    requests = []

    def official(request):
        requests.append(str(request.url))
        if "/composiciondelgobierno/" in request.url.path.lower():
            return httpx.Response(
                200,
                text='<li><div typeof="Person" property="member"><meta property="name" content="'
                + current["name"]
                + '"><meta property="jobTitle" content="Ministro de Transportes y Movilidad Sostenible"></div></li>',
            )
        return httpx.Response(200, text="<html></html>")

    store = Store(tmp_path / "fresh.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        engine.model = NoGeneration()
        engine.internet.transport = httpx.MockTransport(official)
        first = await engine.handle(VOICE, PORTFOLIO)
        current["name"] = "Persona Dos"
        second = await engine.handle(VOICE, PORTFOLIO)
        assert "Persona Uno" in first["text"]
        assert "Persona Dos" in second["text"]
        assert len(requests) == 4
        assert second["results"][0]["evidence"]["response_cached"] is False
    finally:
        store.close()
