"""Selección congelada y resultados individuales de un lote de luces."""

import asyncio
from typing import TYPE_CHECKING

from heyraspi.core.models import Identity, PolicyError, Proposal
from heyraspi.core.policy import authorize

if TYPE_CHECKING:
    from heyraspi.core.engine import Engine


def freeze(engine: "Engine", identity: Identity, args: dict) -> tuple[dict, int]:
    lights = {
        key: item for key, item in engine.gateway.entities.items() if item["class_"] == "light"
    }
    if "changes" in args:
        changes = []
        seen = set()
        for item in args["changes"]:
            key = item["entity_id"]
            if key not in lights or key in seen:
                raise PolicyError(
                    "Cada destino debe ser una luz registrada y aparecer solo una vez."
                )
            seen.add(key)
            change = {"entity_id": key, "action": item["action"]}
            if item["action"] == "set_brightness":
                if "brightness" not in lights[key]["capabilities"]:
                    raise PolicyError("Una luz del lote solo admite encendido y apagado")
                if "value" not in item:
                    raise PolicyError("Falta el brillo de una luz del lote")
                change["value"] = item["value"]
            changes.append(change)
        risk = max(1, *(int(lights[key].get("risk", 0)) for key in seen))
        if authorize(identity, risk) not in {"allow", "confirm"}:
            raise PolicyError("El lote incluye una luz no autorizada en este canal")
        return {"changes": changes, **({"ordered": True} if args.get("ordered") else {})}, risk
    selected = list(lights) if args["entity_ids"] == "all" else list(args["entity_ids"])
    if not selected:
        raise PolicyError("No hay luces registradas")
    if len(selected) > 64:
        raise PolicyError("El lote supera el límite de 64 luces")
    excluded = args.get("except_ids", [])
    if any(key not in lights for key in selected + excluded):
        raise PolicyError("El lote contiene una luz que no existe")
    selected = [key for key in selected if key not in excluded]
    if args["action"] == "set_brightness":
        if "value" not in args:
            raise PolicyError("Falta el brillo del lote")
        if any("brightness" not in lights[key]["capabilities"] for key in selected):
            raise PolicyError("Una luz del lote solo admite encendido y apagado")
    risk = max([1, *(int(lights[key].get("risk", 0)) for key in selected)])
    if authorize(identity, risk) not in {"allow", "confirm"}:
        raise PolicyError("El lote incluye una luz no autorizada en este canal")
    frozen = {**args, "entity_ids": selected, "except_ids": list(excluded)}
    return frozen, risk


def operations_for_batch(args: dict) -> list[dict]:
    """Expande un lote con destinos concretos como lo hace el ejecutor."""
    if "changes" in args:
        return args["changes"]
    exclusions = set(args.get("except_ids", []))
    return [
        {
            "entity_id": key,
            "action": args["action"],
            **({"value": args["value"]} if "value" in args else {}),
        }
        for key in args["entity_ids"]
        if key not in exclusions
    ]


async def apply(engine: "Engine", identity: Identity, args: dict, approved: bool) -> dict:
    operations = operations_for_batch(args)
    capacity = asyncio.Semaphore(4)

    async def send(operation):
        async with capacity:
            try:
                result = await engine.execute(
                    identity, Proposal("device.set_state", operation), approved=approved
                )
            except PolicyError as exc:
                result = {"state": "DENIED", "text": str(exc)}
            if result["state"] != "APPLIED":
                name = engine.gateway.entities.get(operation["entity_id"], {}).get(
                    "name", operation["entity_id"]
                )
                result = {**result, "text": f"{name}: {result.get('text', result['state'])}"}
            return {**operation, **result}

    if args.get("ordered"):
        results = [await send(operation) for operation in operations]
    else:
        results = await asyncio.gather(*(send(operation) for operation in operations))
    applied = sum(item["state"] == "APPLIED" for item in results)
    state = "APPLIED" if applied == len(results) else "PARTIAL" if applied else "FAILED"
    if not applied and any(item["state"] == "UNKNOWN" for item in results):
        state = "UNKNOWN"
    if len(results) > 3:
        verb = {"on": "encendidas", "off": "apagadas", "set_brightness": "ajustadas"}.get(
            args.get("action", "mixed"), "actualizadas"
        )
        summary = f"{applied} de {len(results)} luces {verb}."
        if applied < len(results):
            summary += " Revisa los equipos pendientes en Dispositivos."
    else:
        summary = " ".join(item.get("text", "") for item in results)
    return {
        "state": state,
        "results": results,
        "applied": applied,
        "total": len(results),
        "action": args.get("action", "mixed"),
        "changed_ids": [r["entity_id"] for r in results if r["state"] == "APPLIED"],
        "excluded_ids": args.get("except_ids", []),
        "text": summary
        + (
            " Sin modificar: "
            + ", ".join(engine.gateway.entities[key]["name"] for key in args.get("except_ids", []))
            + "."
            if args.get("except_ids")
            else ""
        ),
        "simulated": any(item.get("simulated", False) for item in results),
    }
