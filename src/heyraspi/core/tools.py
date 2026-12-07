from typing import Any

from heyraspi.core.calculator import calculate_tool


def schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }

ENTITY = {"type": "string", "pattern": r"^[a-z_]+\.[a-z0-9_]+$", "maxLength": 80}

TOOLS: dict[str, dict[str, Any]] = {
    "system.greeting": {"risk": 0, "schema": schema({}, [])},
    "device.set_state": {
        "risk": 1,
        "schema": schema(
            {
                "entity_id": ENTITY,
                "action": {"enum": ["on", "off", "set_brightness"]},
                "value": {"type": "integer", "minimum": 0, "maximum": 100},
            },
            ["entity_id", "action"],
        ),
    },
    "device.read": {
        "risk": 0,
        "mutates": False,
        "description": "Consulta el estado de una luz sin cambiarla.",
        "schema": schema({"entity_id": ENTITY}, ["entity_id"]),
    },
    "sensor.read": {
        "risk": 0,
        "schema": schema({"entity_id": ENTITY}, ["entity_id"]),
    },
    "system.capabilities": {"risk": 0, "schema": schema({}, [])},
    "math.calculate": {
        "risk": 0,
        "description": "Calcular expresiones aritméticas exactas. Usar para sumas, restas, multiplicaciones, divisiones, porcentajes y paréntesis. No usar para consultas de datos externos.",
        "schema": schema(
            {"expression": {"type": "string", "minLength": 1, "maxLength": 120}},
            ["expression"],
        ),
        "handler": calculate_tool,
    },
}

DESCRIPTIONS = {
    "sensor.read": "Lee temperatura en °C y humedad en % de un sensor doméstico del inventario. Usa entity_id exacto del sensor de la estancia solicitada; no inventes IDs ni sustituyas por otro cuarto. Si falta o hay varios candidatos pide aclaración. Para condiciones sobre temperatura, lee primero y comprueba el resultado. No consulta el tiempo exterior.",
}
for _name, _description in DESCRIPTIONS.items():
    TOOLS[_name]["description"] = _description
