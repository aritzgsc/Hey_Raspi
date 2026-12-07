import json

import httpx
import pytest

from heyraspi.llm.backends import LlamaCppModel


async def test_local_model_uses_bounded_authenticated_schema_and_accepts_text():
    def response(request):
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer test-key"
        payload = json.loads(request.content)
        assert payload["max_tokens"] <= 64
        assert payload["response_format"]["schema"]["properties"]["tool"] == {"type": "null"}
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"tool":null,"arguments":{},"text":"Hola, bienvenido."}'
                        }
                    }
                ]
            },
        )

    backend = LlamaCppModel(
        "http://127.0.0.1:9999", "test-key", transport=httpx.MockTransport(response)
    )
    assert await backend.propose("Saluda", []) == "Hola, bienvenido."


async def test_model_cannot_return_a_tool_outside_this_turn():
    response = {
        "choices": [
            {
                "message": {
                    "content": '{"tool":"device.set_state","arguments":{"entity_id":"light.desk","action":"on"},"text":""}'
                }
            }
        ]
    }
    backend = LlamaCppModel(
        "http://127.0.0.1:9999",
        "test-key",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=response)),
    )
    with pytest.raises(ValueError, match="no autorizada"):
        await backend.propose("No cambies nada", ["sensor.read"])
    with pytest.raises(ValueError, match="local"):
        LlamaCppModel("https://example.invalid", "test-key")


async def test_light_classifier_only_returns_a_bounded_label():
    def response(request):
        payload = json.loads(request.content)
        properties = payload["response_format"]["schema"]["properties"]
        assert set(properties) == {"action"}
        assert properties["action"]["enum"] == ["on", "off", "none"]
        assert payload["max_tokens"] <= 24
        assert payload["messages"][1] == {"role": "user", "content": "Me gustaría más luz."}
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"action":"on"}'}}]},
        )

    backend = LlamaCppModel(
        "http://127.0.0.1:9999", "test-key", transport=httpx.MockTransport(response)
    )
    assert await backend.classify_light("Me gustaría más luz.") == "on"
