import asyncio

import pytest

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity, PolicyError
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store

MEMBER = Identity("ana", "member", "web")


class Reasoner:
    progressive_tools = True

    def __init__(self):
        self.calls = []

    async def turn(self, messages, tools):
        self.calls.append((messages, tools))
        return {"role": "assistant", "content": "Respuesta de conversación."}


@pytest.fixture
def home(tmp_path):
    store = Store(tmp_path / "hybrid.sqlite")
    gateway = SimulatedGateway()
    gateway.add_node("desk", "Escritorio", "Estudio")
    engine = Engine(store, gateway)
    engine.model = Reasoner()
    try:
        yield engine
    finally:
        store.close()


async def test_clear_order_uses_receipt_and_bypasses_busy_model(home):
    async with home.inference_lock:
        result = await asyncio.wait_for(
            home.handle(MEMBER, "Enciende la luz del escritorio", request_id="hybrid_01"), 1
        )
    assert result["route"] == "decision" and result["model_turns"] == 0
    assert result["request_id"] == "hybrid_01" and result["elapsed_ms"] >= 0
    assert result["results"][0]["changed_ids"] == ["light.desk"]
    assert home.gateway.applied_count == 1
    reply = await home.handle(MEMBER, "¿Qué has hecho?")
    assert reply["route"] == "reasoning" and reply["model_turns"] == 1
    assert result["out"] in home.model.calls[0][0][1]["content"]


async def test_routed_confirmation_preserves_identity_and_never_replans(home):
    home.gateway.entities["light.desk"]["risk"] = 2
    pending = await home.handle(MEMBER, "Pon la luz del escritorio al 40 por ciento")
    assert pending["state"] == "AWAITING_CONFIRMATION" and not home.gateway.applied_count
    assert (await home.handle(MEMBER, "Hola"))["cmd_id"] == pending["cmd_id"]
    with pytest.raises(PolicyError):
        await home.confirm(Identity("luis", "admin", "web"), pending["cmd_id"])
    result = await home.confirm(MEMBER, pending["cmd_id"])
    assert result["route"] == "decision" and result["state"] == "APPLIED"
    assert home.gateway.applied_count == 1 and not home.model.calls
    with pytest.raises(PolicyError):
        await home.confirm(MEMBER, pending["cmd_id"])


async def test_guest_cannot_activate_device_through_classifier(home):
    guest = Identity("visita", "guest", "web")
    result = await home.handle(guest, "Enciende la luz del escritorio")
    assert result["state"] == "DENIED" and not home.gateway.applied_count
    assert not home.model.calls


@pytest.mark.parametrize(
    ("text", "wire"),
    [
        ("Compara las noticias de economía y su impacto en mi agenda", "news__headlines"),
        ("¿Qué tiempo hará mañana y qué me recomiendas llevar?", "weather__current"),
    ],
)
async def test_specialist_available_on_first_reasoning_turn(home, text, wire):
    reply = await home.handle(MEMBER, text)
    assert reply["route"] == "reasoning"
    names = {item["function"]["name"] for item in home.model.calls[0][1]}
    assert wire in names
    if "mi agenda" in text:
        assert {"news__headlines", "calendar__agenda"} <= names
        assert not names & {"web__search", "web__read"}


def test_public_news_topic_isolates_public_subject_from_personal_agenda():
    from heyraspi.core.agent import public_news_topic

    assert public_news_topic(
        "Compara las noticias de economía y su impacto en mi agenda"
    ) == "economia"
    assert public_news_topic("Compara las noticias de mi agenda") == ""


async def test_personal_agenda_is_never_sent_to_public_news_provider(home):
    text = "Compara las noticias de economía y su impacto en mi agenda"
    agent = home.agent
    session = agent.new_session(MEMBER, text, "news-agenda-private-001")
    assert {"news.headlines", "calendar.agenda"} <= set(session.names.values())
    assert not {"web.search", "web.read"} & set(session.names.values())

    observed = []

    async def public_news_only(tool, arguments, identity):
        observed.append((tool, arguments))
        return {
            "state": "APPLIED",
            "text": "Noticias públicas recuperadas.",
            "results": [{
                "url": "https://example.test/economia",
                "title": "Economía - Medio",
                "publisher": "Medio",
                "snippet": "Resumen público de economía.",
            }],
        }

    home.internet.call = public_news_only
    session.remaining.append({
        "id": "news-agenda-call",
        "name": "news.headlines",
        "arguments": {"topic": "economia y su impacto en mi agenda"},
    })
    assert await agent.execute_calls(session, None) is None
    assert observed == [("news.headlines", {"topic": "economia"})]
    assert session.receipts[0]["state"] == "APPLIED"


async def test_personal_context_blocks_injected_web_search(home):
    text = "Explica qué es mi sistema de domótica y, si hace falta, busca en Internet"
    agent = home.agent
    session = agent.new_session(MEMBER, text, "private-web-guard-001")
    assert "web.search" not in session.names.values()
    observed = []

    async def forbidden_external_call(tool, arguments, identity):
        observed.append((tool, arguments))
        raise AssertionError("La información personal no debe salir a Internet")

    home.internet.call = forbidden_external_call
    session.remaining.append({
        "id": "injected-private-search",
        "name": "web.search",
        "arguments": {"query": "mi sistema de domótica"},
    })
    assert await agent.execute_calls(session, None) is None
    assert observed == []
    assert session.receipts[0]["state"] == "DENIED"


async def test_personal_context_blocks_direct_research_path(home):
    from heyraspi.core.agent import Session
    from heyraspi.core.models import Proposal

    text = "Explica qué es mi sistema de domótica y, si hace falta, busca en Internet"
    session = Session(
        MEMBER,
        "private-direct-research-001",
        [],
        [],
        {},
        user_text=text,
        route="research",
    )
    observed = []

    async def forbidden_external_call(tool, arguments, identity):
        observed.append((tool, arguments))
        raise AssertionError("La información personal no debe salir a Internet")

    home.internet.call = forbidden_external_call
    result = await home.agent.research(
        session, text, None, Proposal("web.search", {"query": text})
    )
    assert result["state"] == "DENIED"
    assert observed == []


async def test_direct_personal_news_research_sends_only_public_topic(home):
    from heyraspi.core.agent import Session
    from heyraspi.core.models import Proposal

    text = "Compara las noticias de economía y su impacto en mi agenda"
    session = Session(
        MEMBER,
        "private-direct-news-001",
        [],
        [],
        {},
        user_text=text,
        route="research",
    )
    observed = []

    async def public_news_only(tool, arguments, identity):
        observed.append((tool, arguments))
        return {
            "state": "UNAVAILABLE",
            "text": "Proveedor de noticias no disponible en esta prueba.",
            "results": [],
        }

    home.internet.call = public_news_only
    result = await home.agent.research(
        session,
        text,
        None,
        Proposal("news.headlines", {"topic": "economia y su impacto en mi agenda"}),
    )
    assert observed == [("news.headlines", {"topic": "economia"})]
    assert result["state"] == "UNAVAILABLE"


async def test_timer_result_answers_question_and_respects_disabled_plugin(home):
    result = await home.handle(MEMBER, "Mis temporizadores")
    assert result["route"] == "decision" and "ningún" in result["text"].lower()
    home.store.execute(
        "INSERT OR REPLACE INTO setting VALUES('plugin.temporizador.enabled','false')"
    )
    result = await home.handle(MEMBER, "Mis temporizadores")
    assert result["state"] == "FAILED" and not home.model.calls


async def test_configured_generation_stays_cold_for_local_orders(home):
    class LazyModel(Reasoner):
        ready = False
        task = None

    home.model = LazyModel()
    assert home.model_status() == "configured"
    result = await home.handle(MEMBER, "Hola")
    assert result["route"] == "decision" and home.model.task is None


async def test_domestic_sensor_and_context_never_use_weather_or_calculator(home):
    home.gateway.entities.pop("light.desk")
    home.gateway.entities["sensor.desk"]["area"] = "Dormitorio"
    home.gateway.add_node("living", "Salón", "Salón")
    home.gateway.entities.pop("sensor.living")
    first = await home.handle(MEMBER, "¿Qué temperatura hace en el dormitorio?")
    assert first["results"][0]["name"] == "sensor.read"
    assert first["results"][0]["device_state"]["temperature"] is not None
    follow = await home.handle(MEMBER, "¿Y qué humedad hay?")
    assert follow["results"][0]["name"] == "sensor.read"
    both = await home.handle(MEMBER, "Dime la temperatura y la humedad del dormitorio.")
    assert both["results"][0]["name"] == "sensor.read"
    explicit = await home.handle(MEMBER, "Qué temperatura marca el sensor del dormitorio?")
    assert explicit["results"][0]["name"] == "sensor.read"
    missing = await home.handle(MEMBER, "¿Qué temperatura hace en el salón?")
    assert missing["state"] == "NEEDS_INPUT" and not missing["results"]
    await home.handle(MEMBER, "Enciende la luz del salón.")
    for phrase, brightness in (("Ponla al 35 por ciento.", 35), ("Súbela al 80 por ciento.", 80)):
        result = await home.handle(MEMBER, phrase)
        assert result["results"][0]["name"] == "lights.set"
        assert home.gateway.entities["light.living"]["state"]["brightness"] == brightness
    before = home.gateway.applied_count
    no = await home.handle(MEMBER, "No enciendas la luz del salón.")
    assert no["state"] == "REPLY" and not no["results"]
    assert home.gateway.applied_count == before and not home.model.calls


async def test_unrelated_single_word_does_not_trigger_weather(home):
    class WrongSelector:
        installed = True

        async def choose(self, *args):
            return "weather.current"

    home.laya = WrongSelector()
    result = await home.handle(MEMBER, "Patata.")
    assert result["state"] == "NEEDS_INPUT"
    assert not result["results"]
    assert not home.model.calls
