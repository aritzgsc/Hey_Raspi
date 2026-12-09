import pytest

from heyraspi.core.calculator import calculate_expression, parse_math_request
from heyraspi.core.decision import direct_candidate


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("25 * 12", "300"),
        ("(25 + 5) * 4", "120"),
        ("20 / 5", "4"),
        ("20 / 100 * 150", "30"),
        ("1 / 3", "1/3 (aprox. 0,3333333333)"),
        ("(-4) ** 2", "16"),
    ],
)
def test_calculate_expression_is_deterministic(expression, expected):
    assert calculate_expression(expression) == expected


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("¿Cuánto es 25 por 12?", "25 * 12"),
        ("¿Cuántos 26 x 4?", "26 * 4"),
        ("¿Cuánto 48 ÷ 6?", "48 / 6"),
        ("Resuelve 17 × 3", "17 * 3"),
        ("Calcula veinticinco por doce", "25 * 12"),
        ("¿Cuánto es el 20 por ciento de 150?", "(20 / 100) * 150"),
        ("Calcula 25 al cuadrado", "25 ** 2"),
        ("Resuelve (25 + 5) * 4", "(25 + 5) * 4"),
        ("¿Cuánto es 1 entre 0?", "1 / 0"),
    ],
)
def test_parse_explicit_spanish_math_requests(question, expected):
    assert parse_math_request(question) == expected


def test_direct_candidate_routes_math_to_the_deterministic_tool():
    proposal = direct_candidate("¿Cuánto es 25 por 12?", {})
    assert proposal is not None
    assert proposal.tool == "math.calculate"
    assert proposal.args == {"expression": "25 * 12"}


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('whoami')",
        "open('/tmp/file')",
        "2 ** 100",
        "1 / 0",
        "1 + " + "1 + " * 40 + "1",
        "1e999",
    ],
)
def test_calculator_rejects_unsafe_or_unbounded_expressions(expression):
    with pytest.raises(ValueError):
        calculate_expression(expression)


def test_math_parser_does_not_capture_non_math_or_compound_requests():
    assert parse_math_request("¿Qué tiempo hace en Bilbao?") is None
    assert parse_math_request("¿Cuánto tiempo tarda el tren?") is None
    assert parse_math_request("¿Cuánto es 25 por 12 y apaga la luz?") is None


@pytest.mark.asyncio
async def test_math_tool_executes_through_the_common_engine(tmp_path):
    from heyraspi.core.engine import Engine
    from heyraspi.core.models import Identity, Proposal
    from heyraspi.gateway.simulated import SimulatedGateway
    from heyraspi.memory.store import Store

    store = Store(tmp_path / "math.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        result = await engine.execute(
            Identity("alice", "member", "web"),
            Proposal("math.calculate", {"expression": "25 * 12"}),
        )
        assert result["state"] == "APPLIED"
        assert result["value"] == "300"
        assert result["text"] == "El resultado es 300."
        assert store.verify_audit()
    finally:
        store.close()


def test_calculator_is_available_from_the_progressive_tool_catalog(tmp_path):
    from heyraspi.core.catalog import catalog, discovery
    from heyraspi.core.engine import Engine
    from heyraspi.core.models import Identity
    from heyraspi.gateway.simulated import SimulatedGateway
    from heyraspi.memory.store import Store

    store = Store(tmp_path / "catalog.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        full, names = catalog(engine, Identity("alice", "member", "web"))
        tools, active_names, available, _ = discovery(full, names, {"math.calculate"})
        assert "math.calculate" in available
        assert "math__calculate" in active_names
        assert any(item["function"]["name"] == "math__calculate" for item in tools)
    finally:
        store.close()


@pytest.mark.parametrize(
    ("question", "expected_state", "expected_text"),
    [
        ("¿Cuánto es 25 por 12?", "APPLIED", "300"),
        ("Calcula veinticinco por doce", "APPLIED", "300"),
        ("¿Cuánto es 1 entre 0?", "FAILED", "dividir entre cero"),
    ],
)
async def test_math_routes_without_laya_or_qwen(tmp_path, question, expected_state, expected_text):
    from heyraspi.core.engine import Engine
    from heyraspi.core.models import Identity
    from heyraspi.gateway.simulated import SimulatedGateway
    from heyraspi.memory.store import Store

    store = Store(tmp_path / "offline-math.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        result = await engine.handle(Identity("alice", "member", "web"), question)
        assert result["state"] == expected_state
        assert expected_text in result["out"]
        assert result["model_turns"] == 0
        assert [receipt["name"] for receipt in result["results"]] == ["math.calculate"]
    finally:
        store.close()
