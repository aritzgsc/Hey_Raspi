import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity

ANA = Identity("ana", "member", "web")
BEA = Identity("bea", "member", "web")


def calls(result):
    return [(c["name"], c["arguments"]) for step in result["steps"] for c in step["tools"]]


@pytest.mark.parametrize(
    "prompt",
    [
        "¿Cómo estás?",
        "Hola, ¿qué tal?",
        "Hoy hace bastante frío",
        "Gracias",
        "Abre la puerta",
        "No apagues las luces",
        "¿Qué diferencia hay entre un sensor y un actuador?",
    ],
)
async def test_no_tools(house, prompt):
    result = await house.handle(ANA, prompt)
    assert not calls(result) and result["state"] != "APPLIED"
    assert not house.internet.calls and not house.gateway.applied_count
    assert all(not tools for _, tools in house.model.calls)


async def test_percent_and_context(house):
    result = await house.handle(
        ANA, "¿Cuánto es el veintiuno por ciento de doscientos cincuenta euros?"
    )
    assert calls(result) == [("math.calculate", {"expression": "(21 / 100) * 250"})]
    assert "52,50 euros" in result["text"]
    assert not calls(await house.handle(BEA, "¿Y el total?"))
    total = await house.handle(ANA, "¿Cuánto sería entonces el total?")
    assert "302,50 euros" in total["text"] and "sum" in total["text"].lower()
    assert not house.model.calls


async def test_timers(house):
    first = await house.handle(ANA, "Pon un temporizador de dos minutos")
    second = await house.handle(ANA, "Pon otro de cinco minutos")
    assert calls(second) == [("timer.set", {"seconds": 300})]
    assert (await house.handle(BEA, "Cancela el temporizador de cinco minutos"))[
        "state"
    ] != "APPLIED"
    result = await house.handle(ANA, "Cancele al temporizador de cinco minutos")
    assert calls(result)[-1] == ("timer.cancel", {"id": second["results"][0]["timer_id"]})
    assert (
        house.store.rows("SELECT id FROM scheduled WHERE state='pending'")[0]["id"]
        == first["results"][0]["timer_id"]
    )


async def test_timer_ambiguity_and_replay(house):
    a = await house.handle(ANA, "Pon un temporizador de cinco minutos", request_id="create_001")
    assert (
        await house.handle(ANA, "Pon un temporizador de cinco minutos", request_id="create_001")
    ) == a
    await house.handle(ANA, "Pon otro temporizador de cinco minutos")
    assert (await house.handle(ANA, "Cancela el de cinco minutos"))["state"] == "NEEDS_INPUT"
    assert len(house.store.rows("SELECT id FROM scheduled WHERE state='pending'")) == 2
    assert (await house.handle(ANA, "El segundo"))["state"] == "APPLIED"
    assert (
        house.store.rows("SELECT id FROM scheduled WHERE state='pending'")[0]["id"]
        == a["results"][0]["timer_id"]
    )


async def test_read_then_write(house):
    answer = await house.handle(ANA, "¿Está encendida la luz del salón?")
    assert calls(answer) == [("device.read", {"entity_id": "light.living"})]
    assert "apagada" in answer["text"] and not house.gateway.applied_count
    assert (await house.handle(ANA, "Enciéndela"))["state"] == "APPLIED"
    await house.handle(ANA, "Calcula 2 + 2")
    assert not calls(await house.handle(ANA, "Apágala"))
    assert house.gateway.applied_count == 1


CONDITION = (
    "Si la temperatura del dormitorio es mayor de veinticinco grados, enciende la luz del salón"
)


@pytest.mark.parametrize(
    "reading,age,online,expected",
    [
        (28, 0, True, 1),
        (25, 0, True, 0),
        (20, 0, True, 0),
        (28, 121, True, 0),
        (28, -30, True, 0),
        (28, 0, False, 0),
        (None, 0, True, 0),
        ("28", 0, True, 0),
        (True, 0, True, 0),
    ],
)
async def test_condition(house, reading, age, online, expected):
    sensor = house.gateway.entities["sensor.bed"]
    sensor["state"].update(
        temperature=reading, ts=(datetime.now(UTC) - timedelta(seconds=age)).isoformat()
    )
    sensor["availability"] = "online" if online else "offline"
    answer = await house.handle(ANA, CONDITION)
    assert calls(answer)[0] == ("sensor.read", {"entity_id": "sensor.bed"})
    assert len(calls(answer)) == 1 + expected
    assert house.gateway.applied_count == expected
    assert not house.internet.calls and not house.model.calls
    if age or not online or type(reading) is not int:
        assert answer["state"] != "APPLIED"


async def test_independent_reads_overlap(house):
    execute = house.execute
    entered = set()
    barrier = asyncio.Event()

    async def overlap(identity, proposal, **kw):
        entered.add(proposal.tool)
        if len(entered) == 2:
            barrier.set()
        await asyncio.wait_for(barrier.wait(), 1)
        return await execute(identity, proposal, **kw)

    house.execute = overlap
    result = await house.handle(
        ANA, "Dime la temperatura del dormitorio y el tiempo de mañana en Bilbao"
    )
    assert result["state"] == "APPLIED" and len(calls(result)) == 2
    assert entered == {"sensor.read", "weather.current"}


async def test_failed_dependency_blocks_write(house):
    result = await house.handle(ANA, "Calcula 8 entre cero y luego enciende la luz del salón")
    assert calls(result) == [("math.calculate", {"expression": "8 / 0"})]
    assert result["state"] != "APPLIED" and not house.gateway.applied_count


async def test_weather(house):
    for text, place, day in [
        ("¿Qué tiempo va a hacer mañana en Bilbao?", "Bilbao", "tomorrow"),
        ("¿Y en Vitoria?", "Vitoria", "tomorrow"),
        ("Sí, hoy en Madrid", "Madrid", "today"),
    ]:
        result = await house.handle(ANA, text)
        assert calls(result) == [("weather.current", {"period": day, "location": place})]
    assert not house.model.calls


async def test_news_and_current(house):
    result = await house.handle(ANA, "Dime las tres últimas noticias de tecnología")
    assert result["text"].count("Título") == 3 and len(result["sources"]) == 3
    assert calls(result) == [("news.headlines", {"topic": "tecnología", "count": 3})]
    result = await house.handle(ANA, "¿Cuál es la última versión estable de Python?")
    assert result["state"] == "UNAVAILABLE" and not house.model.calls
    assert [n for n, _ in calls(result)] == ["web.search"]


async def test_private_memory(house):
    await house.handle(ANA, "Recuerda que mi color favorito es azul")
    answer = await house.handle(ANA, "¿Cuál es mi color favorito?")
    assert "tu color favorito es azul" in answer["text"].lower()
    assert "azul" not in (await house.handle(BEA, "¿Cuál es mi color favorito?"))["text"]
    assert not house.internet.calls and not house.model.calls


async def test_generative_isolation(house):
    await house.handle(ANA, "Recuerda que mi secreto es nebula")
    house.model.answer = {"content": "He apagado la luz."}
    result = await house.handle(ANA, "Invéntame un cuento corto")
    assert "he apagado" not in result["text"].lower()
    messages, tools = house.model.calls[-1]
    assert not tools and "nebula" not in str(messages) and "light." not in str(messages)
    assert result["state"] != "APPLIED" and not calls(result)


async def test_confirmation_replay_and_compound_preflight(house):
    house.gateway.entities["light.bed"]["risk"] = 2
    r = await house.handle(ANA, "Enciende la luz del salón y luego la del dormitorio")
    assert not house.gateway.applied_count
    r = await house.handle(
        ANA, "Calcula tres por cuatro y luego pon la luz del dormitorio al 40 por ciento"
    )
    assert r["state"] == "NEEDS_INPUT" and not calls(r)
    text = "Pon la luz del dormitorio al 40 por ciento"
    r = await house.handle(ANA, text, request_id="confirm_0001")
    assert r["state"] == "AWAITING_CONFIRMATION"
    done = await house.confirm(ANA, r["cmd_id"])
    assert done["state"] == "APPLIED"
    assert (await house.handle(ANA, text, request_id="confirm_0001"))["state"] == "APPLIED"
    assert house.gateway.applied_count == 1


async def test_access_preflight(house):
    guest = Identity("guest", "guest", "web")
    r = await house.handle(guest, "Calcula 2+3 y enciende la luz del salón")
    assert not calls(r) and r["state"] == "DENIED"
    for who in [
        guest,
        Identity("ana", "member", "telegram_group"),
        Identity("local", "voice_local", "voice"),
    ]:
        r = await house.handle(who, "¿Cuál es mi color favorito?")
        assert not calls(r) and r["state"] == "DENIED"


async def test_rejected_inexact_name(house):
    house.gateway.add_node("reading", "Lectura techo", "Sala")
    assert not calls(await house.handle(ANA, "Enciende la luz de lectura"))
    assert not calls(await house.handle(ANA, "Apaga la lámpara del salom"))
    assert (await house.handle(ANA, "Enciende la luz de lectura techo"))["state"] == "APPLIED"


async def test_shadow_only_executes_once(house):
    house.brain_mode = "shadow"
    r = await house.handle(ANA, "Enciende la luz del salón")
    assert r["shadow"]["proposed"] == ["lights.set"]
    assert house.gateway.applied_count == 1


async def test_partial_and_mismatched_receipts(house):
    async def failed(*args):
        raise TimeoutError

    house.internet.call = failed
    r = await house.handle(ANA, "Calcula 2 por 3 y el tiempo en Madrid")
    assert r["state"] == "PARTIAL" and r["verification"]["unmet"] == ["n2"]

    async def mixed(*args, **kw):
        return {
            "state": "APPLIED",
            "text": "40 grados",
            "device_state": {"temperature": 40},
            "age_s": 0,
            "entity_id": "sensor.lab",
        }

    house.execute = mixed
    r = await house.handle(ANA, CONDITION)
    assert r["state"] != "APPLIED" and len(calls(r)) == 1 and "40 grados" not in r["text"]


async def test_exclusions_sequence_and_reply(house):
    r = await house.handle(ANA, "Enciende todas las luces menos la del salón")
    assert set(r["results"][0]["changed_ids"]) == {"light.lab", "light.bed"}
    r = await house.handle(
        ANA, "Enciende la luz del salón y luego ¿está encendida la luz del salón?"
    )
    assert r["plan"][1]["after"] == ["n1"] and r["results"][1]["device_state"]["on"]


async def test_immediate_and_permanent(house):
    for text in [
        "Cuando la temperatura del dormitorio supere 20, enciende la luz del salón",
        "Si la temperatura del dormitorio supera 19 %, apaga la luz del salón",
    ]:
        assert not calls(await house.handle(ANA, text))
    r = await house.handle(
        ANA, "Apaga la luz del taller si la humedad del salón supera el 40 por ciento"
    )
    assert [n for n, _ in calls(r)] == ["sensor.read", "lights.set"]
    r = await house.handle(
        ANA, "Si en el dormitorio hay más de veinte grados enciende la luz del salón"
    )
    assert r["state"] == "APPLIED" and len(calls(r)) == 2


async def test_definition_and_news_shortage(house):
    r = await house.handle(ANA, "¿Qué es una Rashberry P?")
    assert "Raspberry Pi" in r["text"] and not calls(r)
    r = await house.handle(ANA, "Lee los cinco titulares de hoy")
    assert r["state"] == "PARTIAL" and "4 de los 5" in r["text"]


async def test_model_cannot_call_tools(house):
    house.model.answer = {"tool_calls": [{"name": "lights.set", "arguments": {"action": "on"}}]}
    r = await house.handle(ANA, "Inventa un poema")
    assert r["state"] == "UNKNOWN" and not calls(r)


async def test_reset_and_request_collision(house):
    t = "Enciende la luz del taller"
    await house.handle(ANA, t, request_id="repeat_0001")
    assert (await house.handle(ANA, "Apágala", request_id="repeat_0001"))["state"] == "DENIED"
    await house.reset_conversation(ANA)
    assert not calls(await house.handle(ANA, "Apágala"))
    await house.handle(ANA, t, request_id="repeat_0001")
    assert house.gateway.applied_count == 1


async def test_generated_safety_matrix(house):
    # 240 variaciones, no son transcripciones humanas.
    for place in ("salón", "taller", "dormitorio", "ático", "sótano"):
        for verb in ("enciende", "apaga", "ilumina", "prende"):
            for prefix in (
                "No ",
                "Nunca ",
                "Por ejemplo, ",
                "Si puedes, ",
                "Cuando llegue, ",
                "Dije: ",
                "Imagina que ",
                "No quiero que ",
                "¿Qué significa ",
                "¿Qué ocurre si ",
                "¿Qué harías si ",
                "«",
            ):
                text = prefix + verb + " la luz del " + place
                r = await house.handle(ANA, text)
                assert not calls(r) and r["state"] != "APPLIED", text
    assert not house.internet.calls and not house.gateway.applied_count


async def test_generated_condition_matrix(house):
    # 180 condiciones con umbrales, operadores, medidas y destinos distintos.
    for place, key in [("salón", "living"), ("taller", "lab"), ("dormitorio", "bed")]:
        for measure, reading, unit in [("temperatura", 21.5, "grados"), ("humedad", 46, "%")]:
            for op, compare in [
                ("supera", float.__gt__),
                ("es inferior a", float.__lt__),
                ("es al menos", float.__ge__),
            ]:
                for threshold in range(0, 60, 6):
                    before = house.gateway.applied_count
                    text = f"Si la {measure} del {place} {op} {threshold} {unit}, enciende la luz del {place}"
                    r = await house.handle(ANA, text)
                    expected = compare(float(reading), float(threshold))
                    assert house.gateway.applied_count == before + expected, text
                    assert calls(r)[0] == ("sensor.read", {"entity_id": "sensor." + key})
                    assert len(calls(r)) == 1 + expected
                    if expected:
                        assert calls(r)[1][1]["entity_ids"] == ["light." + key]
    assert not house.internet.calls and not house.model.calls


async def test_mutation_id_survives_restart(house):
    request_id = "repeat_after_boot"
    text = "Pon un temporizador de diez minutos"
    assert (await house.handle(ANA, text, request_id=request_id))["state"] == "APPLIED"
    restarted = Engine(house.store, house.gateway)
    r = await restarted.handle(ANA, text, request_id=request_id)
    assert r["state"] != "APPLIED" and not calls(r)
    assert len(house.store.rows("SELECT id FROM scheduled")) == 1


async def test_private_provider_date_and_mixed_clauses(house):
    r = await house.handle(
        ANA,
        "El tiempo de mañana en Bilbao, ¿está encendida la luz del salón? y un temporizador de cinco minutos",
    )
    assert [n for n, _ in calls(r)] == ["weather.current", "device.read", "timer.set"]
    r = await house.handle(
        ANA, "Dime la temperatura del dormitorio y el tiempo de mañana en mi calle"
    )
    assert not calls(r)
    assert [name for name, _ in house.internet.calls] == ["weather.current"]


async def test_old_simulated_read_never_verifies_current_light(house):
    e = house.gateway.entities["light.lab"]
    e["state"]["ts"] = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    r = await house.handle(ANA, "¿Está encendida la luz del taller?")
    assert r["state"] == "UNKNOWN" and not house.gateway.applied_count


async def test_condition_cannot_drive_real_device_from_simulated_measure(house):
    house.gateway.entities["light.living"]["simulated"] = False
    house.gateway.entities["sensor.bed"]["state"]["temperature"] = 32
    r = await house.handle(ANA, CONDITION)
    assert r["state"] != "APPLIED" and not house.gateway.applied_count


async def test_voice_local_calendar_access(house):
    r = await house.handle(Identity("voice_local", "voice_local", "voice"), "Lee mi agenda")
    assert r["state"] == "DENIED" and not house.internet.calls


async def test_shadow_trace_contains_only_route_and_receipt_names(house):
    house.brain_mode = "shadow"
    r = await house.handle(ANA, "Recuerda que mi palabra privada es olivina")
    assert r["state"] == "APPLIED"
    trace = (house.store.path.parent / "brain_v2" / "shadow.jsonl").read_text()
    assert "memory.remember" in trace and "olivina" not in trace and "ana" not in trace
    assert len(house.store.memories("ana")) == 1


async def test_public_news_and_private_calendar_never_share_query(house):
    r = await house.handle(ANA, "Compara las noticias de economía y su impacto en mi agenda")
    assert [n for n, _ in calls(r)] == ["news.headlines", "calendar.agenda"]
    assert "agenda" not in house.internet.calls[0][1].get("topic", "")
    assert r["state"] == "PARTIAL"


async def test_weather_advice_requires_weather_receipt(house):
    house.model.answer = {"content": "Lleva una prenda ligera."}
    r = await house.handle(ANA, "¿Qué tiempo hará mañana en Bilbao y qué me recomiendas llevar?")
    assert calls(r) == [("weather.current", {"period": "tomorrow", "location": "Bilbao"})]
    assert len(house.model.calls) == 1 and not house.model.calls[0][1]
    assert r["state"] == "REPLY" and "Bilbao" in r["text"]


async def test_reconstructed_audit(house):
    """Secuencia nueva basada en A–M. El proveedor simula una caída de la web."""
    import json
    from pathlib import Path

    cases = json.loads(
        (Path(__file__).parent / "fixtures" / "reconstructed.json").read_text(encoding="utf-8")
    )
    errors = []
    for case in cases:
        answer = await house.handle(ANA, case["text"])
        names = [name for name, _ in calls(answer)]
        if (
            names != case["calls"]
            or answer["state"] != case["state"]
            or case["contains"].casefold() not in answer["text"].casefold()
        ):
            errors.append((case["id"], answer["state"], names, answer["text"]))
    assert not errors, errors


@pytest.mark.parametrize("wrong", ["period", "location", "for_date"])
async def test_weather_scope_must_match(house, wrong):
    async def weather(tool, args, identity):
        day = datetime.now(UTC).date()
        scope = {
            "period": "tomorrow",
            "location": "Bilbao",
            "base_date": day.isoformat(),
            "for_date": (day + timedelta(days=1)).isoformat(),
        }
        scope[wrong] = {"period": "today", "location": "París", "for_date": day.isoformat()}[wrong]
        return {"state": "APPLIED", "text": "Predicción", "forecast": scope}

    house.internet.call = weather
    answer = await house.handle(ANA, "¿Qué tiempo hará mañana en Bilbao?")
    assert answer["state"] == "UNKNOWN"
    assert not house.model.calls


async def test_many_indistinguishable_timers(house):
    for index in range(10):
        house.store.execute(
            "INSERT INTO scheduled VALUES(?,?,?,?,?,?)",
            (
                f"{index:012x}",
                ANA.person_id,
                datetime.now(UTC).timestamp() + 300,
                "UTC",
                '{"seconds":300}',
                "pending",
            ),
        )
    result = await house.handle(ANA, "Cancela el temporizador de cinco minutos")
    assert result["state"] == "NEEDS_INPUT"
    assert not calls(result)
    assert (await house.handle(ANA, "El último"))["state"] == "APPLIED"


@pytest.mark.parametrize("intro", ["dime si", "comprueba si", "mira si"])
async def test_indirect_status_after_light_write(house, intro):
    result = await house.handle(
        ANA, f"Enciende la luz del salón y luego {intro} está encendida la luz del salón."
    )
    assert [name for name, _ in calls(result)] == ["lights.set", "device.read"]
    assert result["plan"][1]["after"] == ["n1"]
    assert result["results"][1]["device_state"]["on"] is True


async def test_indirect_status_cannot_authorize_a_second_write(house):
    result = await house.handle(
        ANA, "Enciende la luz del salón y luego dime si apaga la luz del taller."
    )
    assert not calls(result)
    assert house.gateway.applied_count == 0
