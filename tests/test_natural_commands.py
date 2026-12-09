import pytest

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity, PolicyError
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store
from heyraspi.voice.pipeline import VoicePipeline

VOICE = Identity("voice_local", "voice_local", "voice")


@pytest.fixture
def home(tmp_path):
    store = Store(tmp_path / "home.sqlite")
    gateway = SimulatedGateway()
    gateway.add_node("desk", "Escritorio", "Estudio")
    gateway.add_node("kitchen", "Cocina", "Cocina")
    try:
        yield Engine(store, gateway), gateway
    finally:
        store.close()


@pytest.mark.parametrize(
    "phrase,on",
    [
        ("¿Me podrías encender la lámpara del escritorio, por favor?", True),
        ("Ilumina el estudio.", True),
        ("Deja el despacho a oscuras.", False),
        ("En el estudio, apaga la lámpara.", False),
        ("Quiero que apagues la luz del despacho.", False),
    ],
)
async def test_natural_light_orders_use_the_existing_executor(home, phrase, on):
    engine, gateway = home
    result = await engine.handle(VOICE, phrase)
    assert result["state"] == "APPLIED"
    assert result["device_state"]["on"] is on
    assert gateway.entities["light.desk"]["state"]["on"] is on
    assert gateway.entities["light.kitchen"]["state"]["on"] is False
    assert gateway.applied_count == 1
    assert engine.store.verify_audit()


async def test_timer_and_sensor_accept_everyday_phrasing(home):
    engine, _ = home
    result = await engine.handle(VOICE, "Avísame dentro de diez minutos.")
    assert result["state"] == "APPLIED"
    command = engine.store.rows("SELECT payload FROM command WHERE action='timer.set'")[0]
    assert command["payload"] == '{"seconds":600}'
    temperature = await engine.handle(VOICE, "¿Cuántos grados hace en el despacho?")
    assert temperature["state"] == "APPLIED"
    assert temperature["device_state"]["temperature"] == 21.5


async def test_missing_light_target_is_clarified(home):
    engine, gateway = home
    for phrase in ("Apaga la luz.", "Deja el garaje a oscuras.", "En el garaje, enciende la luz."):
        result = await engine.handle(VOICE, phrase)
        assert result["state"] == "NEEDS_INPUT"
        assert "luz" in result["text"].lower()
    assert gateway.applied_count == 0


class Classifier:
    def __init__(self, action="on"):
        self.calls = []
        self.action = action

    async def classify_light(self, text):
        self.calls.append(text)
        return self.action

    async def propose(self, text, candidates):
        assert "device.set_state" not in candidates
        return "Entendido."


@pytest.mark.parametrize(
    "phrase",
    [
        "No dejes el despacho a oscuras.",
        "¿Cómo dejarías el despacho a oscuras?",
        "Imagina que la lámpara del estudio se apaga.",
        "Enciende la luz del escritorio si te lo pido luego.",
        "¿Podrías encender la luz de la cocina y avisarme dentro de una hora?",
    ],
)
async def test_negation_hypothesis_and_compound_never_send_orders(home, phrase):
    engine, gateway = home
    model = Classifier()
    engine.model = model
    await engine.handle(VOICE, phrase)
    assert model.calls == []
    assert gateway.applied_count == 0
    assert engine.store.rows("SELECT cmd_id FROM command") == []


async def test_inferred_light_action_waits_for_spoken_confirmation(home):
    engine, gateway = home
    engine.model = Classifier()
    spoken = []
    sentences = iter(("Me gustaría tener algo de luz en el estudio.", "Sí, adelante."))

    class Speech:
        def transcribe(self, audio):
            return next(sentences)

    class Voice:
        def speak(self, text):
            spoken.append(text)

    pipeline = VoicePipeline(engine, Speech(), Voice())
    pipeline.set_muted(False)
    pending = await pipeline.process(b"audio")
    assert pending["state"] == "AWAITING_CONFIRMATION"
    assert "encender" in spoken[0] and "escritorio" in spoken[0]
    assert gateway.applied_count == 0
    result = await pipeline.process(b"audio")
    assert result["state"] == "APPLIED"
    assert result["device_state"]["on"] is True


async def test_model_cannot_change_other_entities_or_bypass_risk(home):
    engine, gateway = home
    engine.model = Classifier("toggle")
    result = await engine.handle(VOICE, "Me gustaría tener algo de luz en el estudio.")
    assert result["state"] == "NEEDS_INPUT"
    engine.model = Classifier()
    gateway.entities["light.desk"]["risk"] = 3
    with pytest.raises(PolicyError):
        await engine.handle(VOICE, "Me gustaría tener algo de luz en el estudio.")
    assert gateway.applied_count == 0


async def test_follow_up_can_refer_to_the_previous_light(home):
    engine, gateway = home
    first = await engine.handle(VOICE, "Enciende la luz del escritorio.")
    assert first["state"] == "APPLIED"
    second = await engine.handle(VOICE, "Y ahora apágala.")
    assert second["state"] == "APPLIED"
    assert gateway.entities["light.desk"]["state"]["on"] is False
    third = await engine.handle(VOICE, "Ahora enciéndela.")
    assert third["state"] == "APPLIED"
    assert gateway.entities["light.desk"]["state"]["on"] is True


@pytest.mark.parametrize(
    "phrase",
    [
        "¿Podrías encender la luz de la cocina y apagar la lámpara del estudio?",
        "Enciende la de la cocina, apaga la del escritorio.",
        "Por favor enciende la de cocina y apaga la del despacho",
        "Raspi, prende la de la cocina y después apaga la del estudio",
    ],
)
async def test_mixed_actions_verify_each_room(home, phrase):
    engine, gateway = home
    gateway.entities["light.desk"]["state"]["on"] = True
    result = await engine.handle(VOICE, phrase)
    assert result["state"] == "APPLIED"
    assert gateway.entities["light.kitchen"]["state"]["on"] is True
    assert gateway.entities["light.desk"]["state"]["on"] is False
    assert gateway.applied_count == 2
    assert [step["name"] for step in result["results"]] == ["lights.set"]
    assert engine.store.verify_audit()


async def test_resolved_light_batch_survives_composite_routing_when_laya_abstains(home):
    engine, gateway = home

    class AbstainingLaya:
        installed = True

        def __init__(self):
            self.calls = 0

        async def choose(self, text, question, options):
            self.calls += 1
            return None

    laya = AbstainingLaya()
    engine.laya = laya

    result = await engine.handle(
        VOICE, "Enciende la de la cocina y apaga la del estudio"
    )

    assert result["state"] == "APPLIED"
    assert gateway.entities["light.kitchen"]["state"]["on"] is True
    assert gateway.entities["light.desk"]["state"]["on"] is False
    assert gateway.applied_count == 2
    assert laya.calls == 1
    assert engine.store.verify_audit()


async def test_mixed_batch_switches_directly_and_keeps_other_lights_untouched(home):
    engine, gateway = home
    gateway.add_node("bed", "Cabecero", "Dormitorio")
    gateway.entities["light.bed"]["risk"] = 2
    phrase = "Apaga la de la cocina y enciende la del cuarto"
    result = await engine.handle(VOICE, phrase)
    assert result["state"] == "APPLIED" and gateway.applied_count == 2
    assert gateway.entities["light.bed"]["state"]["on"]
    assert not gateway.entities["light.desk"]["state"]["on"]


@pytest.mark.parametrize(
    "phrase",
    [
        "Enciende la del patio y apaga la del estudio",
        "Enciende la de cocina y apaga la de cocina",
        "Enciende la de la cocina y apaga la del estudio si salgo",
    ],
)
async def test_unresolved_mixed_batch_sends_nothing(home, phrase):
    engine, gateway = home
    assert (await engine.handle(VOICE, phrase))["state"] == "NEEDS_INPUT"
    assert gateway.applied_count == 0
