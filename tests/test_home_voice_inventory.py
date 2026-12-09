"""La voz resuelve nombres y estancias del plano completo antes de generar texto."""

import json

import pytest

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.gateway.plan_simulation import change_many, states
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store
from heyraspi.preferences import load_plan
from heyraspi.voice.pipeline import VoicePipeline


class VoiceInput:
    def transcribe(self, audio):
        return audio.decode()


class VoiceOutput:
    def speak(self, text):
        assert text.strip()


class NoGeneration:
    async def turn(self, *args):
        pytest.fail("Una orden local delimitada no debe llamar al generador")


@pytest.fixture
def apartment(tmp_path):
    store = Store(tmp_path / "inventory.sqlite")
    gateway = SimulatedGateway()
    gateway.add_node("bed", "Módulo 7", "Dormitorio")
    engine = Engine(store, gateway)
    engine.model = NoGeneration()
    plan = {"rooms": [], "fixtures": [], "placements": []}

    def fixture(room, key, name, kind, **kw):
        plan["fixtures"].append(
            {"entity_id": "fixture." + key, "name": name, "kind": kind, "simulate": True, **kw}
        )
        plan["placements"].append(
            {"entity_id": "fixture." + key, "room_id": room, "x": 20, "y": 20}
        )

    for i in range(12):
        rid = f"r{i}"
        area = ["Habitación de Papá y Mamá", "Salón", "Cocina"][i] if i < 3 else f"Sala {i}"
        plan["rooms"].append({"id": rid, "name": area, "x": 5, "y": 5})
        for base in ["Techo", "Mesa", "Pared"]:
            fixture(rid, f"{rid}_{base.lower()}", "Luz " + base + " " + area, "light")
    fixture("r0", "cama", "Luz cama padres", "light", linked_id="light.bed", simulate=False)
    fixture("r1", "tele", "Televisor salón", "tv")
    fixture("r1", "persiana", "Persiana salón", "cover")
    fixture("r1", "audio", "Altavoz salón", "speaker")
    fixture("r1", "sonda", "Temperatura salón", "sensor")
    fixture("r2", "pw", "Persiana cocina", "cover", simulate=False)
    store.execute("INSERT INTO setting VALUES('home.plan', ?)", (json.dumps(plan),))
    voice = VoicePipeline(engine, VoiceInput(), VoiceOutput())
    voice.set_muted(False)
    try:
        yield engine, voice
    finally:
        store.close()


async def test_voice_persists_precise_room_and_mixed_changes(apartment):
    engine, voice = apartment

    async def say(text):
        result = await voice.process(text.encode())
        assert result["state"] == "APPLIED" and result["model_turns"] == 0
        return result["results"][0]

    def lit():
        return {
            key
            for key, obj in engine.gateway.entities.items()
            if obj["class_"] == "light" and obj["state"]["on"]
        }

    result = await say("Oye Raspi, enciende las luces de la habitación de Papá y Mamá.")
    expected = {"light.plan_r0_" + key for key in ("techo", "mesa", "pared")} | {"light.bed"}
    assert set(result["changed_ids"]) == lit() == expected
    await say("Apaga la luz de la cama de mis padres y enciende la de la mesa de la cocina")
    assert lit() == expected - {"light.bed"} | {"light.plan_r2_mesa"}
    await say("Pon la luz de la mesa de la sala 11 al treinta por ciento")
    assert states(engine.store, load_plan(engine.store))["fixture.r11_mesa"]["brightness"] == 30
    await say("Ahora apágala")
    assert "light.plan_r11_mesa" not in lit()
    before = lit()
    for text in (
        "Enciende la luz de la mesa",
        "Apaga las luces de la cocina y enciende la del garaje",
    ):
        assert (await voice.process(text.encode()))["state"] == "NEEDS_INPUT"
        assert lit() == before
    await say("Enciende todas las luces")
    assert len(lit()) == 37
    await say("Ahora apágalas")
    assert not lit()
    await say("Enciende todas las luces")
    result = await say("Apaga todas las luces salvo las de la sala 11")
    assert lit() == {"light.plan_r11_" + key for key in ("techo", "mesa", "pared")}
    assert result["applied"] == 34 and len(result["text"]) < 220
    assert engine.store.verify_audit()


async def test_other_simulators_share_the_persisted_plan_state(apartment):
    engine, voice = apartment
    for phrase, key, field, want in [
        ("Baja la persiana del salón al 35 por ciento", "persiana", "position", 35),
        ("Enciende la televisión del salón", "tele", "on", True),
        ("Reproduce el altavoz del salón", "audio", "playing", True),
        ("Pon el altavoz del salón al veinte por ciento", "audio", "volume", 20),
    ]:
        result = await voice.process(phrase.encode())
        assert result["state"] == "APPLIED" and result["results"][0]["simulated"]
        assert states(engine.store, load_plan(engine.store))["fixture." + key][field] == want
    assert (await voice.process(b"Cierra todas las persianas"))["state"] == "NEEDS_INPUT"
    with pytest.raises(ValueError):
        change_many(
            engine.store, ["fixture.persiana", "fixture.pw"], "position", 0, expected_kind="cover"
        )
    guest = Identity("visita", "guest", "web")
    assert (await engine.handle(guest, "Cierra la persiana del salón"))["state"] == "DENIED"
    assert states(engine.store, load_plan(engine.store))["fixture.persiana"]["position"] == 35


async def test_incomplete_transcript_requests_action_without_dispatch(apartment):
    engine, voice = apartment
    for heard in (
        "A la persiana del salón",
        "Con la luz de la mesa de la cocina al treinta por ciento",
    ):
        result = await voice.process(heard.encode())
        assert result["state"] == "NEEDS_INPUT" and result["model_turns"] == 0
        assert not engine.store.rows("SELECT cmd_id FROM command")
    applied = await voice.process(b"Pon")
    assert applied["state"] == "APPLIED"
    assert states(engine.store, load_plan(engine.store))["fixture.r2_mesa"]["brightness"] == 30


def test_acoustic_retry_keeps_the_target_and_requires_a_recognized_action():
    from unittest.mock import Mock

    from heyraspi.voice.backends import CanarySTT

    recognizer = CanarySTT.__new__(CanarySTT)
    recognizer.language = "es"
    for retry, want in [
        ("Baja la persiana del salón.", "Baja la persiana del salón."),
        ("Baja la persiana de la cocina.", "A la persiana del salón."),
        ("A la persiana del salón.", "A la persiana del salón."),
    ]:
        recognizer._decode = Mock(side_effect=["A la persiana del salón.", retry])
        assert recognizer.transcribe(bytes(3200)) == want
    recognizer._decode = Mock(return_value="No bajes la persiana del salón.")
    assert recognizer.transcribe(bytes(3200)) == "No bajes la persiana del salón."
    recognizer._decode.assert_called_once()


async def test_similar_spoken_name_requires_confirmation(apartment):
    engine, voice = apartment
    cmd = "Por favor, enciende la luz de la mesa de la cocima"
    pending = await voice.process(cmd.encode())
    assert pending["state"] == "AWAITING_CONFIRMATION" and "Cocina" in pending["text"]
    assert not states(engine.store, load_plan(engine.store))["fixture.r2_mesa"]["on"]
    assert (await voice.process(b"No"))["state"] == "CANCELLED"
    assert not states(engine.store, load_plan(engine.store))["fixture.r2_mesa"]["on"]
    await voice.process(cmd.encode())
    result = await voice.process("Sí, adelante".encode())
    assert result["state"] == "APPLIED" and result["results"][0]["changed_ids"] == [
        "light.plan_r2_mesa"
    ]
