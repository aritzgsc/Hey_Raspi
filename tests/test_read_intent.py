from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from heyraspi.preferences import save_value
from heyraspi.web.app import create_app


@pytest.fixture
def panel(tmp_path, monkeypatch):
    monkeypatch.delenv("HEYRASPI_CORE_ENDPOINT", raising=False)
    monkeypatch.delenv("HEYRASPI_LLM_MODEL", raising=False)
    app = create_app(tmp_path, bootstrap_token="temporary-bootstrap")
    engine = app.state.engine
    engine.laya = None
    save_value(engine.store, "app.preferences", {"weather_provider": "open_meteo"})
    engine.internet.transport = httpx.MockTransport(lambda req: httpx.Response(503))
    with TestClient(app) as client:
        credentials = {"username": "ana", "password": "Una clave temporal de pruebas"}
        client.post(
            "/api/v1/setup/admin", json={**credentials, "setup_token": "temporary-bootstrap"}
        ).raise_for_status()
        client.headers["X-CSRF-Token"] = client.post("/api/v1/auth/login", json=credentials).json()[
            "csrf"
        ]
        yield client


@pytest.mark.parametrize(
    ("question", "tool", "args"),
    [
        ("¿Qué tengo el 12 de enero de 2027?", "calendar.agenda", {"date": "2027-01-12"}),
        (
            "¿Tengo un hueco el 19/12/2027 por la tarde?",
            "calendar.agenda",
            {"date": "2027-12-19", "daypart": "afternoon"},
        ),
        ("¿Ando libre este viernes?", "calendar.agenda", {"period": "viernes"}),
        (
            "Échale un vistazo a lo que tengo apuntado para mañana",
            "calendar.agenda",
            {"period": "tomorrow"},
        ),
        ("¿Con quién he quedado hoy?", "calendar.agenda", {"period": "today"}),
        (
            "¿Salgo en manga corta por Murcia esta tarde?",
            "weather.current",
            {"period": "today", "daypart": "afternoon", "location": "Murcia"},
        ),
        (
            "¿Hará fresco si llego en tren a Teruel mañana?",
            "weather.current",
            {"period": "tomorrow", "location": "Teruel"},
        ),
        (
            "¿Tengo la tarde despejada el martes?",
            "calendar.agenda",
            {"period": "martes", "daypart": "afternoon"},
        ),
        ("¿Qué tengo apuntado para el fin de semana?", "calendar.agenda", {"period": "weekend"}),
        (
            "¿Cuál es la primera reunión que tengo esta semana?",
            "calendar.agenda",
            {"period": "week", "limit": 1},
        ),
        (
            "¿Tengo un hueco mañana por la mañana?",
            "calendar.agenda",
            {"period": "tomorrow", "daypart": "morning"},
        ),
        (
            "¿Me llevo paraguas si salgo por Oviedo mañana?",
            "weather.current",
            {"period": "tomorrow", "location": "Oviedo"},
        ),
        (
            "En Burgos, ¿qué máxima dan para pasado mañana?",
            "weather.current",
            {"period": "day_after_tomorrow", "location": "Burgos"},
        ),
        (
            "¿Hará fresco por Granada el jueves?",
            "weather.current",
            {"period": "jueves", "location": "Granada"},
        ),
        (
            "Ponme al día de lo que está pasando en Portugal",
            "news.headlines",
            {"topic": "Portugal"},
        ),
        (
            "¿Qué ha salido hoy en la prensa sobre energía solar?",
            "news.headlines",
            {"topic": "energía solar", "period": "today"},
        ),
        ("¿Qué te conté sobre mi bicicleta?", "memory.list", {"query": "mi bicicleta"}),
    ],
)
def test_panel_routes_paraphrases(panel, question, tool, args):
    reply = panel.post("/api/v1/chat", json={"text": question})
    reply.raise_for_status()
    calls = [call for step in reply.json().get("steps", []) for call in step["tools"]]
    assert [(call["name"], call["arguments"]) for call in calls] == [(tool, args)]


def panel_calls(panel, text):
    response = panel.post("/api/v1/chat", json={"text": text})
    response.raise_for_status()
    return [call for step in response.json().get("steps", []) for call in step["tools"]]


def test_same_ellipsis_continues_the_last_read_in_this_conversation(panel):
    panel_calls(panel, "¿Qué tengo mañana?")
    calls = panel_calls(panel, "¿Y el viernes?")
    assert [(c["name"], c["arguments"]) for c in calls] == [
        ("calendar.agenda", {"period": "viernes"})
    ]


def test_personal_fact_is_retrieved_without_sending_it_to_web(panel):
    panel_calls(panel, "Recuerda que mi bici es una Orbea")
    r = panel.post("/api/v1/chat", json={"text": "¿Sabes qué marca era mi bici?"}).json()
    assert r["results"][0]["name"] == "memory.list" and "Orbea" in r["text"]


def test_selector_gets_recent_read_and_session_context_but_no_private_fact(panel):
    engine = panel.app.state.engine
    panel_calls(panel, "Guarda en tu memoria que mi bicicleta es amarilla")
    panel_calls(panel, "¿Qué tengo mañana?")
    seen = []

    class Selector:
        installed = True

        async def choose(self, text, question, options):
            seen.append(text)
            return "direct" if "direct" in options else None

    engine.laya = Selector()
    assert panel_calls(panel, "¿Y el viernes?")[0]["name"] == "calendar.agenda"
    assert len(seen) == 1 and "calendar.agenda" in seen[0] and "viernes" in seen[0]
    assert "habitaciones_con_sensor" in seen[0] and "bicicleta es amarilla" not in seen[0]


def test_weather_scope_and_hourly_values_go_through_the_panel(panel):
    requests = []

    def answer(req):
        requests.append(req)
        if req.url.host.startswith("geocoding"):
            assert req.url.params["name"] == "Cádiz"
            return httpx.Response(
                200, json={"results": [{"name": "Cádiz", "latitude": 36.5, "longitude": -6.3}]}
            )
        return httpx.Response(
            200,
            json={
                "hourly": {
                    "time": [f"{date.today().isoformat()}T{hour}:00" for hour in (10, 13, 18, 21)],
                    "wind_speed_10m": [70, 18, 26, 85],
                    "temperature_2m": [0, 20, 21, 8],
                    "precipitation_probability": [99, 10, 20, 100],
                }
            },
        )

    panel.app.state.engine.internet.transport = httpx.MockTransport(answer)
    r = panel.post(
        "/api/v1/chat", json={"text": "¿Puedes mirar si soplará viento en Cádiz esta tarde?"}
    ).json()
    assert (
        len(requests) == 2
        and r["state"] == "APPLIED"
        and "26 km/h" in r["text"]
        and "20 %" in r["text"]
    )


def test_semantic_route_rejects_invented_city_without_searching(panel):
    engine = panel.app.state.engine

    class Selector:
        installed = True

        async def choose(self, *args):
            return "weather.current"

    class Parser:
        async def extract_read(self, text, domain):
            return {"kind": "weather.current", "value": "Osaka"}

        async def turn(self, *args):
            pytest.fail("No pedir otra generación para una ciudad sin confirmar")

    engine.laya, engine.model = Selector(), Parser()
    r = panel.post("/api/v1/chat", json={"text": "¿Cómo pinta la salida hacia Segovia?"}).json()
    assert r["state"] == "NEEDS_INPUT" and not r["results"] and r["model_turns"] == 1


def test_an_unrelated_turn_clears_the_previous_read(panel):
    panel_calls(panel, "¿Qué tengo mañana?")
    panel_calls(panel, "Hola")
    assert not panel_calls(panel, "¿Y el viernes?")


def test_clarification_uses_only_offered_countries_and_keeps_day(panel):
    queries = []

    def respond(req):
        if req.url.host.startswith("geocoding"):
            queries.append(req.url.params["name"])
            hits = [
                {
                    "name": "Córdoba",
                    "country": "España",
                    "country_code": "ES",
                    "population": 300000,
                    "latitude": 37.88,
                    "longitude": -4.77,
                }
            ]
            if "," not in queries[-1]:
                hits.append({**hits[0], "country": "Argentina", "country_code": "AR"})
            return httpx.Response(200, json={"results": hits})
        return httpx.Response(
            200,
            json={
                "daily": {
                    "time": ["2026-11-18", "2026-11-19"],
                    "temperature_2m_min": [3, 4],
                    "temperature_2m_max": [12, 13],
                }
            },
        )

    panel.app.state.engine.internet.transport = httpx.MockTransport(respond)
    response = panel.post("/api/v1/chat", json={"text": "¿Lloverá mañana en Córdoba?"}).json()
    assert response["state"] == "NEEDS_INPUT"
    calls = panel_calls(panel, "La de España")
    assert calls and calls[0]["arguments"] == {"period": "tomorrow", "location": "Córdoba, España"}
    assert queries == ["Córdoba", "Córdoba, España"]
