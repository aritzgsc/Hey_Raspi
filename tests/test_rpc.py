import pytest

from heyraspi.core.engine import Engine
from heyraspi.core.rpc import CoreClient, CoreServer
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store


@pytest.mark.asyncio
async def test_rpc_requires_token_and_uses_server_role(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    store.execute(
        "INSERT INTO person VALUES(?,?,?,?,?,?)",
        ("alice", "Alice", "guest", None, None, "2026-11-07"),
    )
    gateway = SimulatedGateway()
    gateway.add_node("desk", "Escritorio", "Estudio")
    service = CoreServer(Engine(store, gateway), "secret")
    server = await service.listen_tcp(0)
    endpoint = "tcp:127.0.0.1:" + str(server.sockets[0].getsockname()[1])
    try:
        with pytest.raises(ValueError):
            await CoreClient(endpoint, "wrong").call(
                "handle",
                {"identity": {"person_id": "alice", "channel": "web"}, "text": "enciende la luz"},
            )
        result = await CoreClient(endpoint, "secret").call(
            "handle",
            {
                "identity": {"person_id": "alice", "channel": "web", "role": "admin"},
                "text": "enciende la luz",
            },
        )
        assert result["error"] == "DENIED"
        assert gateway.entities["light.desk"]["state"]["on"] is False
    finally:
        server.close()
        await server.wait_closed()
        store.close()


@pytest.mark.asyncio
async def test_rpc_rejects_non_object_requests(tmp_path):
    import asyncio
    import json

    store = Store(tmp_path / "s.sqlite")
    service = CoreServer(Engine(store, SimulatedGateway()), "secret")
    server = await service.listen_tcp(0)
    reader, writer = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
    try:
        writer.write(b"[]\n")
        await writer.drain()
        reply = json.loads(await asyncio.wait_for(reader.readline(), 1))
        assert reply["error"]["code"] == -32600
    finally:
        writer.close()
        await writer.wait_closed()
        server.close()
        await server.wait_closed()
        store.close()


@pytest.mark.asyncio
async def test_remote_progress_is_correlated_and_arrives_before_completion(tmp_path):
    import asyncio
    import json

    from heyraspi.core.models import Identity
    from heyraspi.core.rpc import RemoteEngine
    from heyraspi.core.tools import TOOLS, schema

    store = Store(tmp_path / "progress.sqlite")
    engine = Engine(store, SimulatedGateway())
    finished = False

    async def wait_tool(identity, args):
        nonlocal finished
        await asyncio.sleep(0.15)
        finished = True
        return {"text": "dato recibido"}

    TOOLS["test.wait"] = {
        "risk": 0,
        "description": "Lee un dato lento",
        "schema": schema({}, []),
        "handler": wait_tool,
    }

    class Model:
        count = 0

        async def turn(self, messages, tools):
            self.count += 1
            if self.count == 1:
                return {
                    "content": json.dumps({"out": "Voy a consultar el dato."}),
                    "tool_calls": [
                        {
                            "id": "wait1",
                            "type": "function",
                            "function": {"name": "test__wait", "arguments": "{}"},
                        }
                    ],
                }
            return {"content": json.dumps({"out": "Ya tengo el dato."})}

    engine.model = Model()
    service = CoreServer(engine, "local-test")
    server = await service.listen_tcp(0)
    remote = RemoteEngine(
        store, CoreClient("tcp:127.0.0.1:" + str(server.sockets[0].getsockname()[1]), "local-test")
    )
    seen = []

    async def progress(message):
        seen.append((message, finished))

    try:
        result = await remote.handle(
            Identity("voice_local", "voice_local", "voice"), "Consulta el dato", progress=progress
        )
        assert seen and seen[0][0]["out"] == "Voy a consultar el dato."
        assert seen[0][1] is False
        assert seen[0][0]["request_id"] == result["request_id"]
    finally:
        TOOLS.pop("test.wait")
        server.close()
        await server.wait_closed()
        store.close()
