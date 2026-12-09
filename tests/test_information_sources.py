import json
import socket
from datetime import UTC, datetime

import httpx
import pytest

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.core.router import information_intent
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.integrations.internet import InternetTools, search_sources
from heyraspi.integrations.web_page import read_page
from heyraspi.memory.store import Store
from heyraspi.preferences import Preferences, save_value

WHO = Identity("alice", "member", "web")


def rss(rows):
    return (
        "<rss><channel>"
        + "".join(
            f"<item><title>{title}</title><description>{snippet}</description><pubDate>{datetime.now(UTC).isoformat()}</pubDate><link>{url}</link></item>"
            for title, snippet, url in rows
        )
        + "</channel></rss>"
    )


@pytest.fixture
def store(tmp_path):
    db = Store(tmp_path / "sources.sqlite")
    yield db
    db.close()


async def test_search_preserves_accented_subject_and_deduplicates_tracking_links():
    links = [
        (
            "Fotosíntesis",
            "Las plantas convierten luz en energía.",
            "https://example.org/plantas?utm_source=rss",
        ),
        ("Fotosíntesis", "Las plantas convierten luz en energía.", "https://example.org/plantas"),
        ("Qué es el cine", "Qué es, cómo se hace y dónde verlo.", "https://example.org/cine"),
    ]
    queries = []

    def respond(request):
        if request.url.host == "es.wikipedia.org":
            return httpx.Response(200, json={})
        queries.append(request.url.params["q"])
        return httpx.Response(200, text=rss(links))

    results = await search_sources("¿Qué es la fotosíntesis?", httpx.MockTransport(respond))
    assert [item["url"] for item in results] == ["https://example.org/plantas"]
    assert queries == ["fotosíntesis", "fotosíntesis", "fotosíntesis"]


async def test_equally_relevant_sources_include_independent_publishers():
    rows = [
        (
            "Migración de mariposas " + suffix,
            "Las mariposas migran por cambios estacionales de temperatura y alimento.",
            url,
        )
        for suffix, url in [
            ("en primavera", "https://uno.es/a"),
            ("en otoño", "https://uno.es/b"),
            ("en agosto", "https://uno.es/c"),
            ("en mayo", "https://uno.es/d"),
            ("en septiembre", "https://dos.es/e"),
        ]
    ]

    def answer(request):
        if request.url.host == "es.wikipedia.org":
            return httpx.Response(200, json={})
        return httpx.Response(200, text=rss(rows))

    results = await search_sources("Migración de mariposas", httpx.MockTransport(answer))
    assert len(results) == 4
    assert {httpx.URL(item["url"]).host for item in results[:2]} == {"uno.es", "dos.es"}


async def test_two_letter_subject_is_not_lost():
    def respond(request):
        return httpx.Response(
            200,
            text=rss(
                [
                    ("IA", "Modelos de inteligencia artificial.", "https://example.org/ia"),
                    ("El cine", "Una historia del cine.", "https://example.org/cine"),
                ]
            ),
        )

    results = await search_sources("¿Qué es la IA?", httpx.MockTransport(respond))
    assert [item["title"] for item in results] == ["IA"]


async def test_topic_news_filters_the_full_selected_feed_and_deduplicates(store):
    rows = [("Cultura", "Exposición", "https://example.org/arte")] * 5 + [
        ("Energía solar", "Nuevo proyecto fotovoltaico.", "https://example.org/sol"),
        (
            "Energía solar",
            "Nuevo proyecto fotovoltaico.",
            "https://example.org/sol?utm_medium=feed",
        ),
    ]
    tools = InternetTools(store, httpx.MockTransport(lambda _: httpx.Response(200, text=rss(rows))))
    proposal = information_intent("Dime las noticias sobre energía solar")
    assert proposal.tool == "news.headlines" and proposal.args.get("topic")
    result = await tools.call(proposal.tool, proposal.args, WHO)
    assert [item["title"] for item in result["results"]] == ["Energía solar"]
    missing = await tools.call("news.headlines", {"topic": "astronomía"}, WHO)
    assert missing["state"] == "UNAVAILABLE"


async def test_forecast_is_for_requested_day_and_provider(store):
    save_value(
        store,
        "app.preferences",
        {"weather_provider": "open_meteo", "city": "Bilbao", "latitude": 43.26, "longitude": -2.92},
    )
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "daily": {
                    "time": ["2026-11-17", "2026-11-18"],
                    "temperature_2m_min": [4, 9],
                    "temperature_2m_max": [11, 16],
                    "precipitation_probability_max": [20, 80],
                }
            },
        )

    tools = InternetTools(store, httpx.MockTransport(respond))
    proposal = information_intent("¿Va a llover mañana?")
    assert proposal.args.get("period") == "tomorrow"
    result = await tools.call(proposal.tool, proposal.args, WHO)
    assert result["state"] == "APPLIED"
    assert all(value in result["text"] for value in ("Bilbao", "9", "16", "80"))
    assert result["sources"][0]["date"] == "2026-11-18"
    assert requests[0].url.host == "api.open-meteo.com"
    assert tools.status()["weather_ready"]


async def test_weather_stays_with_selected_provider_and_checks_location(store):
    def unexpected(_):
        pytest.fail("Ningún proveedor debe recibir una petición con esta configuración")

    tools = InternetTools(store, httpx.MockTransport(unexpected))
    for settings in [
        Preferences(latitude=0, longitude=0).model_dump(),
        {"weather_provider": "open_meteo", "latitude": 0},
    ]:
        save_value(store, "app.preferences", settings)
        assert (await tools.call("weather.current", {}, WHO))["state"] == "NEEDS_INPUT"


async def test_page_prioritises_article_over_navigation(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    html = (
        "<title>Ciencia</title><nav>"
        + "Menú " * 1400
        + "</nav><article>El dato está en el artículo.</article>"
    )
    result = await read_page(
        "https://example.org/ciencia", httpx.MockTransport(lambda _: httpx.Response(200, text=html))
    )
    assert result["data"]["content"] == "El dato está en el artículo."


@pytest.mark.parametrize("event", ["se inauguró", "se fundó"])
async def test_factual_lookup_reads_a_thin_result_before_synthesis(store, monkeypatch, event):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )

    def respond(req):
        if req.url.host == "93.184.216.34":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text=f"<article>El faro {event} en 1954 según el archivo municipal.</article>",
            )
        return httpx.Response(
            200, text=rss([("Historia del faro", "", "https://example.org/faro")])
        )

    class Summarize:
        async def turn(self, messages, tools):
            assert not tools
            assert "1954" in json.loads(messages[-1]["content"])["fuentes"][0]["passage"]
            return {
                "role": "assistant",
                "content": "El archivo municipal fecha la inauguración en 1954.",
            }

    engine = Engine(store, SimulatedGateway())
    engine.internet.transport = httpx.MockTransport(respond)
    engine.research_model = Summarize()
    result = await engine.handle(WHO, "¿Cuándo se fundó el faro?")
    if engine.brain_mode == "v2":
        assert result["state"] == ("PARTIAL" if event == "se inauguró" else "APPLIED")
        assert f"El faro {event} en 1954" in result["out"] and result["model_turns"] == 0
    else:
        assert result["state"] == "APPLIED"
    assert [r["name"] for r in result["results"]] == ["web.search", "web.read"]
    assert store.verify_audit()


@pytest.mark.parametrize("brain_mode", ["legacy", "v2"])
async def test_mission_date_must_come_from_the_requested_event(store, monkeypatch, brain_mode):
    monkeypatch.setenv("HEYRASPI_BRAIN", brain_mode)
    intro = (
        "El vuelo despegó el 16 de julio de 1969. "
        + "El equipo preparó el módulo. " * 35
        + "Los astronautas alunizaron el 20 de julio de 1969."
    )

    def respond(req):
        if req.url.host == "es.wikipedia.org":
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {
                                "title": "Apolo 11",
                                "fullurl": "https://es.wikipedia.org/wiki/Apolo_11",
                                "extract": intro,
                            }
                        ]
                    }
                },
            )
        return httpx.Response(200, text=rss([]))

    class Synthesis:
        day = 16

        async def turn(self, messages, tools):
            return {
                "role": "assistant",
                "content": f"Según Wikipedia, fue el {self.day} de julio de 1969.",
            }

    engine = Engine(store, SimulatedGateway())
    model = Synthesis()
    engine.research_model = model
    engine.internet.transport = httpx.MockTransport(respond)
    q = "¿Cuándo llegó el Apolo 11 a la Luna?"
    wrong = await engine.handle(WHO, q)
    if brain_mode == "v2":
        assert wrong["state"] == "APPLIED" and "20 de julio" in wrong["out"]
        assert "16 de julio" not in wrong["out"] and wrong["model_turns"] == 0
    else:
        assert wrong["state"] == "PARTIAL"
    model.day = 20
    right = await engine.handle(WHO, q)
    assert right["state"] == "APPLIED" and "20 de julio" in right["out"]


async def test_home_weather_shortcut_reports_missing_coordinates_without_generating(store):
    engine = Engine(store, SimulatedGateway())

    class Unused:
        async def turn(self, messages, tools):
            pytest.fail("El proveedor ya indica qué ajuste falta")

    engine.model = Unused()
    reply = await engine.handle(WHO, "¿Qué tiempo hará mañana?")
    assert reply["route"] == "research" and reply["state"] == "NEEDS_INPUT"
    assert reply["results"][0]["name"] == "weather.current" and reply["model_turns"] == 0


async def test_headlines_shortcut_uses_specialist_and_links(store):
    engine = Engine(store, SimulatedGateway())
    engine.internet.transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200,
            text=rss(
                [
                    (
                        "Nuevo tren regional",
                        "Se añaden dos conexiones semanales.",
                        "https://example.org/tren",
                    ),
                ]
            ),
        )
    )

    class Specialist:
        async def turn(self, messages, tools):
            assert not tools and "tren regional" in messages[-1]["content"]
            return {"content": '{"s1":"extracto"}'}

    engine.research_model = Specialist()
    reply = await engine.handle(WHO, "Cuéntame las noticias de hoy")
    assert reply["route"] == "research" and reply["model_turns"] == 1
    assert reply["state"] == "APPLIED" and reply["sources"][0]["url"].endswith("/tren")
    assert "Se añaden dos conexiones semanales" in reply["out"]


async def test_news_summary_keeps_people_and_numbers_with_their_story(store):
    engine = Engine(store, SimulatedGateway())
    engine.internet.transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200,
            text=rss(
                [
                    (
                        "Cierran la frontera",
                        "Se restringe el paso por la frontera.",
                        "https://example.org/frontera",
                    ),
                    (
                        "Cumbre de líderes",
                        "Una treintena de líderes se reúnen en Madrid.",
                        "https://example.org/cumbre",
                    ),
                ]
            ),
        )
    )

    class MixedStories:
        async def turn(self, messages, tools):
            return {
                "content": "1. La frontera está cerrada a un líder.\n2. Hay una reunión en Madrid."
            }

    engine.research_model = MixedStories()
    reply = await engine.handle(WHO, "Dime los titulares de hoy")
    assert reply["state"] == "PARTIAL" and "a un líder" not in reply["out"]
    assert "Cierran la frontera" in reply["out"] and len(reply["sources"]) == 2


async def test_llamacpp_news_selects_one_passage_per_source():
    from heyraspi.llm.backends import LlamaCppModel

    options = {
        "s1": {"titular": "Tren", "extracto": "Se abre una parada."},
        "s2": {"titular": "Sol"},
    }

    def respond(req):
        body = json.loads(req.content)
        assert body["response_format"]["schema"]["required"] == ["s1", "s2"]
        assert "tools" not in body
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"s2":"titular","s1":"extracto"}'}}]},
        )

    model = LlamaCppModel("http://127.0.0.1:8787", "test", transport=httpx.MockTransport(respond))
    result = await model.choose_news_passages(options)
    assert result == {"s2": "titular", "s1": "extracto"}


async def test_search_recovers_original_articles_from_an_independent_index(store):
    def respond(request):
        if request.url.host != "es.search.yahoo.com":
            return httpx.Response(503)
        assert "conservar" in request.url.params["p"]
        return httpx.Response(
            200,
            text="""
            <h3><a href="https://example.org/publicidad">Patrocinado</a></h3>
            <div class="algo-sr"><div><h3><a href="https://example.org/alimentos"
            aria-label="Cómo conservar alimentos deshidratados">Alimentos</a></h3></div>
            <div class="compText"><p>Para conservar alimentos deshidratados se recomienda
            un recipiente hermético en un lugar seco.</p></div></div>""",
        )

    engine = Engine(store, SimulatedGateway())
    engine.internet.transport = httpx.MockTransport(respond)
    reply = await engine.handle(WHO, "Busca en la web: cómo conservar alimentos deshidratados")
    assert [s["url"] for s in reply["sources"]] == ["https://example.org/alimentos"]
    assert "recipiente hermético" in reply["out"]


async def test_news_keeps_two_outlets_and_rejects_an_acronym_used_as_a_word(store):
    now = datetime.now(UTC).isoformat()

    def respond(request):
        if request.url.host != "news.google.com":
            return httpx.Response(503)
        rows = [
            ("esa noche", "Diario local"),
            ("La ESA publica el informe", "Medio Uno"),
            ("La ESA aprueba el presupuesto", "Medio Dos"),
        ]
        items = "".join(
            f"<item><title>{t} - {p}</title><link>https://example.org/{i}</link>"
            f"<source>{p}</source><pubDate>{now}</pubDate></item>"
            for i, (t, p) in enumerate(rows)
        )
        return httpx.Response(200, text=f"<rss><channel>{items}</channel></rss>")

    engine = Engine(store, SimulatedGateway())
    engine.internet.transport = httpx.MockTransport(respond)
    reply = await engine.handle(WHO, "¿Qué noticias hay esta semana sobre la ESA?")
    assert reply["state"] == "APPLIED"
    assert [row["url"] for row in reply["sources"]] == [
        "https://example.org/1",
        "https://example.org/2",
    ]
    assert (
        reply["out"].index("Medio Uno")
        < reply["out"].index("el informe")
        < reply["out"].index("Medio Dos")
    )
    assert "el presupuesto" in reply["out"] and "esa noche" not in reply["out"]


async def test_population_selects_latest_dated_total_without_assuming_response_order(store):
    def observation(amount, year, qualifiers=None):
        return {
            "mainsnak": {
                "snaktype": "value",
                "datavalue": {"value": {"unit": "1", "amount": f"+{amount}"}},
            },
            "rank": "normal",
            "qualifiers": {
                "P585": [{"datavalue": {"value": {"time": f"+{year}-00-00T00:00:00Z"}}}],
                **(qualifiers or {}),
            },
        }

    def respond(request):
        assert request.url.params["titles"] == "Valleverde"
        return httpx.Response(
            200,
            json={
                "entities": {
                    "Q42": {
                        "id": "Q42",
                        "claims": {
                            "P1082": [
                                observation(5000, 2001),
                                observation(7000, 2024),
                                observation(2000, 2025, {"P518": [{}]}),
                                observation(6000, 2014),
                                observation(9000, 2099),
                            ]
                        },
                    }
                }
            },
        )

    engine = Engine(store, SimulatedGateway())
    engine.internet.transport = httpx.MockTransport(respond)
    reply = await engine.handle(WHO, "¿Cuántos habitantes tiene Valleverde?")
    assert "7000 habitantes (2024)" in reply["out"] and reply["model_turns"] == 0
    assert reply["sources"][0]["url"].endswith("#P1082")
