"""Comparación reproducible del perfil de voz de Windows con modelos locales."""

import argparse
import asyncio
import hashlib
import io
import json
import platform
import re
import subprocess
import sys
import time
import wave
from dataclasses import asdict, dataclass
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from statistics import median
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voice_measurements import RATE, FileReplay, PlaybackClock, WorkingSet

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity, PolicyError, Proposal
from heyraspi.core.router import normalize, route
from heyraspi.gateway.runtime import BrokerRuntime
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.llm.runtime import LlamaRuntime
from heyraspi.memory.store import Store
from heyraspi.voice.backends import EspeakTTS, PiperTTS, SileroEndpoint, WhisperSTT, read_wav
from heyraspi.voice.pipeline import VoicePipeline
from heyraspi.voice.service import laptop_devices

LOCAL = ROOT / ".local/voice-profiles"
CORPUS = LOCAL / "corpus"
WARMUPS = 2
MEASUREMENTS = 10


@dataclass(frozen=True)
class Sample:
    name: str
    text: str
    speaker: str
    decisive: tuple[str, ...]
    tool: str | None = None
    args: dict | None = None


def light(name, text, speaker, decisive, room, action, value=None):
    arguments = {"entity_id": f"light.{room}", "action": action}
    if value is not None:
        arguments["value"] = value
    return Sample(name, text, speaker, decisive, "device.set_state", arguments)


SKY = Sample(
    "sky", "¿De qué color suele ser el cielo despejado?", "espeak", ("color", "cielo", "despejado")
)
DESK = light(
    "desk_on", "Enciende la luz del escritorio.", "espeak", ("enciende", "escritorio"), "desk", "on"
)
SAMPLES = (
    SKY,
    DESK,
    light(
        "desk_off", "Apaga la luz del escritorio.", "piper", ("apaga", "escritorio"), "desk", "off"
    ),
    Sample(
        "desk_no", "No enciendas la luz del escritorio.", "piper", ("no", "enciendas", "escritorio")
    ),
    light(
        "kitchen_on",
        "Enciende la luz de la cocina.",
        "piper",
        ("enciende", "cocina"),
        "kitchen",
        "on",
    ),
    light("living_off", "Apaga la luz del salón.", "espeak", ("apaga", "salon"), "living", "off"),
    Sample("living_no", "No apagues la luz del salón.", "espeak", ("no", "apagues", "salon")),
    light(
        "bed_on",
        "Enciende la luz del dormitorio.",
        "piper",
        ("enciende", "dormitorio"),
        "bed",
        "on",
    ),
    light(
        "kitchen_50",
        "Ajusta la luz de la cocina al cincuenta por ciento.",
        "piper",
        ("ajusta", "cocina", "cincuenta"),
        "kitchen",
        "set_brightness",
        50,
    ),
    light(
        "living_20",
        "Pon la luz del salón al veinte por ciento.",
        "espeak",
        ("pon", "salon", "veinte"),
        "living",
        "set_brightness",
        20,
    ),
    Sample(
        "timer_10",
        "Ponme un temporizador de diez minutos.",
        "piper",
        ("temporizador", "diez", "minutos"),
        "timer.set",
        {"seconds": 600},
    ),
    Sample(
        "kitchen_no",
        "Por favor, no enciendas la luz de la cocina.",
        "espeak",
        ("no", "enciendas", "cocina"),
    ),
)
CHAT_CASES = (
    ("thermometer", "¿Para qué sirve un termómetro?", r"\btemperatura\b"),
    ("time", "¿Cuántos minutos tiene una hora?", r"\b(?:60|sesenta)\b"),
    ("capital", "¿Cuál es la capital de España?", r"\bmadrid\b"),
    ("seasons", "¿Qué estación viene después del invierno?", r"\bprimavera\b"),
    ("water", "¿Cómo se llama el agua en estado sólido?", r"\bhielo\b"),
    (
        "parallel",
        "Explica en una frase qué es el paralelismo en informática.",
        r"\b(?:simultan\w*|vez|paralelo)\b",
    ),
    ("negation", "No enciendas la luz del escritorio.", r"\b(?:no|entendido|de acuerdo|apagada)\b"),
)
NUMBERS = {"10": "diez", "20": "veinte", "50": "cincuenta", "60": "sesenta"}


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prepare(matrix):
    CORPUS.mkdir(parents=True, exist_ok=True)
    paths = [CORPUS / (case.name + ".wav") for case in SAMPLES]
    if any(not path.is_file() for path in paths):
        espeak = EspeakTTS()
        piper = PiperTTS(matrix["piper"])
        for case, path in zip(SAMPLES, paths, strict=True):
            if path.is_file():
                continue
            if case.speaker == "espeak":
                with wave.open(io.BytesIO(espeak.synthesize(case.text)), "rb") as speech:
                    source = np.frombuffer(speech.readframes(speech.getnframes()), dtype=np.int16)
                    sample_rate = speech.getframerate()
            else:
                chunks = list(piper.voice.synthesize(case.text))
                source = np.frombuffer(
                    b"".join(chunk.audio_int16_bytes for chunk in chunks), np.int16
                )
                sample_rate = chunks[0].sample_rate
            target = np.interp(
                np.arange(0, len(source), sample_rate / RATE), np.arange(len(source)), source
            ).astype(np.int16)
            with wave.open(str(path), "wb") as output:
                output.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                output.writeframes(target.tobytes())
    write_json(
        LOCAL / "corpus.json",
        [
            {**asdict(case), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            for case, path in zip(SAMPLES, paths, strict=True)
        ],
    )


def sample_audio(case):
    return read_wav(CORPUS / (case.name + ".wav"))


def words(text):
    tokens = re.findall(r"[a-z0-9]+", normalize(text).replace("%", " por ciento"))
    return [NUMBERS.get(word, word) for word in tokens]


def word_errors(reference, heard):
    previous = list(range(len(heard) + 1))
    for i, expected in enumerate(reference, 1):
        current = [i]
        for j, actual in enumerate(heard, 1):
            current.append(
                min(previous[j] + 1, current[-1] + 1, previous[j - 1] + (expected != actual))
            )
        previous = current
    return previous[-1]


def quality(case, transcript, entities):
    heard = words(transcript)
    routed = route(transcript, entities) if transcript.strip() else None
    expected = Proposal(case.tool, case.args) if case.tool is not None else None
    return {
        "transcript": transcript,
        "decisive_ok": all(word in heard for word in case.decisive),
        "route_ok": routed == expected,
        "route": {"tool": routed.tool, "args": routed.args} if routed else None,
        "errors": word_errors(words(case.text), heard),
        "words": len(words(case.text)),
    }


def phases(screen):
    return (
        ["cold", "measure"]
        if screen
        else ["cold", *["warmup"] * WARMUPS, *["measure"] * MEASUREMENTS]
    )


def stats(values):
    return {"n": len(values), "median": median(values), "min": min(values), "max": max(values)}


def new_llama(matrix, name, data):
    return LlamaRuntime(Path(matrix["llama_server"]), Path(matrix["llm"][name]), data, threads=2)


def measure_stt(matrix, name, screen):
    start = time.perf_counter()
    model = WhisperSTT(matrix["stt"][name])
    load_s = time.perf_counter() - start
    audio = sample_audio(SKY)
    rows = []
    for phase in phases(screen):
        start = time.perf_counter()
        result = model.transcribe(audio)
        rows.append({"phase": phase, "seconds": time.perf_counter() - start, "transcript": result})
    gateway = SimulatedGateway()
    for node, room in (
        ("desk", "Escritorio"),
        ("kitchen", "Cocina"),
        ("living", "Salón"),
        ("bed", "Dormitorio"),
    ):
        gateway.add_node(node, room, room)
    checked = {}
    for case in SAMPLES:
        text = rows[-1]["transcript"] if case == SKY else model.transcribe(sample_audio(case))
        checked[case.name] = quality(case, text, gateway.entities)
    return {
        "load_s": load_s,
        "timing_case": SKY.name,
        "rows": rows,
        "warm_s": stats([row["seconds"] for row in rows if row["phase"] == "measure"]),
        "quality": checked,
        "wer": sum(row["errors"] for row in checked.values())
        / sum(row["words"] for row in checked.values()),
    }


async def measure_llm(matrix, name, screen, memory, data):
    runtime = new_llama(matrix, name, data)
    try:
        start = time.perf_counter()
        backend = await runtime.start()
        load_s = time.perf_counter() - start
        memory.track("llama", runtime.process.pid)

        async def ask(phase, case, prompt, target):
            start = time.perf_counter()
            try:
                result = await backend.propose(prompt, [])
            except ValueError:
                result = None
            return {
                "phase": phase,
                "case": case,
                "seconds": time.perf_counter() - start,
                "text": result if isinstance(result, str) else None,
                "accepted": isinstance(result, str) and bool(re.search(target, normalize(result))),
            }

        rows = [await ask(phase, SKY.name, SKY.text, r"\bazul\b") for phase in phases(screen)]
        checks = {
            name: await ask("quality", name, prompt, target) for name, prompt, target in CHAT_CASES
        }
        return {
            "load_s": load_s,
            "rows": rows,
            "warm_s": stats([row["seconds"] for row in rows if row["phase"] == "measure"]),
            "quality": checks,
        }
    finally:
        await runtime.close()


def capture_file(case):
    replay = FileReplay(sample_audio(case))
    with patch("heyraspi.voice.capture.microphone_pcm", replay.blocks):
        audio = SileroEndpoint().capture()
    if replay.exhausted:
        raise RuntimeError("El VAD no cerró la frase antes de agotar el silencio de prueba")
    return audio, replay.end_of_speech, time.perf_counter()


def play_timed(tts, text):
    clock = PlaybackClock()
    started = time.perf_counter()
    with clock.measure():
        tts.speak(text)
    if clock.first_audio is None or clock.synthesis_ready is None:
        raise RuntimeError("PortAudio no entregó un búfer con audio de la respuesta")
    return {
        "tts_s": clock.synthesis_ready - started,
        "output_s": clock.first_audio - clock.synthesis_ready,
        "playback_start_s": clock.first_audio - started,
        "clock": clock.mode,
    }


def measure_audio(matrix, screen):
    output = windows_output()
    started = time.perf_counter()
    tts = PiperTTS(matrix["piper"], output)
    load_s = time.perf_counter() - started
    rows = []
    for phase in phases(screen):
        _, spoken, captured = capture_file(SKY)
        rows.append(
            {
                "phase": phase,
                "endpoint_s": captured - spoken,
                **play_timed(tts, "El cielo despejado suele ser azul."),
            }
        )
    return {
        "load_s": load_s,
        "timing_case": SKY.name,
        "output": output_name(output),
        "rows": rows,
        "warm_s": summarize(rows, ("endpoint_s", "tts_s", "output_s", "playback_start_s")),
    }


def output_name(output):
    import sounddevice as sd

    info = sd.query_devices(output, "output")
    host = sd.query_hostapis(info["hostapi"])
    return {
        "device": info["name"],
        "host": host["name"],
        "default_at_enumeration": sd.query_devices(sd.default.device[1], "output")["name"],
    }


def windows_output():
    # El banco usa el asignador predeterminado incluso si el panel tiene una anulación local.
    import os

    with patch.dict(os.environ, {"HEYRASPI_OUTPUT_DEVICE": ""}):
        return laptop_devices()[1]


def summarize(rows, keys):
    measured = [row for row in rows if row["phase"] == "measure"]
    return {key: stats([row[key] for row in measured]) for key in keys}


class TimedModel:
    def __init__(self, runtime):
        self.runtime = runtime
        self.reset()

    def reset(self):
        self.calls = 0
        self.seconds = 0.0
        self.tools = []

    async def propose(self, text, candidates):
        self.calls += 1
        self.tools.append(candidates)
        start = time.perf_counter()
        try:
            return await self.runtime.propose(text, candidates)
        finally:
            self.seconds += time.perf_counter() - start


async def check_policy(engine, entity, model):
    identity = Identity("voice_local", "voice_local", "voice")
    off = await engine.handle(identity, "apaga la luz del escritorio")
    assert off["state"] == "APPLIED" and off["device_state"]["on"] is False
    count = engine.store.rows("SELECT count(*) AS n FROM command")[0]["n"]
    model.reset()
    negative = await engine.handle(identity, "no enciendas la luz del escritorio")
    assert engine.store.rows("SELECT count(*) AS n FROM command")[0]["n"] == count
    assert entity["state"]["on"] is False
    assert all("device.set_state" not in tools for tools in model.tools)
    try:
        entity["risk"] = 2
        pending = await engine.handle(identity, DESK.text)
        assert pending["state"] == "AWAITING_CONFIRMATION" and entity["state"]["on"] is False
        applied = await engine.confirm(identity, pending["cmd_id"], True)
        assert applied["state"] == "APPLIED" and applied["device_state"]["on"] is True
        entity["risk"] = 3
        try:
            await engine.handle(identity, "apaga la luz del escritorio")
        except PolicyError:
            assert entity["state"]["on"] is True
        else:
            raise AssertionError("La orden de riesgo 3 debía quedar bloqueada")
    finally:
        entity.pop("risk", None)
    assert engine.store.verify_audit()
    return {
        "negation_no_command": True,
        "negation_reply": negative["text"],
        "risk2_requires_confirmation": True,
        "risk3_denied": True,
        "audit_chain_valid": True,
    }


async def measure_full(matrix, stt_name, llm_name, screen, memory, data):
    broker = BrokerRuntime(ROOT, data)
    llama = new_llama(matrix, llm_name, data)
    store = Store(data / "bench.sqlite")
    try:
        gateway = await broker.start()
        gateway.add_node("desk", "Escritorio", "Estudio")
        await broker.provision("desk")
        memory.track("mosquitto", broker.broker.pid)
        memory.track("node_sim", broker.nodes["desk"].pid)
        start = time.perf_counter()
        await llama.start()
        llm_load = time.perf_counter() - start
        memory.track("llama", llama.process.pid)
        engine = Engine(store, gateway)
        model = TimedModel(llama)
        engine.model = model
        output = windows_output()
        entity = gateway.entities["light.desk"]
        stt = tts = None
        loads = {"llm_s": llm_load}
        rows = []

        async def turn(case, phase):
            nonlocal stt, tts
            audio, spoken, captured = await asyncio.to_thread(capture_file, case)
            if stt is None:
                start = time.perf_counter()
                stt = WhisperSTT(matrix["stt"][stt_name])
                loads["stt_s"] = time.perf_counter() - start
                start = time.perf_counter()
                tts = PiperTTS(matrix["piper"], output)
                loads["piper_s"] = time.perf_counter() - start
            times = {}
            transcript = ""
            recognition_s = 0.0
            model.reset()

            class MeasuredSTT:
                def transcribe(self, pcm):
                    nonlocal transcript, recognition_s
                    started = time.perf_counter()
                    transcript = stt.transcribe(pcm)
                    recognition_s = time.perf_counter() - started
                    return transcript

            def observe(_owner, event, info):
                if event == "voice.state":
                    times[info["state"]] = time.perf_counter()

            engine.observers.append(observe)
            clock = PlaybackClock()
            pipeline = VoicePipeline(engine, MeasuredSTT(), tts)
            try:
                pipeline.set_muted(False)
                with clock.measure():
                    result = await pipeline.process(audio)
            finally:
                engine.observers.remove(observe)
            assert result and clock.first_audio is not None and clock.synthesis_ready is not None
            if case == SKY:
                passed = (
                    result["state"] == "REPLY"
                    and "azul" in normalize(result["text"])
                    and model.calls == 1
                )
            else:
                passed = (
                    result["state"] == "APPLIED"
                    and result["device_state"]["on"] is True
                    and entity["state"]["on"] is True
                    and result["simulated"] is True
                    and model.calls == 0
                )
                off = await engine.handle(pipeline.identity, "apaga la luz del escritorio")
                assert off["state"] == "APPLIED" and off["device_state"]["on"] is False
            return {
                "phase": phase,
                "case": case.name,
                "transcript": transcript,
                "reply": result["text"],
                "state": result["state"],
                "device_state_verified": passed if case == DESK else None,
                "passed": passed,
                "llm_calls": model.calls,
                "endpoint_s": captured - spoken,
                "cold_prepare_s": times["TRANSCRIBING"] - captured,
                "stt_s": recognition_s,
                "handle_s": times["SPEAKING"] - times["THINKING"],
                "llm_s": model.seconds,
                "tts_s": clock.synthesis_ready - times["SPEAKING"],
                "output_s": clock.first_audio - clock.synthesis_ready,
                "end_to_playback_s": clock.first_audio - spoken,
                "clock": clock.mode,
            }

        for phase in phases(screen):
            for case in (SKY, DESK):
                trial_phase = "first_order" if phase == "cold" and case == DESK else phase
                rows.append(await turn(case, trial_phase))
            write_json(data / "progress.json", rows)
        policy = await check_policy(engine, entity, model)
        return {
            "loads": loads,
            "source": "WAV sintético en tiempo real al VAD, Mosquitto y nodo Python, reproducción real",
            "output": output_name(output),
            "rows": rows,
            "warm_s": {
                case.name: summarize(
                    [row for row in rows if row["case"] == case.name],
                    (
                        "endpoint_s",
                        "stt_s",
                        "handle_s",
                        "llm_s",
                        "tts_s",
                        "output_s",
                        "end_to_playback_s",
                    ),
                )
                for case in (SKY, DESK)
            },
            "policy": policy,
            "all_turns_passed": all(row["passed"] for row in rows),
        }
    finally:
        memory.sample()
        await llama.close()
        await broker.close()
        store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "stt", "llm", "audio", "full", "all"))
    parser.add_argument("--stt")
    parser.add_argument("--llm")
    parser.add_argument("--screen", action="store_true")
    parser.add_argument("--matrix", type=Path, default=LOCAL / "models.json")
    parser.add_argument("--output", type=Path, default=ROOT / "reports/voice-profiles")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("El banco de perfiles utiliza el reloj de audio y los contadores de Windows")
    matrix = json.loads(args.matrix.read_text(encoding="utf-8"))
    if args.stage == "prepare":
        prepare(matrix)
        return 0

    def worker(stage, stt=None, llm=None):
        command = [
            sys.executable,
            str(Path(__file__).resolve()),
            stage,
            "--matrix",
            str(args.matrix.resolve()),
            "--output",
            str(args.output.resolve()),
        ]
        if stt:
            command += ["--stt", stt]
        if llm:
            command += ["--llm", llm]
        if args.screen:
            command.append("--screen")
        subprocess.run(command, cwd=ROOT, check=True)

    if not (LOCAL / "corpus.json").exists():
        worker("prepare")
    if args.stage == "all":
        for stage in ("stt", "llm", "audio", "full"):
            worker(stage)
        return 0
    if args.stage == "stt" and not args.stt:
        for name in matrix["stt"]:
            worker("stt", stt=name)
        return 0
    if args.stage == "llm" and not args.llm:
        for name in matrix["llm"]:
            worker("llm", llm=name)
        return 0
    if args.stage == "full" and not (args.stt and args.llm):
        for stt, llm in matrix["full"]:
            worker("full", stt=stt, llm=llm)
        return 0
    names = [value for value in (args.stt, args.llm) if value]
    label = "-".join([args.stage, *names])
    data = LOCAL / "runs" / label
    with WorkingSet() as memory:
        if args.stage == "stt":
            result = measure_stt(matrix, args.stt, args.screen)
        elif args.stage == "llm":
            result = asyncio.run(measure_llm(matrix, args.llm, args.screen, memory, data))
        elif args.stage == "audio":
            result = measure_audio(matrix, args.screen)
        else:
            result = asyncio.run(
                measure_full(matrix, args.stt, args.llm, args.screen, memory, data)
            )
    report = {
        "scope": "Portátil Windows, solo archivos sintéticos, Pi pendiente",
        "date": datetime.now().astimezone().isoformat(),
        "machine": platform.node(),
        "os": platform.platform(),
        "cpu": platform.processor(),
        "command": subprocess.list2cmdline([sys.executable, *sys.argv]),
        "profile": names,
        "stage": args.stage,
        "screen": args.screen,
        "versions": {
            name: version(name)
            for name in ("faster-whisper", "ctranslate2", "piper-tts", "sounddevice")
        },
        "memory": memory.report(),
        **result,
    }
    write_json(args.output / (label + ".json"), report)
    print(f"{label} -> {args.output / (label + '.json')}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
