"""Demostración del lenguaje natural con broker y nodo simulado reales."""

import asyncio
import json
import os
import platform
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
from manage import load_env

from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.gateway.runtime import BrokerRuntime
from heyraspi.llm.runtime import LlamaRuntime
from heyraspi.memory.store import Store


async def main():
    load_env()
    folder = ROOT / ".local/experience-demo"
    folder.mkdir(parents=True, exist_ok=True)
    store = Store(folder / "state.sqlite")
    broker = BrokerRuntime(ROOT, folder)
    llama = LlamaRuntime(
        Path(os.environ["HEYRASPI_LLM_SERVER"]), Path(os.environ["HEYRASPI_LLM_WEIGHTS"]), folder
    )
    results = []
    identity = Identity("voice_local", "voice_local", "voice")
    try:
        gateway = await broker.start()
        gateway.add_node("desk", "Escritorio", "Estudio")
        await broker.provision("desk")
        engine = Engine(store, gateway)
        engine.model = llama
        for phrase, expected, on in [
            ("Ilumina el estudio.", "APPLIED", True),
            ("Y ahora apágala.", "APPLIED", False),
            ("Deja el despacho a oscuras.", "APPLIED", False),
            ("No enciendas la luz del despacho.", "REPLY", False),
            ("Me gustaría tener algo de luz en el estudio.", "AWAITING_CONFIRMATION", False),
        ]:
            result = await engine.handle(identity, phrase)
            observed = gateway.entities["light.desk"]["state"]["on"]
            assert result["state"] == expected and observed is on, (phrase, result["state"])
            results.append({"phrase": phrase, "state": result["state"], "observed_on": observed})
            if result["state"] == "AWAITING_CONFIRMATION":
                final = await engine.confirm(identity, result["cmd_id"], True)
                assert final["state"] == "APPLIED" and final["device_state"]["on"] is True
        news = await engine.handle(identity, "Cuéntame los titulares")
        assert news["state"] == "APPLIED" and news["sources"]
        assert store.verify_audit()
        result = {
            "date": datetime.now().astimezone().isoformat(),
            "machine": platform.node(),
            "command": "python scripts/experience_smoke.py",
            "transport": "Mosquitto real y proceso Python simulado",
            "cases": results,
            "news_sources": len(news["sources"]),
            "audit_valid": True,
            "pi_verified": False,
        }
        (ROOT / "reports/experience.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps(result, ensure_ascii=False))
    finally:
        await llama.close()
        await broker.close()
        store.close()


if __name__ == "__main__":
    asyncio.run(main())
