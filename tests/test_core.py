import pytest

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity, PolicyError, Proposal
from heyraspi.core.policy import authorize
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store


@pytest.mark.parametrize(
    "role,channel,risk,expected",
    [
        ("member", "web", 1, "allow"),
        ("guest", "web", 1, "deny"),
        ("voice_local", "voice", 2, "confirm"),
        ("voice_local", "voice", 3, "deny"),
        ("admin", "web", 4, "deny"),
        ("member", "telegram_group", 2, "deny"),
        ("admin", "telegram_direct", 3, "reinforced"),
    ],
)
def test_risk_cannot_bypass_channel(role, channel, risk, expected):
    assert authorize(Identity("alice", role, channel), risk) == expected


def test_audit_detects_tampering_and_memory_is_private(tmp_path):
    s = Store(tmp_path / "state.sqlite")
    s.audit("alice", "web", "test", {"safe": True})
    assert s.verify_audit()
    s.execute(
        "INSERT INTO person VALUES(?,?,?,?,?,?)",
        ("alice", "Alice", "member", None, None, "2026-11-07"),
    )
    s.add_memory("alice", "Luz cálida")
    assert s.memories("bob") == []
    assert s.memories("alice")[0]["text"] == "Luz cálida"
    s.db.execute("UPDATE audit SET actor='mallory'")
    s.db.commit()
    assert not s.verify_audit()


@pytest.mark.asyncio
async def test_light_requires_fresh_state_not_just_ack(tmp_path):
    s = Store(tmp_path / "state.sqlite")
    g = SimulatedGateway()
    g.add_node("desk", "Escritorio", "Estudio")
    e = Engine(s, g)
    result = await e.handle(Identity("alice", "member", "web"), "enciende la luz del escritorio")
    assert result["state"] == "APPLIED"
    assert g.entities["light.desk"]["state"]["on"] is True
    assert s.verify_audit()


@pytest.mark.asyncio
async def test_timeout_never_reports_applied(tmp_path):
    s = Store(tmp_path / "state.sqlite")
    g = SimulatedGateway()
    g.add_node("desk", "Escritorio", "Estudio")
    g.fault = "timeout"
    e = Engine(s, g, timeout=0.01)
    r = await e.handle(Identity("alice", "member", "web"), "enciende la luz del escritorio")
    assert r["state"] == "UNKNOWN"
    assert r["error"] == "TIMEOUT"
    assert "encendida" not in r["text"].lower()


@pytest.mark.asyncio
async def test_confirmation_is_bound_to_person_and_single_use(tmp_path):
    s = Store(tmp_path / "state.sqlite")
    g = SimulatedGateway()
    g.add_node("desk", "Escritorio", "Estudio")
    e = Engine(s, g)
    alice = Identity("alice", "member", "web")
    pending = await e.execute(
        alice, Proposal("device.set_state", {"entity_id": "light.desk", "action": "on"}), risk=2
    )
    assert pending["state"] == "AWAITING_CONFIRMATION"
    with pytest.raises(PolicyError):
        await e.confirm(Identity("bob", "member", "web"), pending["cmd_id"])
    done = await e.confirm(alice, pending["cmd_id"])
    assert done["state"] == "APPLIED"
    with pytest.raises(PolicyError):
        await e.confirm(alice, pending["cmd_id"])


@pytest.mark.asyncio
async def test_malformed_llm_action_cannot_reach_device(tmp_path):
    s = Store(tmp_path / "state.sqlite")
    g = SimulatedGateway()
    g.add_node("desk", "Escritorio", "Estudio")
    e = Engine(s, g)
    with pytest.raises((PolicyError, ValueError)):
        await e.execute(
            Identity("alice", "admin", "web"),
            Proposal(
                "device.set_state", {"entity_id": "light.desk", "action": "toggle", "shell": "calc"}
            ),
        )
    assert g.entities["light.desk"]["state"]["on"] is False


@pytest.mark.asyncio
async def test_duplicate_command_does_not_toggle_state():
    g = SimulatedGateway()
    g.add_node("desk", "Escritorio", "Estudio")
    await g.command("light.desk", "on", None, "same")
    await g.command("light.desk", "on", None, "same")
    assert g.entities["light.desk"]["state"]["on"] is True
    assert g.applied_count == 1


@pytest.mark.asyncio
async def test_forgotten_preference_is_not_retained_in_command_payload(tmp_path):
    import json

    store = Store(tmp_path / "memory.sqlite")
    store.execute(
        "INSERT INTO person VALUES(?,?,?,?,?,?)",
        ("alice", "Alice", "member", None, None, "2026-11-07"),
    )
    engine = Engine(store, SimulatedGateway())
    person = Identity("alice", "member", "web")
    await engine.execute(
        person, Proposal("memory.remember", {"text": "Preferencia privada de prueba"})
    )
    memory = store.memories("alice")[0]
    await engine.execute(person, Proposal("memory.forget", {"id": memory["id"]}))
    assert store.memories("alice") == []
    for row in store.rows("SELECT payload FROM command"):
        assert "Preferencia privada de prueba" not in json.dumps(json.loads(row["payload"]))
    store.close()


@pytest.mark.parametrize(
    "text",
    [
        "No enciendas la luz del escritorio",
        "Enciende la luz de la cocina",
        "Explícame cómo encender la luz del escritorio",
        "¿Qué es un temporizador de 10 minutos?",
    ],
)
async def test_questions_and_negation_do_not_mutate_devices_or_timers(tmp_path, text):
    with_store = Store(tmp_path / "safe.sqlite")
    gateway = SimulatedGateway()
    gateway.add_node("desk", "Escritorio", "Estudio")
    engine = Engine(with_store, gateway)
    try:
        await engine.handle(Identity("alice", "member", "web"), text)
        assert gateway.applied_count == 0
        assert with_store.rows("SELECT id FROM scheduled") == []
    finally:
        with_store.close()


@pytest.mark.parametrize("decision_routing", [True, False])
async def test_model_cannot_add_its_own_tool_to_an_explanatory_turn(tmp_path, decision_routing):
    store = Store(tmp_path / "safe.sqlite")
    gateway = SimulatedGateway()
    gateway.add_node("desk", "Escritorio", "Estudio")
    engine = Engine(store, gateway, decision_routing=decision_routing)

    class Untrusted:
        def __init__(self):
            self.calls = 0

        async def propose(self, text, candidates):
            self.calls += 1
            assert "device.set_state" not in candidates
            return Proposal("device.set_state", {"entity_id": "light.desk", "action": "on"})

    model = Untrusted()
    engine.model = model
    try:
        if decision_routing:
            # El router actual resuelve la explicación sin invocar el antiguo proponente.
            await engine.handle(
                Identity("alice", "member", "web"), "Explícame cómo encender la luz"
            )
            assert model.calls == 0
        else:
            # El camino de compatibilidad debe rechazar una herramienta no autorizada.
            with pytest.raises(PolicyError):
                await engine.handle(
                    Identity("alice", "member", "web"), "Explícame cómo encender la luz"
                )
            assert model.calls == 1
        assert gateway.applied_count == 0
    finally:
        store.close()


@pytest.mark.parametrize("lost_acks,expected", [(1, "APPLIED"), (2, "UNKNOWN")])
async def test_idempotent_retry_and_fresh_read_after_lost_ack(tmp_path, lost_acks, expected):
    class Lossy(SimulatedGateway):
        def __init__(self):
            super().__init__()
            self.calls = []

        async def command(self, entity_id, action, value, cmd_id):
            self.calls.append((action, cmd_id))
            result = await super().command(entity_id, action, value, cmd_id)
            if action != "get" and len(self.calls) <= lost_acks:
                raise TimeoutError
            return result

    store = Store(tmp_path / "retry.sqlite")
    gateway = Lossy()
    gateway.add_node("desk", "Escritorio", "Estudio")
    try:
        result = await Engine(store, gateway).handle(
            Identity("alice", "member", "web"), "enciende la luz del escritorio"
        )
        assert result["state"] == expected
        assert gateway.calls[:2] == [("on", result["cmd_id"])] * 2
        assert gateway.applied_count == 1
        if expected == "UNKNOWN":
            assert gateway.calls[2][0] == "get"
            assert gateway.calls[2][1] != result["cmd_id"]
            assert result["observed_state"]["on"] is True
    finally:
        store.close()
