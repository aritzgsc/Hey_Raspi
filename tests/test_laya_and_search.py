import asyncio
import json
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from heyraspi.core.decision import direct_candidate, reading_options
from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.core.read_intent import compound_request, other_task, read_hint, resolve_read
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.integrations.internet import search_sources
from heyraspi.integrations.search_query import in_period, published_day
from heyraspi.llm.laya import Laya
from heyraspi.memory.store import Store


@pytest.mark.parametrize(
    ("question", "tool", "args"),
    [
        ("Lee mi agenda", "calendar.agenda", {}),
        ("Pon música de Bach", "media.play", {"query": "bach"}),
        ("¿A cuánto cotiza Apple?", "stocks.quote", {"symbol": "AAPL"}),
        ("Guarda que me gusta el café", "memory.remember", {"text": "me gusta el café"}),
        ("Borra el recuerdo 12", "memory.forget", {"id": 12}),
        ("Cancela el temporizador 9ad0fa32", "timer.cancel", {"id": "9ad0fa32"}),
    ],
)
def test_bound_actions(question, tool, args):
    assert (p := direct_candidate(question, {}))
    assert (p.tool, p.args) == (tool, args)


def test_ambiguous_lists_and_side_effects_are_not_routed():
    for q in (
        "Pon música si se va Ana",
        "¿Cómo se borra el recuerdo 12?",
        "Pon música y apaga la lámpara",
        "Enséñame mis recuerdos de Bilbao",
        "Dime qué tengo en mi agenda mañana",
    ):
        assert not direct_candidate(q, {})
        assert not reading_options(q)
    assert reading_options("Quisiera ver mis temporizadores activos") == {
        "timer.list": "listar temporizadores"
    }


def test_calendar_windows_reject_last_week_yesterday_and_future():
    now = date(2026, 11, 18)
    assert in_period("esta semana", date(2026, 11, 16), now, 7)
    assert not in_period("esta semana", date(2026, 11, 15), now, 7)
    assert not in_period("hoy", date(2026, 11, 17), now, 1)
    assert not in_period("este mes", date(2026, 11, 19), now, 31)
    assert not in_period("hoy", None, now, 1)


async def test_search_dated_news_ignores_stale_undated_and_homonym():
    now = datetime.now(UTC)
    old = (now - timedelta(days=60)).isoformat()

    def respond(req):
        if req.url.host != "news.google.com":
            return httpx.Response(200, text="<rss/>")
        assert "when:7d" in req.url.params["q"]
        items = [
            ("ESA lanza una misión", now.isoformat()),
            ("ESA lanzamiento anterior", old),
            ("La noticia de esa plaza", now.isoformat()),
            ("ESA sin datar", ""),
        ]
        rows = "".join(
            f"<item><title>{title}</title><link>https://example.org/{i}</link><pubDate>{stamp}</pubDate></item>"
            for i, (title, stamp) in enumerate(items)
        )
        return httpx.Response(200, text=f"<rss><channel>{rows}</channel></rss>")

    rows = await search_sources(
        "¿Qué noticias hay esta semana sobre la ESA?", httpx.MockTransport(respond)
    )
    assert [r["title"] for r in rows] == ["ESA lanza una misión"]


@pytest.mark.parametrize("pick", ["direct", None])
async def test_bound_action_does_not_call_generator_if_laya_abstains(tmp_path, pick):
    class Local:
        installed = True

        async def choose(self, *args):
            return pick

    class Generator:
        async def turn(self, *args):
            pytest.fail("Una consulta de agenda no necesita generación")

    store = Store(tmp_path / "test.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        engine.laya = Local()
        engine.model = Generator()
        reply = await engine.handle(Identity("user", "member", "web"), "Lee mi agenda")
        assert reply["state"] == "NEEDS_INPUT" and reply["model_turns"] == 0
        assert reply["selector"] == ("Laya" if pick else "Fallback determinista")
    finally:
        store.close()


async def test_wikidata_historical_capital_is_not_used(tmp_path):
    def claim(qid, rank, end=False):
        return {
            "rank": rank,
            "qualifiers": {"P582": [{}]} if end else {},
            "mainsnak": {"snaktype": "value", "datavalue": {"value": {"id": qid}}},
        }

    def respond(req):
        if req.url.params.get("titles") == "Portugal":
            return httpx.Response(
                200,
                json={
                    "entities": {
                        "Q45": {
                            "id": "Q45",
                            "labels": {},
                            "claims": {
                                "P36": [claim("Q1", "preferred", True), claim("Q597", "normal")]
                            },
                        }
                    }
                },
            )
        assert req.url.params["ids"] == "Q597"
        return httpx.Response(
            200, json={"entities": {"Q597": {"labels": {"es": {"value": "Lisboa"}}}}}
        )

    store = Store(tmp_path / "test.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        engine.internet.transport = httpx.MockTransport(respond)
        result = await engine.handle(
            Identity("x", "member", "web"), "Busca en la web: ¿Cuál es la capital de Portugal?"
        )
        assert (
            result["state"] == "APPLIED"
            and "Lisboa" in result["out"]
            and result["sources"][0]["url"].endswith("#P36")
        )
    finally:
        store.close()


async def test_official_release_uses_current_metadata(tmp_path):
    def respond(req):
        assert str(req.url) == "https://pypi.org/pypi/django/json"
        return httpx.Response(
            200,
            json={
                "info": {"name": "Django", "version": "7.2"},
                "urls": [{"upload_time_iso_8601": "2026-11-18T09:00:00Z", "yanked": False}],
            },
        )

    store = Store(tmp_path / "test.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        engine.internet.transport = httpx.MockTransport(respond)
        result = await engine.handle(
            Identity("x", "member", "web"), "Busca en la web: ¿Cuál es la última versión de Django?"
        )
        assert (
            result["state"] == "APPLIED" and "7.2" in result["out"] and result["model_turns"] == 0
        )
    finally:
        store.close()


def test_publication_day_uses_local_calendar_and_preserves_date_only():
    for value in ("2026-11-17T23:30:00+00:00", "2026-11-18T01:30:00+05:00"):
        assert published_day(value) == datetime.fromisoformat(value).astimezone().date()
    assert published_day("2026-11-18") == date(2026, 11, 18)


async def test_read_abstention_without_generator_asks_to_clarify(tmp_path):
    class Local:
        installed = True

        async def choose(self, *args):
            return None

    store = Store(tmp_path / "test.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        engine.laya = Local()
        result = await engine.handle(
            Identity("x", "member", "web"), "Quisiera ver mis temporizadores activos"
        )
        assert result["state"] == "NEEDS_INPUT"
        assert result["model_turns"] == 0 and not result["results"]
    finally:
        store.close()


async def test_laya_metrics_report_selection_and_abstention(tmp_path):
    class StubLaya(Laya):
        @property
        def installed(self):
            return True

        def __init__(self, folder):
            super().__init__(folder)
            self.prediction = ("direct", 0.81, 0.64)

        def _predict(self, text, question, options):
            return self.prediction

    laya = StubLaya(tmp_path)
    result = await laya.choose_with_metrics(
        "enciende la luz", "¿Qué pide?", {"direct": "orden", "other": "otra"}
    )
    assert result.choice == "direct"
    assert result.status == "selected"
    assert result.elapsed_ms >= 0
    assert result.top_probability == 0.81 and result.margin == 0.64
    assert await laya.choose("enciende la luz", "¿Qué pide?", {"direct": "orden"}) == "direct"
    laya.prediction = (None, 0.55, 0.02)
    abstained = await laya.choose_with_metrics(
        "no queda claro", "¿Qué pide?", {"direct": "orden", "other": "otra"}
    )
    assert abstained.choice is None and abstained.status == "abstained"


async def test_qwen_fallback_does_not_turn_math_into_a_weather_read():
    import asyncio

    class Selector:
        installed = True

        async def choose(self, *args):
            return None

    class Fallback:
        async def extract_read(self, text, domain):
            return {"kind": "calculation", "value": ""}

    class EngineStub:
        laya = Selector()
        model = Fallback()
        research_model = None
        inference_lock = asyncio.Lock()
        research_lock = asyncio.Lock()

    timings = {"laya_ms": 0.0, "fallback_ms": 0.0}
    proposal, label, turns = await resolve_read(
        EngineStub(), "¿Cuánto es 25 por 12?", None, "¿Cuánto es 25 por 12?", timings=timings
    )
    assert proposal is None
    assert label == "Qwen fallback: calculation"
    assert turns == 1 and timings["fallback_ms"] >= 0


def test_compound_request_is_not_discarded_as_a_single_read():
    request = "Apaga la luz del salón y dime qué tiempo hará mañana en Bilbao"
    assert compound_request(request)
    assert not other_task(request)
    assert read_hint(request) is None
    assert compound_request("Pon un temporizador de dos minutos y añade leche a la lista de la compra")
    assert not compound_request("¿Qué tiempo hará mañana y el sábado?")
    assert read_hint("¿Qué tiempo hará mañana y el sábado?") == "weather.current"


async def test_qwen_fallback_preserves_compound_request_for_the_planner():
    import asyncio

    class Selector:
        installed = True

        async def choose(self, *args):
            return None

    class Fallback:
        async def extract_read(self, text, domain):
            return {"kind": "composite", "value": ""}

    class EngineStub:
        laya = Selector()
        model = Fallback()
        research_model = None
        inference_lock = asyncio.Lock()
        research_lock = asyncio.Lock()

    request = "Apaga la luz del salón y dime qué tiempo hará mañana en Bilbao"
    proposal, label, turns = await resolve_read(
        EngineStub(), request, None, request
    )
    assert proposal is None
    assert label == "Qwen fallback: composite"
    assert turns == 1



async def test_compound_request_overrides_a_single_weather_fallback():
    class Selector:
        installed = True

        async def choose(self, *args):
            return "weather.current"

    class Fallback:
        async def extract_read(self, text, domain):
            return {"kind": "weather.current", "value": "Bilbao"}

    class EngineStub:
        laya = Selector()
        model = Fallback()
        research_model = None
        inference_lock = asyncio.Lock()
        research_lock = asyncio.Lock()

    request = "Apaga la luz del salón y dime qué tiempo hará mañana en Bilbao"
    proposal, label, turns = await resolve_read(EngineStub(), request, None, request)
    assert proposal is None
    assert label == "Qwen fallback: composite"
    assert turns == 1


@pytest.mark.parametrize(
    ("choice", "hint", "question", "expected_tool", "expected_label"),
    [
        ("reason", "weather.current", "¿Qué tiempo hará mañana en Bilbao?", "assistant.reason", "Laya"),
        ("other", "weather.current", "¿Qué tiempo hará mañana en Bilbao?", None, "Laya"),
        (None, "weather.current", "¿Qué tiempo hará mañana en Bilbao?", "weather.current", "Fallback determinista"),
        ("calendar.agenda", "weather.current", "¿Qué tengo en mi agenda mañana?", "calendar.agenda", "Laya"),
    ],
)
async def test_laya_can_override_lexical_read_hint(
    choice, hint, question, expected_tool, expected_label
):
    class Selector:
        def __init__(self):
            self.installed = True
            self.options = None

        async def choose(self, text, prompt, options):
            self.options = options
            return choice

    class EngineStub:
        model = None
        research_model = None

        def __init__(self):
            import asyncio

            self.laya = Selector()
            self.inference_lock = asyncio.Lock()
            self.research_lock = asyncio.Lock()

    engine = EngineStub()
    proposal, label, turns = await resolve_read(engine, question, hint, question)
    assert label == expected_label
    assert (proposal.tool if proposal else None) == expected_tool
    assert set(engine.laya.options) == {
        "weather.current", "calendar.agenda", "news.headlines", "memory.list", "reason", "other"
    }
    assert turns == 0


def test_local_reasoning_prompt_uses_local_sources_then_web_automatically(tmp_path):
    from heyraspi.core.agent import Agent

    store = Store(tmp_path / "grounded-reason.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        session = Agent(engine).new_session(
            Identity("alice", "member", "web"),
            "Explica qué es una Raspberry Pi",
            "grounded-knowledge-001",
            local_reason=True,
        )
        system = session.messages[0]["content"]
        assert "knowledge.search" in system
        assert "web.search" in system and "web.read" in system
        assert "automáticamente" in system
        assert "no preguntes" in system
        assert "No inventes" in system
        assert {
            item["function"]["name"] for item in session.tools
        } == {"knowledge__search", "web__search", "web__read"}
        agent = Agent(engine)
        assert agent.prepare_grounded_reasoning(session, "Explica qué es una Raspberry Pi")
        assert [call["name"] for call in session.remaining] == ["knowledge.search"]
    finally:
        store.close()


def test_personal_grounded_reasoning_does_not_expose_private_context_to_web(tmp_path):
    from heyraspi.core.agent import Agent

    store = Store(tmp_path / "private-grounding.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        session = Agent(engine).new_session(
            Identity("alice", "member", "web"),
            "Explica qué es mi sistema de domótica y, si hace falta, busca en Internet",
            "private-grounding-001",
            local_reason=True,
        )
        assert "knowledge.search" in session.names.values()
        assert "web.search" not in session.names.values()
        assert "web.read" not in session.names.values()
    finally:
        store.close()


@pytest.mark.asyncio
async def test_local_reasoning_automatically_searches_web_when_rag_is_insufficient(tmp_path):
    from heyraspi.core.agent import Agent

    class Model:
        async def turn(self, messages, tools):
            assert any(item["role"] == "tool" and "web__search" in item["name"] for item in messages)
            return {"role": "assistant", "content": json.dumps({
                "out": "La Raspberry Pi es un ordenador de placa única. Fuente: documentación pública."
            })}

    store = Store(tmp_path / "automatic-web-fallback.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        calls = []
        # Fixture en el ámbito del test para que tanto el mock como las
        # aserciones finales comparen exactamente la misma fuente.
        sources = [{
            "url": "https://www.raspberrypi.com/documentation/",
            "title": "Raspberry Pi Documentation",
            "publisher": "Raspberry Pi",
            "snippet": "Raspberry Pi is a series of small single-board computers.",
        }]

        async def internet_call(tool, arguments, identity):
            calls.append((tool, arguments))
            # Contrato real de Internet.call: results alimenta a Qwen y sources
            # conserva las referencias completas para la respuesta final.
            return {
                "state": "APPLIED",
                "text": "Se han encontrado fuentes públicas.",
                "retrieved_at": "2026-12-06T12:00:00+00:00",
                "results": sources,
                "sources": sources,
            }

        engine.internet.call = internet_call
        engine.model = Model()
        agent = Agent(engine)
        question = "Explica qué es una Raspberry Pi"
        session = agent.new_session(
            Identity("alice", "member", "web"),
            question,
            "automatic-web-0001",
            local_reason=True,
        )
        assert agent.prepare_grounded_reasoning(session, question)
        result = await agent.advance(session, None)

        assert len(calls) == 1
        assert calls[0][0] == "web.search"
        assert calls[0][1]["query"].casefold() == "raspberry pi"
        assert session.grounding_satisfied is True
        assert session.route == "research"
        assert result["sources"] == sources
        assert result["sources"][0]["url"] == "https://www.raspberrypi.com/documentation/"
        assert "Raspberry Pi" in result["out"]
    finally:
        store.close()


@pytest.mark.asyncio
async def test_local_reasoning_reports_unknown_after_empty_web_fallback_without_asking(tmp_path):
    from heyraspi.core.agent import Agent

    class UnusedModel:
        calls = 0

        async def turn(self, messages, tools):
            self.calls += 1
            raise AssertionError("No debe generarse una respuesta sin evidencia")

    store = Store(tmp_path / "empty-web-fallback.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        searches = []

        async def empty_search(tool, arguments, identity):
            searches.append((tool, arguments))
            return {
                "state": "UNKNOWN",
                "text": "No hay resultados públicos relevantes.",
                "results": [],
            }

        engine.internet.call = empty_search
        model = UnusedModel()
        engine.model = model
        agent = Agent(engine)
        question = "Explica qué es una Raspberry Pi"
        session = agent.new_session(
            Identity("alice", "member", "web"),
            question,
            "empty-web-fallback-001",
            local_reason=True,
        )
        assert agent.prepare_grounded_reasoning(session, question)
        result = await agent.advance(session, None)

        assert len(searches) == 1
        assert searches[0][0] == "web.search"
        assert searches[0][1]["query"].casefold() == "raspberry pi"
        assert result["state"] == "UNKNOWN"
        assert "si me lo pides" not in result["out"].casefold()
        assert "no voy a inventar" in result["out"].casefold()
        assert model.calls == 0
    finally:
        store.close()


def test_guest_grounded_reasoning_uses_public_web_without_shared_knowledge(tmp_path):
    from heyraspi.core.agent import Agent

    store = Store(tmp_path / "guest-grounding.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        session = Agent(engine).new_session(
            Identity("guest", "guest", "web"),
            "Explica qué es una Raspberry Pi",
            "guest-grounding-001",
            local_reason=True,
        )
        assert "knowledge.search" not in session.names.values()
        assert {"web.search", "web.read"} <= set(session.names.values())
    finally:
        store.close()


@pytest.mark.parametrize(
    ("choice", "expected_state", "expected_selector", "model_expected"),
    [
        ("direct", "APPLIED", "Laya", False),
        (None, "APPLIED", "Fallback determinista", False),
        ("other", "REPLY", "Laya", True),
    ],
)
async def test_laya_controls_preparsed_shopping_proposals(
    tmp_path, choice, expected_state, expected_selector, model_expected
):
    class Selector:
        installed = True

        def __init__(self):
            self.options = None

        async def choose(self, text, question, options):
            self.options = options
            return choice

    class Model:
        progressive_tools = False

        def __init__(self):
            self.calls = 0

        async def turn(self, messages, tools):
            self.calls += 1
            return {
                "role": "assistant",
                "content": json.dumps({"out": "He entendido la petición."}),
                "tool_calls": [],
            }

    store = Store(tmp_path / "laya-shopping.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        selector, model = Selector(), Model()
        engine.laya, engine.model = selector, model
        result = await engine.handle(
            Identity("alice", "member", "web"),
            "Añade leche y pan a la lista de la compra",
        )
        assert result["state"] == expected_state
        assert result["selector"] == expected_selector
        assert result["routing"]["decisions"][0]["choice"] == choice
        assert result["routing"]["decisions"][0]["status"] == ("selected" if choice else "abstained")
        assert (model.calls > 0) is model_expected
        assert set(selector.options) == {"direct", "other"}
        assert "lista de la compra" in selector.options["direct"]
        if expected_state == "APPLIED":
            assert result["results"][0]["items"] == ["leche", "pan"]
    finally:
        store.close()


async def test_choose_laya_exposes_abstention_and_uncalibrated_scores():
    from heyraspi.core.read_intent import choose_laya
    from heyraspi.llm.laya import LayaDecision

    class Selector:
        async def choose_with_metrics(self, *args):
            return LayaDecision(None, 18.25, 0.55, 0.02, "abstained")

    timings = {"laya_ms": 0.0}
    metadata = {"decisions": []}
    choice = await choose_laya(
        Selector(), "petición ambigua", "¿Qué necesita?", {"reason": "razonar"},
        timings, metadata
    )
    assert choice is None
    assert timings["laya_ms"] == 18.25
    assert metadata["decisions"] == [
        {
            "question": "¿Qué necesita?",
            "choice": None,
            "status": "abstained",
            "elapsed_ms": 18.25,
            "top_score": 0.55,
            "margin": 0.02,
            "scores_calibrated": False,
        }
    ]


@pytest.mark.parametrize(
    ("configured", "expected"),
    [("1", 1), ("2", 2), ("4", 4), ("0", 4), ("5", 4), ("invalid", 4)],
)
def test_laya_cpu_thread_limit_is_configurable(monkeypatch, configured, expected):
    monkeypatch.setenv("HEYRASPI_LAYA_THREADS", configured)
    assert Laya.thread_count() == expected


def test_laya_cpu_thread_limit_defaults_to_four(monkeypatch):
    monkeypatch.delenv("HEYRASPI_LAYA_THREADS", raising=False)
    assert Laya.thread_count() == 4


@pytest.mark.parametrize(("choice", "expected_selector", "laya_installed"), [
    ("composite", "Laya", True),
    ("other", "Laya", True),
    (None, "Fallback Qwen", True),
    (None, "Fallback Qwen", False),
])
async def test_laya_routes_compound_tasks_before_qwen_uses_multiple_tools(
    tmp_path, choice, expected_selector, laya_installed
):
    class Selector:
        def __init__(self):
            self.installed = laya_installed
            self.options = None

        async def choose(self, text, question, options):
            self.options = options
            return choice

    class Model:
        progressive_tools = False

        def __init__(self):
            self.calls = 0
            self.available = set()

        async def turn(self, messages, tools):
            self.calls += 1
            self.available = {item["function"]["name"] for item in tools}
            if self.calls == 1:
                return {
                    "role": "assistant",
                    "content": json.dumps({"out": ""}),
                    "tool_calls": [
                        {
                            "id": "timer-call",
                            "type": "function",
                            "function": {
                                "name": "timer__set",
                                "arguments": json.dumps({"seconds": 120}),
                            },
                        },
                        {
                            "id": "shopping-call",
                            "type": "function",
                            "function": {
                                "name": "shopping__add",
                                "arguments": json.dumps({"items": ["leche"]}),
                            },
                        },
                    ],
                }
            return {
                "role": "assistant",
                "content": json.dumps(
                    {"out": "He añadido leche y preparado un temporizador de dos minutos."}
                ),
                "tool_calls": [],
            }

    store = Store(tmp_path / "compound-laya.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        selector, model = Selector(), Model()
        engine.laya, engine.model = selector, model
        result = await engine.handle(
            Identity("alice", "member", "web"),
            "Pon un temporizador de dos minutos y añade leche a la lista de la compra",
        )
        assert result["state"] == "APPLIED"
        assert result["selector"] == expected_selector
        if laya_installed:
            assert result["routing"]["decisions"][0]["choice"] == choice
            assert selector.options is not None
            assert set(selector.options) == {"composite", "other"}
        else:
            assert result["routing"]["decisions"] == []
            assert selector.options is None
        assert model.calls == 2
        assert {"timer__set", "shopping__add"} <= model.available
        assert {item["name"] for item in result["results"]} == {"timer.set", "shopping.add"}
        assert store.verify_audit()
    finally:
        store.close()
