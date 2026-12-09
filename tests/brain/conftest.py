from datetime import UTC, datetime, timedelta

import pytest

from heyraspi.core.engine import Engine
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store


class Model:
    def __init__(self):
        self.calls = []
        self.answer = {"content": "Una explicación breve."}

    async def turn(self, messages, tools):
        self.calls.append((messages, tools))
        return self.answer


class Provider:
    def __init__(self):
        self.calls = []

    async def call(self, name, args, identity):
        self.calls.append((name, args))
        if name == "news.headlines":
            rows = [{"title": f"Título {n}", "url": f"https://example.org/{n}"} for n in range(4)]
            return {"results": rows, "sources": rows, "state": "APPLIED", "text": "Titulares"}
        if name == "weather.current":
            day = datetime.now(UTC).date()
            return {
                "state": "APPLIED",
                "text": f"{args.get('location')} {args['period']}",
                "forecast": {
                    **args,
                    "base_date": day.isoformat(),
                    "for_date": (
                        day + timedelta(days=int(args["period"] == "tomorrow"))
                    ).isoformat(),
                },
            }
        return {"state": "UNAVAILABLE", "text": "Sin conexión."}


@pytest.fixture
def house(tmp_path, monkeypatch):
    monkeypatch.setenv("HEYRASPI_BRAIN", "v2")
    db = Store(tmp_path / "test.sqlite")
    gateway = SimulatedGateway()
    for key, room in [("bed", "Dormitorio"), ("living", "Salón"), ("lab", "Taller")]:
        gateway.add_node(key, room, room)
    engine = Engine(db, gateway)
    engine.model = Model()
    engine.internet.calls = []
    provider = Provider()
    engine.internet.call = provider.call
    engine.internet.calls = provider.calls
    for who in ("ana", "bea"):
        db.execute("INSERT INTO person VALUES (?,?,'member',NULL,NULL,'2026')", (who, who))
    try:
        yield engine
    finally:
        db.close()
