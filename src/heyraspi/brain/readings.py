"""Lecturas del inventario sin órdenes al dispositivo."""

import math
from datetime import UTC, datetime


def age(snapshot: dict) -> float | None:
    try:
        stamp = datetime.fromisoformat(snapshot["ts"])
        return (datetime.now(UTC) - stamp).total_seconds()
    except (TypeError, ValueError, KeyError, OverflowError):
        return None


def valid_measure(field: str, value) -> bool:
    if type(value) not in (int, float) or not -100 <= value <= 150 or not math.isfinite(value):
        return False
    return field == "temperature" or 0 <= value <= 100


def read_device(entity: dict) -> dict:
    data = dict(entity.get("state") or {})
    simulated = bool(entity.get("simulated"))
    name = entity.get("plan_name") or entity["name"]
    meta = {"entity_id": entity["entity_id"], "area": entity.get("area"), "simulated": simulated}
    if not simulated and entity.get("availability") != "online":
        return {
            **meta,
            "state": "UNAVAILABLE",
            "error": "OFFLINE",
            "text": f"{name} está desconectado.",
        }
    if not simulated and not data:
        return {**meta, "state": "UNKNOWN", "text": f"Aún no he recibido el estado de {name}."}
    if entity.get("availability") != "online" or not data:
        return {**meta, "state": "UNAVAILABLE", "text": f"Sin dato. {name} no está disponible."}
    elapsed = age(data)
    if elapsed is None and simulated and "fixture_id" in entity and "ts" not in data:
        # El simulador del plano representa un valor local constante.
        elapsed = 0
    if entity["class_"] == "sensor":
        parts = []
        for field, unit in [("temperature", "grados"), ("humidity", "por ciento de humedad")]:
            if valid_measure(field, data.get(field)):
                parts.append(f"{data[field]} {unit}")
            else:
                data.pop(field, None)
        if not parts:
            return {**meta, "state": "UNKNOWN", "text": f"{name} no tiene medidas válidas."}
        detail = ", ".join(parts)
    else:
        if type(data.get("on")) is not bool:
            return {**meta, "state": "UNKNOWN", "text": f"No conozco el estado de {name}."}
        detail = "encendida" if data["on"] else "apagada"
        if (
            data["on"]
            and "brightness" in entity.get("capabilities", ["brightness"])
            and valid_measure("brightness", data.get("brightness"))
        ):
            detail += f" al {data['brightness']} por ciento"
    suffix = " Lectura simulada." if simulated else ""
    stale = (
        elapsed is None
        or elapsed < (0 if simulated else -5)
        or ((simulated or entity["class_"] == "sensor") and elapsed > 120)
    )
    if stale:
        suffix += " No puedo confirmar que esa lectura siga vigente."
    return {
        **meta,
        "state": "UNKNOWN" if stale else "APPLIED",
        "age_s": elapsed,
        "text": f"{name}, {detail}.{suffix}",
        "device_state": data,
    }
