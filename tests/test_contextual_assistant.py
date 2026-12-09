import json
import time
from datetime import date, datetime, timedelta

import httpx
import pytest

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.core.router import source_shortcut
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.integrations.internet import search_sources
from heyraspi.memory.store import Store, now
from heyraspi.preferences import Preferences, preferences, save_value

ALICE = Identity("alice", "member", "web")


@pytest.fixture
def engine(tmp_path):
    store = Store(tmp_path / "context.sqlite")
    for owner in ("alice", "bob"):
        store.execute(
            "INSERT INTO person VALUES(?,?,?,?,?,?)", (owner, owner, "member", None, None, now())
        )
    yield Engine(store, SimulatedGateway())
    store.close()


@pytest.mark.parametrize(
    ("phrase", "period", "city"),
    [
        ("¿Qué tiempo hará pasado mañana en San Sebastián?", "day_after_tomorrow", "San Sebastián"),
        ("Dime el tiempo en Londres mañana", "tomorrow", "Londres"),
        ("¿Va a llover hoy en Córdoba, Argentina?", "today", "Córdoba, Argentina"),
        ("¿Cómo estará el tiempo de mañana en Madrid?", "tomorrow", "Madrid"),
        ("Dame el pronóstico para pasado mañana en Sevilla", "day_after_tomorrow", "Sevilla"),
        ("¿Qué tiempo hace en casa?", "now", None),
    ],
)
def test_weather_arguments(phrase, period, city):
    action = source_shortcut(phrase)
    assert action.tool == "weather.current"
    assert action.args.get("location") == city and action.args["period"] == period


def test_calendar_resolves_personal_questions_with_dates():
    for question in ("¿Qué tengo para mañana?", "¿Tengo algo mañana?", "Mi agenda de mañana"):
        action = source_shortcut(question)
        assert action.tool == "calendar.agenda" and action.args == {"period": "tomorrow"}
    assert source_shortcut("¿Qué hay hoy?") is None


async def test_weather_geocodes_once_and_preserves_home(engine):
    save_value(
        engine.store,
        "app.preferences",
        Preferences(
            weather_provider="open_meteo", city="Casa", latitude=1, longitude=2
        ).model_dump(),
    )
    visited = []

    def respond(req):
        visited.append(req.url.host)
        if req.url.host.startswith("geocoding"):
            assert req.url.params["name"] == "Porto"
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "Porto",
                            "country": "Portugal",
                            "latitude": 41.15,
                            "longitude": -8.61,
                        }
                    ]
                },
            )
        assert req.url.params["latitude"] == "41.15" and req.url.params["forecast_days"] == "3"
        return httpx.Response(
            200,
            json={
                "daily": {
                    "time": [(date.today() + timedelta(days=i)).isoformat() for i in range(3)],
                    "temperature_2m_min": [1, 2, 3],
                    "temperature_2m_max": [8, 9, 10],
                }
            },
        )

    engine.internet.transport = httpx.MockTransport(respond)
    r = await engine.handle(ALICE, "¿Qué tiempo hará en Porto pasado mañana?")
    assert (
        r["state"] == "APPLIED"
        and r["model_turns"] == 0
        and "Porto, Portugal" in r["text"]
        and "3 y 10" in r["text"]
    )
    assert len(visited) == 2 and preferences(engine.store).latitude == 1


async def test_unresolved_place_never_uses_home(engine):
    save_value(
        engine.store,
        "app.preferences",
        {"weather_provider": "open_meteo", "latitude": 1, "longitude": 2},
    )

    def respond(req):
        assert req.url.host.startswith("geocoding")
        return httpx.Response(200, json={})

    engine.internet.transport = httpx.MockTransport(respond)
    r = await engine.handle(ALICE, "¿Va a llover mañana en Villainventada?")
    assert r["state"] == "NEEDS_INPUT" and "Villainventada" in r["text"]


async def test_personal_calendar_window_and_filter(engine):
    engine.internet.vault.set(
        "google.tokens.alice",
        json.dumps({"access_token": "test", "expires_at": time.time() + 3600}),
    )

    def respond(req):
        params = req.url.params
        assert params["q"] == "María" and params["maxResults"] == "1"
        start = datetime.fromisoformat(params["timeMin"])
        end = datetime.fromisoformat(params["timeMax"])
        assert start.date() == date.today() + timedelta(days=1) and start.hour == 0
        assert end.date() == start.date() + timedelta(days=1)
        return httpx.Response(
            200,
            json={
                "items": [
                    {"summary": "Visita con María", "start": {"date": start.date().isoformat()}}
                ]
            },
        )

    engine.internet.transport = httpx.MockTransport(respond)
    r = await engine.handle(ALICE, "¿A qué hora es mi cita con María mañana?")
    assert r["state"] == "APPLIED" and "todo el día" in r["text"] and r["model_turns"] == 0
    other = await engine.handle(Identity("bob", "member", "web"), "¿Qué tengo mañana?")
    assert other["state"] == "NEEDS_INPUT"
    denied = await engine.handle(Identity("alice", "guest", "telegram_group"), "¿Qué tengo mañana?")
    assert denied["state"] == "DENIED"


@pytest.mark.parametrize(
    ("question", "weekday", "days"),
    [("¿Qué tengo el viernes?", 4, 1), ("¿Tengo reuniones la semana que viene?", 0, 7)],
)
async def test_calendar_resolves_weekday_and_following_week(engine, question, weekday, days):
    engine.internet.vault.set(
        "google.tokens.alice",
        json.dumps({"access_token": "test", "expires_at": time.time() + 3600}),
    )

    def respond(req):
        start = datetime.fromisoformat(req.url.params["timeMin"])
        end = datetime.fromisoformat(req.url.params["timeMax"])
        assert start.weekday() == weekday and start.date() >= date.today()
        assert end.date() - start.date() == timedelta(days=days)
        return httpx.Response(200, json={"items": []})

    engine.internet.transport = httpx.MockTransport(respond)
    result = await engine.handle(ALICE, question)
    assert result["state"] == "APPLIED" and result["model_turns"] == 0
    assert result["results"][0]["name"] == "calendar.agenda"


def test_relevant_memories_are_private_and_deletable(engine):
    saved = engine.store.add_memory("alice", "Soy vegetariana y no tomo lácteos")
    engine.store.add_memory("alice", "Mi bicicleta es azul")
    engine.store.add_memory("bob", "Prefiero carne para cenar")
    question = "¿Qué me recomiendas para cenar?"

    def prompt(identity):
        return json.dumps(
            engine.agent.new_session(identity, question, "request1").messages, ensure_ascii=False
        )

    context = prompt(ALICE)
    assert (
        "vegetariana" in context and "bicicleta" not in context and "Prefiero carne" not in context
    )
    for who in (
        Identity("alice", "voice_local", "voice"),
        Identity("alice", "guest", "web"),
        Identity("alice", "member", "telegram_group"),
    ):
        assert "vegetariana" not in prompt(who)
    engine.store.execute("DELETE FROM memory WHERE id=?", (saved,))
    assert "vegetariana" not in prompt(ALICE)


async def test_explicit_memory_is_saved_and_recalled_without_generation(engine):
    class Local:
        installed = True

        async def choose(self, *args):
            return "direct"

    class Generator:
        async def turn(self, *args):
            pytest.fail("Guardar o leer preferencias no requiere generación")

    engine.laya, engine.model = Local(), Generator()
    for question in (
        "Recuerda que soy vegetariana y no tomo lácteos",
        "¿Qué recuerdas sobre mi dieta?",
        "¿Qué sabes de mí?",
    ):
        result = await engine.handle(ALICE, question)
        assert result["state"] == "APPLIED" and result["model_turns"] == 0
    assert "no tomo lácteos" in result["text"]


async def test_date_window_is_not_a_number_in_the_subject():
    today = date.today()

    def respond(req):
        if req.url.host != "news.google.com":
            return httpx.Response(503)
        return httpx.Response(
            200,
            text="<rss><channel>"
            + "".join(
                f"<item><title>{title}</title><pubDate>{day}</pubDate><link>https://example.org/{i}</link></item>"
                for i, (title, day) in enumerate(
                    [
                        ("Apolo 11: archivos de la misión", today - timedelta(days=1)),
                        ("Apolo 12: museo", today),
                        ("Apolo 11: otro archivo", today - timedelta(days=9)),
                    ]
                )
            )
            + "</channel></rss>",
        )

    for query in (
        "noticias sobre Apolo 11 en los últimos 7 días",
        "noticias de ayer sobre Apolo 11",
    ):
        rows = await search_sources(query, httpx.MockTransport(respond))
        assert [r["url"] for r in rows] == ["https://example.org/0"]


async def test_dedup_keeps_answer_even_when_another_index_only_has_headline():
    def respond(req):
        if req.url.host == "html.duckduckgo.com":
            return httpx.Response(
                200,
                text='<a class="result__a" href="https://example.org/medidor">Medidor óptico</a><span class="result__snippet">El medidor óptico registra la intensidad de la luz incidente.</span>',
            )
        if req.url.host == "www.bing.com":
            return httpx.Response(
                200,
                text="<rss><channel><item><title>Medidor óptico</title><link>https://example.org/medidor?utm_source=rss</link></item></channel></rss>",
            )
        return httpx.Response(503)

    rows = await search_sources("medidor óptico", httpx.MockTransport(respond))
    assert len(rows) == 1 and "intensidad de la luz" in rows[0]["snippet"]


@pytest.mark.parametrize("choice", ["0", "other"])
async def test_laya_can_select_a_literal_web_answer_or_defer(engine, choice):
    sentence = "El sonómetro mide el nivel de presión sonora en un lugar determinado."

    def respond(req):
        if req.url.host == "www.bing.com":
            return httpx.Response(
                200,
                text=f"<rss><channel><item><title>El sonómetro</title>"
                f"<link>https://example.org/sonometro</link><description>{sentence}</description>"
                "</item></channel></rss>",
            )
        return httpx.Response(503)

    class Local:
        installed = True
        asked = False

        async def choose(self, question, instruction, options):
            if "direct" in options:
                return "direct"
            assert options["0"] == sentence and "other" in options
            self.asked = True
            return choice

    engine.laya = Local()
    engine.internet.transport = httpx.MockTransport(respond)
    result = await engine.handle(ALICE, "Busca en la web: para qué sirve un sonómetro")
    assert engine.laya.asked and result["model_turns"] == 0
    assert result["state"] == ("APPLIED" if choice == "0" else "PARTIAL")
    if choice == "0":
        assert "example.org" in result["text"] and "nivel de presión sonora" in result["text"]


async def test_google_weather_uses_requested_coordinates_and_day(engine):
    save_value(engine.store, "app.preferences", {"weather_provider": "google"})
    engine.internet.vault.set("google.weather", "sample-key")
    calls = []

    def respond(req):
        calls.append(req.url.host)
        if req.url.host.startswith("geocoding"):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"name": "Lima", "country": "Perú", "latitude": -12.05, "longitude": -77.04}
                    ]
                },
            )
        assert req.url.params["location.latitude"] == "-12.05"
        assert req.url.params["location.longitude"] == "-77.04"
        assert req.url.params["days"] == "3"
        return httpx.Response(
            200,
            json={
                "forecastDays": [
                    {
                        "displayDate": {"year": day.year, "month": day.month, "day": day.day},
                        "minTemperature": {"degrees": 18 + index},
                        "maxTemperature": {"degrees": 28},
                    }
                    for index, day in enumerate(date.today() + timedelta(days=i) for i in range(3))
                ]
            },
        )

    engine.internet.transport = httpx.MockTransport(respond)
    result = await engine.handle(ALICE, "¿Qué tiempo hará pasado mañana en Lima?")
    assert result["state"] == "APPLIED" and result["model_turns"] == 0
    assert "Lima, Perú" in result["text"] and "20 y 28" in result["text"]
    assert calls == ["geocoding-api.open-meteo.com", "weather.googleapis.com"]


async def test_causal_question_uses_explanation_from_matching_reference(engine):
    def respond(req):
        if req.url.host == "es.wikipedia.org":
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {
                                "title": "Aurora",
                                "extract": "La aurora es un fenómeno luminoso visible en nuestra atmósfera. "
                                "Se produce cuando las partículas cargadas interactúan con gases atmosféricos.",
                                "fullurl": "https://es.wikipedia.org/wiki/Aurora",
                            },
                            {
                                "title": "Premio Aurora",
                                "extract": "El Premio Aurora fue creado para distinguir a los autores más populares.",
                                "fullurl": "https://es.wikipedia.org/wiki/Premio_Aurora",
                            },
                        ]
                    }
                },
            )
        return httpx.Response(503)

    engine.internet.transport = httpx.MockTransport(respond)
    result = await engine.handle(ALICE, "Busca en la web: cómo se forma la aurora")
    assert result["state"] == "APPLIED" and result["model_turns"] == 0
    assert "partículas cargadas" in result["text"]
    assert [row["title"] for row in result["sources"]] == ["Aurora"]
