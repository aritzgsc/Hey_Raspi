import pytest

from heyraspi.llm.protocol import parse_decision


@pytest.mark.parametrize(
    "raw",
    [
        'raspi__respond{out:<|"|>Entendido. La luz sigue encendida.<|"|>}',
        'raspi__respond{"out":"Entendido. La luz sigue encendida."}',
        'raspi__respond{out: "Entendido. La luz sigue encendida."}',
    ],
)
def test_gemma_final_response_is_decoded_without_exposing_template(raw):
    message = {"content": raw}
    out, calls = parse_decision(message, {"raspi__respond": "agent.respond"})
    assert out == "Entendido. La luz sigue encendida."
    assert calls == []


@pytest.mark.parametrize(
    "raw",
    [
        'lights__set{action:<|"|>off<|"|>}',
        'raspi__respond{out:<|"|>texto<|"|>}',
        "respuesta <|tool_call> con protocolo incompleto",
    ],
)
def test_raw_tool_syntax_never_becomes_a_physical_call_or_visible_answer(raw):
    with pytest.raises(ValueError):
        parse_decision({"content": raw}, {"lights__set": "lights.set"})
