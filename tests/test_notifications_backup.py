import json
import subprocess
import sys
import time

import pytest

from heyraspi.channels.telegram import TelegramChannel, deliver_due
from heyraspi.core.engine import Engine
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store
from heyraspi.secrets import Vault


@pytest.mark.asyncio
async def test_timer_notification_only_goes_to_allowed_private_owner(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    engine = Engine(store, SimulatedGateway())
    store.execute(
        "INSERT INTO scheduled VALUES(?,?,?,?,?,?)",
        (
            "timer1",
            "alice",
            time.time() - 1,
            "Europe/Madrid",
            json.dumps({"channel": "telegram_direct"}),
            "fired",
        ),
    )

    class Bot:
        def __init__(self):
            self.messages = []

        async def send_message(self, chat_id, text):
            self.messages.append((chat_id, text))

    bot = Bot()
    channel = TelegramChannel(engine, {123: ("alice", "member")}, {456})
    await deliver_due(bot, channel)
    assert bot.messages == []
    channel.chats = {123}
    await deliver_due(bot, channel)
    await deliver_due(bot, channel)
    assert len(bot.messages) == 1 and bot.messages[0][0] == 123
    assert store.rows("SELECT state FROM scheduled")[0]["state"] == "notified"


def test_encrypted_backup_restores_auditable_database(tmp_path):
    store = Store(tmp_path / "heyraspi.sqlite")
    Vault(store, tmp_path)
    store.audit("alice", "web", "backup.test", {})
    store.close()
    output = tmp_path / "backup.enc"
    subprocess.run(
        [sys.executable, "scripts/backup.py", str(output), "--data", str(tmp_path)],
        check=True,
        capture_output=True,
    )
    assert not output.read_bytes().startswith(b"SQLite")
    subprocess.run(
        [sys.executable, "scripts/backup.py", str(output), "--restore", "--data", str(tmp_path)],
        check=True,
        capture_output=True,
    )
    restored = Store(tmp_path / "restored.sqlite")
    assert restored.verify_audit()
    assert len(restored.rows("SELECT seq FROM audit")) == 1
    restored.close()
