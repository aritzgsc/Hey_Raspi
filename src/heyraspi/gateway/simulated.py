import asyncio
from collections import OrderedDict
from typing import Any

from heyraspi.memory.store import now


def registered_simulators(store):
    return store.rows(
        """SELECT d.id,d.name,d.area,group_concat(e.class) AS kinds
           FROM device d JOIN entity e ON e.device_id=d.id
           LEFT JOIN simulated_replacement r ON r.entity_id=e.id
           WHERE d.adapter='simulated' AND d.revoked_at IS NULL AND r.entity_id IS NULL
           GROUP BY d.id"""
    )


class SimulatedGateway:
    """Estado de un simulador; nunca acredita una medida física."""

    def __init__(self):
        self.entities: dict[str, dict[str, Any]] = {}
        self.seen: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.fault = "none"
        self.latency = 0.01
        self.applied_count = 0

    @staticmethod
    def node_entities(node_id: str, name: str, area: str) -> dict[str, dict[str, Any]]:
        light: dict[str, Any] = dict(
            entity_id="light." + node_id,
            device_id=node_id,
            name="Luz del " + name.lower(),
            area=area,
            class_="light",
            capabilities=["on_off", "brightness"],
            availability="online",
            simulated=True,
            state={"on": False, "brightness": 0, "ts": now()},
        )
        sensor: dict[str, Any] = dict(
            entity_id="sensor." + node_id,
            device_id=node_id,
            name="Sensor de " + name.lower(),
            area=area,
            class_="sensor",
            capabilities=["temperature", "humidity"],
            availability="online",
            simulated=True,
            state={"temperature": 21.5, "humidity": 46.0, "ts": now()},
        )
        return {light["entity_id"]: light, sensor["entity_id"]: sensor}

    def add_node(
        self, node_id: str, name: str, area: str, *, kinds: set[str] | None = None
    ) -> None:
        self.entities.update(
            {
                key: entity
                for key, entity in self.node_entities(node_id, name, area).items()
                if kinds is None or entity["class_"] in kinds
            }
        )

    async def command(
        self, entity_id: str, action: str, value: int | None, cmd_id: str
    ) -> dict[str, Any]:
        if cmd_id in self.seen:
            return self.seen[cmd_id]
        entity = self.entities[entity_id]
        if action in {"on", "off", "get"} and value is not None:
            raise ValueError("Esta acción no admite brillo")
        if entity["availability"] != "online":
            raise ConnectionError("Nodo sin conexión")
        if self.fault == "timeout":
            await asyncio.sleep(60)
        await asyncio.sleep(self.latency)
        if self.fault == "reject":
            raise ValueError("El nodo ha rechazado la orden")
        if action not in {"on", "off", "set_brightness", "get"}:
            raise ValueError("Acción no admitida")
        if action != "get":
            if entity["class_"] != "light":
                raise ValueError("Entidad sin capacidad de luz")
            state = entity["state"]
            if action == "set_brightness":
                if value is None or not 0 <= value <= 100:
                    raise ValueError("Brillo fuera de rango")
                state.update(brightness=value, on=value > 0)
            else:
                state.update(on=action == "on", brightness=100 if action == "on" else 0)
            self.applied_count += 1
        entity["state"]["ts"] = now()
        result = {
            "cmd_id": cmd_id,
            "state": dict(entity["state"]),
            "result": "ok",
            "simulated": True,
        }
        self.seen[cmd_id] = result
        if len(self.seen) > 128:
            self.seen.popitem(last=False)
        return result
