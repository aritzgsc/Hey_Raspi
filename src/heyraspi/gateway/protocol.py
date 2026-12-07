"""Límites del contrato de nodos MQTT. Se conserva el campo ts del contrato original."""

from datetime import UTC, datetime
from typing import Any, TypeGuard

COMMAND_MAX_AGE_S = 15


def timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not 10 <= len(value) <= 40:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo is not None else None
    except ValueError:
        return None


def fresh(value: Any, max_age: float) -> bool:
    parsed = timestamp(value)
    return parsed is not None and -5 <= (datetime.now(UTC) - parsed).total_seconds() <= max_age


def valid_state(
    data: Any, kind: str, *, require_timestamp: bool = True, simulated: bool = True
) -> TypeGuard[dict[str, Any]]:
    if not isinstance(data, dict):
        return False
    if (require_timestamp or "ts" in data) and timestamp(data.get("ts")) is None:
        return False
    if kind == "light":
        return (
            set(data) <= {"on", "brightness", "ts"}
            and type(data.get("on")) is bool
            and type(data.get("brightness")) is int
            and 0 <= data["brightness"] <= 100
            and data["on"] is (data["brightness"] > 0)
        )
    if kind == "sensor":
        temp, humidity = data.get("temperature"), data.get("humidity")
        return (
            set(data) <= {"temperature", "humidity", "ts", "simulated"}
            and data.get("simulated", False) is simulated
            and isinstance(temp, (int, float))
            and not isinstance(temp, bool)
            and -60 <= temp <= 100
            and isinstance(humidity, (int, float))
            and not isinstance(humidity, bool)
            and 0 <= humidity <= 100
        )
    return False
