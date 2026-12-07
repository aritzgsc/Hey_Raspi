import pytest

from heyraspi.llm.backends import parse_reply, read_extraction


def test_llm_only_accepts_registered_candidate_tools():
    with pytest.raises(ValueError):
        parse_reply(
            '{"tool":"shell.exec","arguments":{"command":"calc"},"text":""}', ["sensor.read"]
        )
    with pytest.raises(ValueError):
        parse_reply('{"tool":"device.set_state","arguments":{},"text":""}', ["sensor.read"])
    assert parse_reply('{"tool":null,"arguments":{},"text":"Hola"}', ["sensor.read"]) == "Hola"


def test_read_fallback_can_identify_non_read_intents_without_forcing_a_tool():
    prompt, schema = read_extraction(None)
    choices = schema["properties"]["kind"]["enum"]
    assert {"weather.current", "calendar.agenda", "news.headlines", "memory.list"}.issubset(choices)
    assert {"calculation", "knowledge", "conversation", "home_action", "composite"}.issubset(choices)
    assert "no fuerces esas peticiones a una lectura" in prompt


def test_explicit_read_hint_keeps_the_fallback_narrow():
    _, schema = read_extraction("weather.current")
    assert schema["properties"]["kind"]["enum"] == ["weather.current", "other"]
