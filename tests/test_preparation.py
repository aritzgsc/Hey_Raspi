from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store


async def test_preparation_primes_real_context_without_executing_or_contacting_tools(tmp_path):
    from heyraspi.core.preparation import AssistantPreparation

    class Model:
        progressive_tools = True
        calls = []

        async def prime(self, messages, tools):
            self.calls.append((messages, tools))
            return {"tool_calls": [{"function": {"name": "lights__set", "arguments": "{}"}}]}

    store = Store(tmp_path / "prepare.sqlite")
    gateway = SimulatedGateway()
    gateway.add_node("desk", "Escritorio", "Estudio")
    engine = Engine(store, gateway)
    engine.model = Model()
    prep = AssistantPreparation(engine)
    try:
        await prep.prepare([Identity("voice_local", "voice_local", "voice")])
        assert prep.status()["state"] == "ready"
        assert gateway.applied_count == 0
        assert not store.rows("SELECT cmd_id FROM command")
        assert len(engine.model.calls) == 1
        assert "light.desk" in str(engine.model.calls[0][0])
        assert engine.agent.history == {}
        await prep.prepare([Identity("voice_local", "voice_local", "voice")])
        assert len(engine.model.calls) == 1
    finally:
        store.close()


async def test_preparation_error_is_visible_and_does_not_stop_the_core(tmp_path):
    from heyraspi.core.preparation import AssistantPreparation

    class Model:
        progressive_tools = True

        async def prime(self, messages, tools):
            raise ValueError("failed model")

    store = Store(tmp_path / "failed.sqlite")
    engine = Engine(store, SimulatedGateway())
    engine.model = Model()
    prep = AssistantPreparation(engine)
    try:
        await prep.prepare([Identity("voice_local", "voice_local", "voice")])
        assert prep.status()["state"] == "error"
        assert engine.busy == 0
        assert store.verify_audit()
    finally:
        store.close()


async def test_prime_accepts_a_truncated_completion_without_emitting_an_action():
    import httpx

    from heyraspi.llm.backends import LlamaCppModel

    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "length", "message": {"content": "<tool>"}}],
                "usage": {"prompt_tokens": 50},
            },
        )
    )
    model = LlamaCppModel("http://127.0.0.1:12345", "local-test", transport=transport)
    result = await model.prime([{"role": "user", "content": "Preparación"}], [])
    assert result["usage"]["prompt_tokens"] == 50
    assert "content" not in result and "tool_calls" not in result


def test_common_tool_prefix_stays_stable_between_chat_and_home_requests(tmp_path):
    store = Store(tmp_path / "prefix.sqlite")
    g = SimulatedGateway()
    g.add_node("desk", "Escritorio", "Estudio")
    e = Engine(store, g)

    class Model:
        progressive_tools = True

    e.model = Model()
    identity = Identity("voice_local", "voice_local", "voice")
    try:
        first = e.agent.new_session(identity, "", "preparation", with_history=False)
        second = e.agent.new_session(
            identity, "Enciende la luz del escritorio.", "next_turn", with_history=False
        )
        assert first.tools == second.tools
        assert "lights__set" in [t["function"]["name"] for t in first.tools]
        assert "weather__current" in first.names
        assert "web.search" in first.available and "web__search" not in first.names
    finally:
        store.close()
