import json

import httpx
import pytest

from heyraspi.llm.backends import LlamaCppModel
from heyraspi.llm.protocol import parse_decision


async def test_native_transport_preserves_correlated_messages_and_schemas():
    observed = []

    def respond(request):
        payload = json.loads(request.content)
        observed.append(payload)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "x1",
                                    "type": "function",
                                    "function": {
                                        "name": "sensor__read",
                                        "arguments": '{"entity_id":"sensor.desk"}',
                                    },
                                }
                            ],
                        },
                    }
                ]
            },
        )

    client = LlamaCppModel(
        "http://127.0.0.1:1234", "local-test", transport=httpx.MockTransport(respond)
    )
    messages = [
        {"role": "system", "content": "Contexto dinámico"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "old",
                    "type": "function",
                    "function": {"name": "web__search", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "old", "content": '{"state":"APPLIED"}'},
    ]
    tools = [
        {
            "type": "function",
            "function": {
                "name": "sensor__read",
                "description": "Lee sensor",
                "parameters": {"type": "object"},
            },
        }
    ]
    result = await client.turn(messages, tools)
    assert result["tool_calls"][0]["id"] == "x1"
    assert observed[0]["messages"] == messages and observed[0]["tools"] == tools
    assert observed[0]["tool_choice"] == "auto"
    assert observed[0]["chat_template_kwargs"]["enable_thinking"] is False
    assert "response_format" not in observed[0]


async def test_truncated_native_call_is_not_executed():
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"role": "assistant", "content": "", "tool_calls": []},
                    }
                ],
            },
        )
    )
    client = LlamaCppModel("http://127.0.0.1:1234", "local-test", transport=transport)
    with pytest.raises(ValueError):
        await client.turn([{"role": "user", "content": "hola"}], [])


def test_parser_rejects_duplicate_ids_and_unknown_tools():
    call = {"id": "x", "type": "function", "function": {"name": "light", "arguments": "{}"}}
    with pytest.raises(ValueError):
        parse_decision({"content": "", "tool_calls": [call, call]}, {"light": "lights.set"})
    with pytest.raises(ValueError):
        parse_decision({"content": "", "tool_calls": [call]}, {})


def test_final_response_is_a_native_structured_call():
    message = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": "reply1",
                "type": "function",
                "function": {
                    "name": "raspi__respond",
                    "arguments": '{"out":"Respuesta sintetizada con los resultados."}',
                },
            }
        ],
    }
    out, calls = parse_decision(message, {"raspi__respond": "agent.respond"})
    assert out == "Respuesta sintetizada con los resultados." and calls == []


def test_final_response_cannot_share_a_block_with_unexecuted_actions():
    message = {
        "content": "",
        "tool_calls": [
            {
                "id": "reply",
                "type": "function",
                "function": {"name": "raspi__respond", "arguments": '{"out":"Hecho"}'},
            },
            {
                "id": "action",
                "type": "function",
                "function": {"name": "lights__set", "arguments": "{}"},
            },
        ],
    }
    with pytest.raises(ValueError):
        parse_decision(message, {"raspi__respond": "agent.respond", "lights__set": "lights.set"})


async def test_ollama_native_adapter_correlates_results(monkeypatch):
    from heyraspi.llm.backends import OllamaModel

    observed = []

    def respond(request):
        observed.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "sensor__read",
                                "arguments": {"entity_id": "sensor.desk"},
                            }
                        }
                    ],
                }
            },
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original(**kwargs, transport=httpx.MockTransport(respond)),
    )
    model = OllamaModel("local-test")
    result = await model.turn(
        [
            {
                "role": "tool",
                "tool_call_id": "old",
                "name": "sensor__read",
                "content": '{"state":"APPLIED"}',
            }
        ],
        [{"type": "function", "function": {"name": "sensor__read"}}],
    )
    assert result["tool_calls"][0]["id"]
    assert observed[0]["messages"][0]["tool_name"] == "sensor__read"


async def test_process_adapter_uses_same_native_contract():
    import sys

    from heyraspi.llm.backends import JsonProcessModel

    worker = "import json,sys; x=json.loads(sys.stdin.readline()); assert x['protocol']=='raspi.agent.v1'; print(json.dumps({'role':'assistant','tool_calls':[{'id':'done','type':'function','function':{'name':'raspi__respond','arguments':{'out':'Hola desde el worker'}}}]}))"
    result = await JsonProcessModel([sys.executable, "-c", worker]).turn(
        [{"role": "user", "content": "Hola"}], []
    )
    assert result["tool_calls"][0]["function"]["arguments"]["out"] == "Hola desde el worker"


def test_final_response_preserves_complementary_message_content():
    message = {
        "content": "He apagado el escritorio y conservado el salón. Según la fuente de prueba, se llama Paquito Paco.",
        "tool_calls": [
            {
                "id": "reply",
                "type": "function",
                "function": {
                    "name": "raspi__respond",
                    "arguments": {"out": "He apagado el escritorio y conservado el salón."},
                },
            }
        ],
    }
    out, calls = parse_decision(message, {"raspi__respond": "agent.respond"})
    assert "Paquito Paco" in out and calls == []
    assert out.count("He apagado el escritorio") == 1
