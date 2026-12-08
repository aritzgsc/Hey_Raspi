import asyncio
import hashlib
import json
import os
import secrets
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity, PolicyError, Role


class TelegramChannel:
    def __init__(self, engine: Engine, users: dict[int, tuple[str, str]], chats: set[int]):
        self.engine, self.users, self.chats = engine, users, chats
        self.transcriber: Any = None

    async def receive(
        self,
        user_id: int,
        chat_id: int,
        text: str,
        group: bool = False,
        confirmation: str | None = None,
    ) -> dict[str, Any] | None:
        if user_id not in self.users or chat_id not in self.chats:
            return None
        owner, role = self.users[user_id]
        identity = Identity(
            owner, cast(Role, role), "telegram_group" if group else "telegram_direct"
        )
        try:
            if confirmation:
                return await self.engine.confirm(identity, confirmation)
            command = text.split()[0].split("@")[0] if text.split() else ""
            if command in {"/start", "/ayuda"}:
                text = "ayuda"
            elif command == "/estado":
                text = "qué temperatura hay"
            elif command == "/luz":
                text = (
                    "apaga la luz"
                    if text.strip().endswith(("off", "apagar"))
                    else "enciende la luz"
                )
            return await self.engine.handle(identity, text)
        except (PolicyError, ValueError):
            return {"state": "DENIED", "text": "Esta petición no está permitida en este canal."}


async def poll(channel: TelegramChannel, token: str, data_dir: Path) -> None:
    """Un bloqueo del sistema operativo evita dos sondeos del mismo token."""
    from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup
    from telegram.error import NetworkError, RetryAfter, TelegramError

    data_dir.mkdir(parents=True, exist_ok=True)
    lock_file = data_dir / ("telegram-" + hashlib.sha256(token.encode()).hexdigest()[:20] + ".lock")
    with lock_file.open("a+b") as lock:
        lock.seek(0)
        lock.write(b"0")
        lock.flush()
        lock.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Ya hay un sondeo para este token") from exc
        offset_file = data_dir / "telegram-offset.json"
        offset = int(json.loads(offset_file.read_text())["offset"]) if offset_file.exists() else 0
        backoff = 1.0
        async with Bot(token) as bot:
            await bot.delete_webhook(drop_pending_updates=False)
            while True:
                try:
                    updates = await bot.get_updates(
                        offset=offset, timeout=30, allowed_updates=["message", "callback_query"]
                    )
                    for update in updates:
                        message = update.effective_message
                        user, chat = update.effective_user, update.effective_chat
                        if (
                            user
                            and chat
                            and message
                            and user.id in channel.users
                            and chat.id in channel.chats
                        ):
                            result = await channel.receive(
                                user.id,
                                chat.id,
                                message.text or "",
                                group=chat.type != "private",
                                confirmation=update.callback_query.data
                                if update.callback_query
                                else None,
                            )
                            if message.voice:
                                if (
                                    message.voice.duration.total_seconds()
                                    if isinstance(message.voice.duration, timedelta)
                                    else message.voice.duration
                                ) > 60 or (message.voice.file_size or 0) > 1_000_000:
                                    result = {
                                        "state": "DENIED",
                                        "text": "La nota supera 60 segundos o 1 MB. Envía una más corta.",
                                    }
                                elif not getattr(channel, "transcriber", None):
                                    result = {
                                        "state": "UNAVAILABLE",
                                        "text": "El reconocimiento de notas no está configurado. Usa texto.",
                                    }
                                else:
                                    try:
                                        file = await bot.get_file(message.voice.file_id)
                                        if (file.file_size or 0) > 1_000_000:
                                            raise ValueError("Archivo demasiado grande")
                                        raw = await file.download_as_bytearray()
                                        text = await channel.transcriber(bytes(raw))
                                        result = await channel.receive(
                                            user.id, chat.id, text, group=chat.type != "private"
                                        )
                                    except (ValueError, OSError, TimeoutError):
                                        result = {
                                            "state": "FAILED",
                                            "text": "No pude transcribir esa nota. Prueba con texto o una nota más corta.",
                                        }
                            if result:
                                markup = (
                                    InlineKeyboardMarkup(
                                        [
                                            [
                                                InlineKeyboardButton(
                                                    "Confirmar", callback_data=result["cmd_id"]
                                                )
                                            ]
                                        ]
                                    )
                                    if result.get("state") == "AWAITING_CONFIRMATION"
                                    else None
                                )
                                await bot.send_message(chat.id, result["text"], reply_markup=markup)
                            if update.callback_query:
                                await update.callback_query.answer()
                        offset = update.update_id + 1
                        temporary = offset_file.with_suffix(".tmp")
                        temporary.write_text(json.dumps({"offset": offset}))
                        temporary.replace(offset_file)
                    await deliver_due(bot, channel)
                    backoff = 1
                except RetryAfter as exc:
                    retry = (
                        exc.retry_after.total_seconds()
                        if isinstance(exc.retry_after, timedelta)
                        else exc.retry_after
                    )
                    await asyncio.sleep(min(float(retry), 60))
                except NetworkError:
                    await asyncio.sleep(min(backoff, 60) + secrets.randbelow(1000) / 1000)
                    backoff = min(backoff * 2, 60)
                except TelegramError:
                    channel.engine.store.audit(
                        "system", "telegram_direct", "channel.error", {"kind": "telegram"}
                    )
                    await asyncio.sleep(5)


async def run_configured(data_dir: Path, engine: Any = None, transcriber: Any = None) -> None:
    from heyraspi.core.rpc import CoreClient, RemoteEngine
    from heyraspi.memory.store import Store
    from heyraspi.secrets import Vault

    store = engine.store if engine is not None else Store(data_dir / "heyraspi.sqlite")
    token = Vault(store, data_dir).get("telegram.token") or os.getenv("HEYRASPI_TELEGRAM_TOKEN", "")
    if not token:
        raise ValueError("Configura el bot en Ajustes antes de activarlo")
    rows = store.rows(
        "SELECT c.external_id,p.id,p.role FROM channel_binding c JOIN person p ON p.id=c.person_id WHERE c.channel='telegram'"
    )
    users = {int(row["external_id"]): (row["id"], row["role"]) for row in rows}
    saved = store.rows("SELECT value FROM setting WHERE key='telegram.chats'")
    chats = set(json.loads(saved[0]["value"])) if saved else set()
    if not users or not chats:
        raise ValueError("Añade usuarios y chats permitidos antes de iniciar Telegram")
    if engine is None:
        active = json.loads((data_dir / "core.active.json").read_text())
        engine = RemoteEngine(
            store, CoreClient(active["endpoint"], (data_dir / "ipc.token").read_text().strip())
        )
    channel = TelegramChannel(engine, users, chats)
    channel.transcriber = transcriber
    await poll(channel, token, data_dir.parent / "telegram-locks")


async def deliver_due(bot: Any, channel: TelegramChannel) -> None:
    rows = channel.engine.store.rows(
        "SELECT * FROM scheduled WHERE state='fired' ORDER BY due_at_utc LIMIT 32"
    )
    for row in rows:
        if json.loads(row["payload"]).get("channel") != "telegram_direct":
            continue
        destinations = [
            user_id
            for user_id, (owner, _) in channel.users.items()
            if owner == row["owner"] and user_id in channel.chats
        ]
        if not destinations:
            continue
        await bot.send_message(destinations[0], "Tu temporizador ha terminado.")
        channel.engine.store.execute(
            "UPDATE scheduled SET state='notified' WHERE id=? AND state='fired'", (row["id"],)
        )
