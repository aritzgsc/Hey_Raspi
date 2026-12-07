"""Ciclo de vida de un motor de texto local, sin tocar servicios de otras aplicaciones."""

import asyncio
import contextlib
import os
import secrets
import socket
from pathlib import Path
from typing import TextIO

import httpx

from heyraspi.core.models import Proposal
from heyraspi.llm.backends import LlamaCppModel


class LlamaRuntime:
    progressive_tools = True
    direct_receipts = True

    def __init__(
        self,
        executable: Path,
        weights: Path,
        data: Path,
        threads: int | None = None,
        gpu_layers: int | None = None,
        log_path: Path | None = None,
        cache_mb: int | None = None,
        swa_full: bool | None = None,
    ):
        self.executable = executable.resolve(strict=True)
        self.weights = weights.resolve(strict=True)
        self.data = data
        self.gpu_layers = (
            int(os.getenv("HEYRASPI_LLM_GPU_LAYERS", "0")) if gpu_layers is None else gpu_layers
        )
        if not 0 <= self.gpu_layers <= 999:
            raise ValueError("Número de capas de GPU no válido")
        default_ctx = "4096" if os.getenv("HEYRASPI_BRAIN") in {"v2", "laya"} else "8192"
        self.context_size = int(os.getenv("HEYRASPI_LLM_CTX", default_ctx))
        if not 2048 <= self.context_size <= 8192:
            raise ValueError("Tamaño de contexto fuera de rango")
        self.cache_mb = (
            int(os.getenv("HEYRASPI_LLM_CACHE_MB", "0")) if cache_mb is None else cache_mb
        )
        self.swa_full = (
            os.getenv("HEYRASPI_LLM_SWA_FULL", "false") == "true" if swa_full is None else swa_full
        )
        if not 0 <= self.cache_mb <= 1024:
            raise ValueError("Caché del modelo fuera de rango")
        self.log_path = log_path
        self.log: TextIO | None = None
        configured_threads = (
            int(os.getenv("HEYRASPI_LLM_THREADS", "2")) if threads is None else threads
        )
        self.threads = min(max(configured_threads, 1), 4)
        self.process: asyncio.subprocess.Process | None = None
        self.task: asyncio.Task[None] | None = None
        self.client: LlamaCppModel | None = None
        self.keyfile: Path | None = None
        self.error = ""

    @property
    def ready(self) -> bool:
        return (
            self.client is not None and self.process is not None and self.process.returncode is None
        )

    def warm(self) -> None:
        if self.task is None:
            self.task = asyncio.create_task(self._boot())

    async def start(self) -> LlamaCppModel:
        self.warm()
        assert self.task is not None
        await asyncio.shield(self.task)
        if not self.ready or self.client is None:
            raise ValueError(self.error or "El motor local no está disponible")
        return self.client

    async def _boot(self) -> None:
        try:
            self.data.mkdir(parents=True, exist_ok=True)
            if self.log_path is not None:
                self.log = self.log_path.open("w", encoding="utf-8")
            self.keyfile = self.data / ("llama-" + secrets.token_hex(6) + ".key")
            key = secrets.token_urlsafe(32)
            with os.fdopen(
                os.open(self.keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
            ) as stream:
                stream.write(key + "\n")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            endpoint = f"http://127.0.0.1:{port}"
            self.process = await asyncio.create_subprocess_exec(
                str(self.executable),
                "--model",
                str(self.weights),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--api-key-file",
                str(self.keyfile.resolve()),
                "--ctx-size",
                str(self.context_size),
                "--threads",
                str(self.threads),
                "--threads-batch",
                str(min(os.cpu_count() or 2, 4)),
                "--batch-size",
                "512",
                "--ubatch-size",
                "128",
                "--parallel",
                "1",
                "--n-gpu-layers",
                str(self.gpu_layers),
                "--jinja",
                "--no-mmproj",
                "--no-webui",
                "--no-warmup",
                "--reasoning",
                "off",
                "--cache-ram",
                str(self.cache_mb),
                *(["--swa-full"] if self.swa_full else []),
                "--alias",
                "heyraspi-local",
                cwd=self.executable.parent,
                stdout=self.log if self.log is not None else asyncio.subprocess.DEVNULL,
                stderr=self.log if self.log is not None else asyncio.subprocess.DEVNULL,
                creationflags=0x08000000 if os.name == "nt" else 0,
            )
            async with asyncio.timeout(35):
                async with httpx.AsyncClient(timeout=1, trust_env=False) as client:
                    while self.process.returncode is None:
                        try:
                            response = await client.get(
                                endpoint + "/health", headers={"Authorization": "Bearer " + key}
                            )
                            if response.status_code == 200:
                                self.client = LlamaCppModel(endpoint, key)
                                return
                        except httpx.HTTPError:
                            pass
                        await asyncio.sleep(0.15)
            self.error = "El proceso de llama.cpp no pudo arrancar"
        except (OSError, TimeoutError, ValueError):
            self.error = "No se pudo preparar el motor local en el plazo previsto"
        await self._stop()

    async def route_intent(self, messages: list[dict], options: list[dict]) -> dict:
        return await (await self.start()).route_intent(messages, options)

    async def select_meaning(self, question: str, text: str, choices: dict[str, str]) -> str:
        return await (await self.start()).select_meaning(question, text, choices)

    async def route_tools(
        self, messages: list[dict], schema: dict, *, max_tokens: int = 192
    ) -> dict:
        return await (await self.start()).route_tools(messages, schema, max_tokens=max_tokens)

    async def route_request(self, messages: list[dict], schema: dict) -> dict:
        return await (await self.start()).route_request(messages, schema)

    async def chat(self, messages: list[dict]) -> dict:
        return await (await self.start()).chat(messages)

    async def turn(self, messages: list[dict], tools: list[dict]) -> dict:
        return await (await self.start()).turn(messages, tools)

    async def prime(self, messages: list[dict], tools: list[dict]) -> dict:
        return await (await self.start()).prime(messages, tools)

    async def interpret(self, payload: dict, options: dict, *, on_turn) -> dict:
        return await (await self.start()).interpret(payload, options, on_turn=on_turn)

    async def extract_read(self, text: str, domain: str | None) -> dict:
        return await (await self.start()).extract_read(text, domain)

    async def choose_news_passages(self, options: dict[str, dict[str, str]]) -> dict:
        return await (await self.start()).choose_news_passages(options)

    async def propose(self, text: str, candidates: list[str]) -> Proposal | str:
        return await (await self.start()).propose(text, candidates)

    async def respond(self, text: str, candidates: list[str], context: dict) -> Proposal | str:
        return await (await self.start()).respond(text, candidates, context)

    async def classify_light(self, text: str) -> str | None:
        return await (await self.start()).classify_light(text)

    async def _stop(self) -> None:
        self.client = None
        if self.process is not None and self.process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self.process.terminate()
            try:
                await asyncio.wait_for(self.process.wait(), 5)
            except TimeoutError:
                self.process.kill()
                await self.process.wait()
        if self.log is not None:
            self.log.close()
            self.log = None
        if self.keyfile is not None:
            self.keyfile.unlink(missing_ok=True)

    async def close(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        await self._stop()
