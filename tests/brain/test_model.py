import json

import httpx

from heyraspi.brain.conversation import PROMPT
from heyraspi.llm.backends import LlamaCppModel


async def test_chat_transport_is_scoped():
    def respond(request):
        data = json.loads(request.content)
        assert not data.get("tools") and data["max_tokens"] <= 140
        assert data["response_format"]["schema"]["required"] == ["out"]
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"out":"Bien."}'}, "finish_reason": "stop"}]
            },
        )

    model = LlamaCppModel("http://127.0.0.1:8010", "test", transport=httpx.MockTransport(respond))
    assert (
        await model.chat(
            [{"role": "system", "content": PROMPT}, {"role": "user", "content": "Hola"}]
        )
    )["content"]


async def test_selector_bounds_generation_and_caches_the_instructions():
    def respond(request):
        data = json.loads(request.content)
        assert data["max_tokens"] <= 16
        assert data["response_format"]["schema"] == {"type": "string", "enum": ["A"]}
        assert data["cache_prompt"]
        assert "Buscar un dato" in data["messages"][1]["content"]
        assert "¿Dónde desemboca el Miño?" in data["messages"][1]["content"]
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '"A"'}, "finish_reason": "stop"}]},
        )

    model = LlamaCppModel("http://127.0.0.1:8010", "test", transport=httpx.MockTransport(respond))
    route = await model.select_meaning(
        "Clasifica.", "¿Dónde desemboca el Miño?", {"web": "Buscar un dato"}
    )
    assert route == "web"


async def test_production_runtime_exposes_bounded_selection(tmp_path, monkeypatch):
    from heyraspi.llm.runtime import LlamaRuntime

    class Model:
        async def select_meaning(self, question, text, choices):
            assert text == "Consulta dos lecturas independientes"
            assert set(choices) == {"plan", "abstain"}
            return "plan"

    runtime = LlamaRuntime(tmp_path, tmp_path, tmp_path)

    async def start():
        return Model()

    monkeypatch.setattr(runtime, "start", start)
    assert (
        await runtime.select_meaning(
            "Selecciona un plan",
            "Consulta dos lecturas independientes",
            {"plan": "dos lecturas", "abstain": "abstención"},
        )
        == "plan"
    )
