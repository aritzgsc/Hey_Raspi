"""E1–E3 con motores reales, reutilizando el contrato local de la aplicación."""

import asyncio
import concurrent.futures
import json
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
from metrics import scaling

from heyraspi.llm.runtime import LlamaRuntime
from heyraspi.voice.backends import EspeakTTS, WhisperSTT, read_wav


class Session:
    def __init__(self, client: httpx.Client, model: str, version: str, threads: int, direct: bool):
        self.client, self.model, self.version, self.threads, self.direct = (
            client,
            model,
            version,
            threads,
            direct,
        )
        self.route = "/v1/chat/completions" if direct else "/api/chat"

    def request(self, prompt: str, limit: int, stream: bool = False) -> dict:
        messages = [{"role": "user", "content": prompt}]
        if self.direct:
            return {
                "model": "heyraspi-local",
                "messages": messages,
                "max_tokens": limit,
                "seed": 42,
                "temperature": 0,
                "stream": stream,
            }
        return {
            "model": self.model,
            "messages": messages,
            "stream": stream,
            "think": False,
            "options": {
                "num_ctx": 1024,
                "num_predict": limit,
                "num_thread": self.threads,
                "seed": 42,
                "temperature": 0,
            },
        }

    def metadata(self) -> dict:
        return {
            "model": self.model,
            "model_version": self.version,
            "backend": "llama.cpp" if self.direct else "Ollama",
        }

    def generate(self, prompt: str, limit: int) -> dict:
        response = self.client.post(self.route, json=self.request(prompt, limit))
        response.raise_for_status()
        data = response.json()
        timings = data.get("timings", {})
        content = (
            data["choices"][0]["message"]["content"] if self.direct else data["message"]["content"]
        )
        if not isinstance(content, str) or not content.strip():
            raise ValueError("El LLM no devolvió texto")
        return {
            **self.metadata(),
            "prefill_tokens": timings.get("prompt_n", data.get("prompt_eval_count")),
            "prefill_ns": int(timings["prompt_ms"] * 1_000_000)
            if "prompt_ms" in timings
            else data.get("prompt_eval_duration"),
            "decode_tokens": timings.get("predicted_n", data.get("eval_count")),
            "decode_ns": int(timings["predicted_ms"] * 1_000_000)
            if "predicted_ms" in timings
            else data.get("eval_duration"),
        }

    def stream(self, prompt: str, limit: int) -> Iterator[str]:
        with self.client.stream(
            "POST", self.route, json=self.request(prompt, limit, True)
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if self.direct:
                    if not line.startswith("data:"):
                        continue
                    line = line[5:].strip()
                    if line == "[DONE]":
                        break
                    choices = json.loads(line).get("choices", [])
                    text = choices[0].get("delta", {}).get("content") if choices else None
                else:
                    text = json.loads(line).get("message", {}).get("content") if line else None
                if isinstance(text, str) and text:
                    yield text


@contextmanager
def session(root: Path, model: str, threads: int):
    if os.getenv("HEYRASPI_LLM_BACKEND") == "llamacpp":
        weights = Path(os.environ["HEYRASPI_LLM_WEIGHTS"])
        with asyncio.Runner() as runner:
            runtime = LlamaRuntime(
                Path(os.environ["HEYRASPI_LLM_SERVER"]), weights, root / ".local/bench-llm", threads
            )
            try:
                backend = runner.run(runtime.start())
                with httpx.Client(
                    base_url=backend.endpoint,
                    headers={"Authorization": "Bearer " + backend.key},
                    timeout=120,
                    trust_env=False,
                ) as client:
                    yield Session(client, model, weights.name, threads, True)
            finally:
                runner.run(runtime.close())
    else:
        with httpx.Client(
            base_url="http://127.0.0.1:11434", timeout=120, trust_env=False
        ) as client:
            tags = client.get("/api/tags")
            tags.raise_for_status()
            version = next(
                (item.get("digest") for item in tags.json()["models"] if item.get("name") == model),
                None,
            )
            if not version or model.endswith(":cloud"):
                raise ValueError("El modelo de Ollama no está instalado localmente")
            yield Session(client, model, version, threads, False)


def speech_overlap(engine: Session, overlap: bool, dry: bool) -> dict:
    start = time.perf_counter()
    parts = []
    buffer = ""
    first = None

    def synthesize(text: str) -> float:
        EspeakTTS().synthesize(text)
        return time.perf_counter() - start

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        pending = []
        for piece in engine.stream("Di dos frases cortas sobre una casa.", 24 if dry else 128):
            buffer += piece
            while boundary := re.search(r"[.!?](?:\s|$)", buffer):
                parts.append(buffer[: boundary.end()].strip())
                buffer = buffer[boundary.end() :]
                if overlap:
                    pending.append(pool.submit(synthesize, parts[-1]))
        if buffer.strip():
            parts.append(buffer.strip())
            if overlap:
                pending.append(pool.submit(synthesize, parts[-1]))
        if not overlap:
            pending = [pool.submit(synthesize, part) for part in parts]
        for future in pending:
            ready = future.result()
            first = ready if first is None else min(first, ready)
    if first is None:
        raise ValueError("No se recibió texto para sintetizar")
    return {
        **engine.metadata(),
        "first_audio_ready_s": first,
        "audio_played": False,
        "tts": "eSpeak NG de reserva",
        "sentences": len(parts),
    }


def run_models(root: Path, dry: bool, record, skipped, summary) -> None:
    model = os.environ["HEYRASPI_LLM_MODEL"]
    prompt = "Di solo Hola." if dry else "Explica brevemente qué es el paralelismo."
    limit = 8 if dry else 128
    baseline = None
    for threads in [1, 2, 3, 4]:
        with session(root, model, threads) as engine:
            result = record(
                "E1", f"{threads} threads", lambda: engine.generate(prompt, limit), threads
            )
        if baseline is None:
            baseline = result
        summary[-1].update(scaling(baseline, result, threads))
    with session(root, model, 2) as engine:
        for overlap in [False, True]:
            record(
                "E2",
                "overlap" if overlap else "serial",
                lambda overlap=overlap: speech_overlap(engine, overlap, dry),
            )
        stt_path = os.getenv("HEYRASPI_STT_MODEL", "")
        fixture = root / "tests/fixtures/light_on_es.wav"
        if not stt_path or not fixture.exists():
            skipped("E3", "Configura STT y genera el WAV reproducible con demo-voz")
            return
        stt = WhisperSTT(stt_path)
        audio = read_wav(fixture)
        for overlap in [False, True]:

            def recognition(overlap=overlap):
                if overlap:
                    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                        transcription = pool.submit(stt.transcribe, audio)
                        generation = pool.submit(engine.generate, prompt, limit)
                        text, extra = transcription.result(), generation.result()
                else:
                    text, extra = stt.transcribe(audio), engine.generate(prompt, limit)
                if not text.strip():
                    raise ValueError("El STT no reconoció la muestra del banco")
                return {**extra, "stt_model": Path(stt_path).name, "transcript_chars": len(text)}

            record("E3", "parallel" if overlap else "serial", recognition)
