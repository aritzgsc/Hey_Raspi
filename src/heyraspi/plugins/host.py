import asyncio
import json
import os
import secrets
import sys
import tomllib
from pathlib import Path

from heyraspi.core.models import Proposal


class PluginHost:
    def __init__(self, path: Path | None = None):
        self.path = path or Path(__file__).parent / "temporizador"

    def manifest(self) -> dict:
        manifest = tomllib.loads((self.path / "plugin.toml").read_text(encoding="utf-8"))
        plugin = manifest["plugin"]
        if (plugin["api"], plugin["name"], plugin["entrypoint"]) != (
            "1",
            "temporizador",
            "worker.py",
        ) or set(manifest["capabilities"]["request"]) != {"scheduler.own", "notify.self"}:
            raise ValueError("Capacidades de plugin no aprobadas")
        return manifest

    @staticmethod
    def request(args: dict, token: str, request_id: str) -> bytes:
        return (
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "token": token,
                    "method": "timer.translate",
                    "deadline_ms": 5000,
                    "params": args,
                }
            ).encode()
            + b"\n"
        )

    async def translate(self, args: dict) -> Proposal:
        self.manifest()
        request_id = secrets.token_hex(12)
        socket = os.getenv("HEYRASPI_TIMER_SOCKET")
        if socket:
            raw = await self.unix_call(socket, args, request_id)
        else:
            raw = await self.worker_call(args, request_id)
        result = json.loads(raw)
        if (
            not isinstance(result, dict)
            or result.get("jsonrpc") != "2.0"
            or result.get("id") != request_id
            or "result" not in result
        ):
            raise ValueError("El plugin ha rechazado la petición")
        return Proposal(result["result"]["tool"], result["result"]["arguments"])

    async def unix_call(self, socket: str, args: dict, request_id: str) -> bytes:
        key_path = os.getenv("HEYRASPI_TIMER_TOKEN_PATH")
        connect = getattr(asyncio, "open_unix_connection", None)
        if not key_path or not connect or not Path(socket).is_absolute():
            raise ValueError("El transporte aislado del temporizador no está configurado")
        key = Path(key_path).read_text().strip()
        if not 32 <= len(key) <= 128:
            raise ValueError("Credencial del plugin no válida")
        async with asyncio.timeout(5):
            reader, writer = await connect(socket, limit=16384)
            try:
                writer.write(self.request(args, key, request_id))
                await writer.drain()
                return await reader.readline()
            finally:
                writer.close()
                await writer.wait_closed()

    async def worker_call(self, args: dict, request_id: str) -> bytes:
        token = secrets.token_urlsafe(32)
        env = {
            name: os.environ[name]
            for name in ("SYSTEMROOT", "WINDIR", "TMP", "TEMP", "LANG")
            if name in os.environ
        }
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            str(self.path / "worker.py"),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={**env, "HEYRASPI_PLUGIN_TOKEN": token},
            limit=16384,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        assert process.stdin is not None and process.stdout is not None
        try:
            async with asyncio.timeout(5):
                process.stdin.write(self.request(args, token, request_id))
                await process.stdin.drain()
                process.stdin.close()
                raw = await process.stdout.readline()
                await process.wait()
            if process.returncode:
                raise ValueError("El plugin ha rechazado la petición")
            return raw
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
