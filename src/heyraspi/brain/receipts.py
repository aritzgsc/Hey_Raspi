"""Comprobaciones independientes de la redacción de cada herramienta."""

import re
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from heyraspi.brain.evidence import local_definition
from heyraspi.brain.plan import Node
from heyraspi.core.router import action_text


def second_person(text: str) -> str:
    for first, second in [
        ("mi", "Tu"),
        ("mis", "Tus"),
        ("me gusta", "Te gusta"),
        ("me gustan", "Te gustan"),
        ("me llamo", "Te llamas"),
        ("soy", "Eres"),
        ("tengo", "Tienes"),
        ("prefiero", "Prefieres"),
    ]:
        if text.lower().startswith(first + " "):
            return second + text[len(first) :]
    return f"Me dijiste «{text}»"


def interval(seconds: int) -> str:
    parts = []
    for divisor, name in [(3600, "hora"), (60, "minuto"), (1, "segundo")]:
        count, seconds = divmod(seconds, divisor)
        if count:
            parts.append(f"{count} {name}{'s' if count > 1 else ''}")
    return " y ".join(parts)


def forecast_matches(args: dict, result: dict) -> bool:
    from heyraspi.core.read_intent import WEEKDAYS

    scope = result.get("forecast") or {}
    period = args.get("period", "now")
    if period == "now" and args.get("daypart"):
        period = "today"
    if (
        scope.get("period") != period
        or scope.get("daypart") != args.get("daypart")
        or action_text(scope.get("location") or "") != action_text(args.get("location") or "")
    ):
        return False
    try:
        base = date.fromisoformat(scope["base_date"])
        observed = date.fromisoformat(scope["for_date"])
    except (KeyError, ValueError, TypeError):
        return False
    # El día civil del proveedor puede diferir en un día del UTC.
    if abs((datetime.now(UTC).date() - base).days) > 1:
        return False
    offset = {"now": 0, "today": 0, "tomorrow": 1, "day_after_tomorrow": 2}.get(period)
    if period in WEEKDAYS:
        offset = (WEEKDAYS.index(period) - base.weekday()) % 7
    return offset is not None and observed == base + timedelta(days=offset)


def check(node: Node, result: dict) -> dict:
    tool, args = node.task.tool, node.task.args

    def unknown():
        return {
            "state": "UNKNOWN",
            "cmd_id": result.get("cmd_id"),
            "text": "El resultado no confirma lo que has pedido.",
        }

    if result.get("name", tool) != tool or not result.get("state") or not result.get("text"):
        return unknown()
    if result["state"] != "APPLIED":
        return result
    if tool in {"sensor.read", "device.read"}:
        if result.get("entity_id") != args["entity_id"]:
            return unknown()
        fields = {"on"} if tool == "device.read" else set()
        phrase = action_text(node.clause)
        readings = {
            "device.read": {"brillo": "brightness"},
            "sensor.read": {
                "temperatura": "temperature",
                "grados": "temperature",
                "humedad": "humidity",
            },
        }[tool]
        fields.update(field for mention, field in readings.items() if mention in phrase)
        if fields - set(result.get("device_state", {})):
            return {
                **result,
                "state": "UNKNOWN",
                "text": "Falta la medida solicitada. " + result["text"],
            }
    elif tool == "weather.current" and not forecast_matches(args, result):
        return unknown()
    elif tool == "lights.set":
        changes = args.get("changes") or [
            {**args, "entity_id": key}
            for key in args["entity_ids"]
            if key not in args.get("except_ids", [])
        ]
        if result.get("no_effect") and not changes:
            return {**result, "state": "REPLY"}
        expected = {x["entity_id"] for x in changes}
        actual = {x["entity_id"]: x for x in result.get("results", [])}
        if expected != set(result.get("changed_ids", [])) or expected != actual.keys():
            return unknown()
        for change in changes:
            row = actual[change["entity_id"]]
            state = row.get("device_state", {})
            if row["state"] != "APPLIED" or row["action"] != change["action"]:
                return unknown()
            if change["action"] == "set_brightness":
                if state.get("brightness") != change["value"]:
                    return unknown()
            elif state.get("on") is not (change["action"] == "on"):
                return unknown()
        if result.get("simulated") and "simula" not in result["text"].lower():
            result["text"] += " Incluye simulación."
    elif tool == "timer.set":
        if not result.get("timer_id") or result.get("seconds") != args["seconds"]:
            return unknown()
        result["text"] = f"Temporizador de {interval(args['seconds'])} en marcha."
    elif tool == "timer.cancel":
        if result.get("timer_id") != args["id"]:
            return unknown()
    elif tool == "math.calculate":
        if result.get("expression") != args["expression"] or "value" not in result:
            return unknown()
        if re.search(r"€|\beur(?:os?)?\b", action_text(node.clause)):
            try:
                amount = Decimal(result["value"].replace(",", ".")).quantize(
                    Decimal(".01"), rounding=ROUND_HALF_UP
                )
                result["text"] = f"{amount:.2f}".replace(".", ",") + " euros."
            except InvalidOperation:
                result["text"] = f"{result['value']} euros."
    elif tool == "memory.list" and result.get("items"):
        result["text"] = (
            ". ".join(second_person(x["text"]).rstrip(".") for x in result["items"]) + "."
        )
    elif tool == "knowledge.search":
        rows = [row for row in result.get("results", []) if row.get("match_mode") == "all_terms"]
        if not rows:
            return {"state": "UNKNOWN", "text": "No encuentro ese dato en la documentación local."}
        row, passage = rows[0], rows[0]["excerpt"]
        if not re.search(
            r"\b(?:hey raspi|del proyecto|documentacion local)\b", action_text(node.clause)
        ):
            evidence = local_definition(rows, args["query"], node.clause)
            if not evidence:
                return unknown()
            row, passage = evidence
        result["text"] = f"En «{row['title']}» consta este fragmento. «{passage}»"
    elif tool == "news.headlines":
        count = args.get("count", 4)
        rows = []
        seen = set()
        for row in result.get("results", []):
            if (
                row.get("url")
                and row.get("title")
                and row["url"] not in seen
                and row["title"] not in seen
            ):
                seen.update([row["url"], row["title"]])
                rows.append(row)
        rows = rows[:count]
        if not rows:
            return unknown()
        result["results"] = rows
        result["sources"] = rows
        headline = "Estos son los titulares."
        if "count" in args and len(rows) < count:
            result["state"] = "PARTIAL"
            headline = f"Solo he encontrado {len(rows)} de los {count} titulares pedidos."
        result["text"] = (
            headline
            + "\n"
            + "\n".join(
                f"{n}. "
                + (row["publisher"] + ". " if row.get("publisher") else "")
                + f"«{row['title']}»"
                for n, row in enumerate(rows, 1)
            )
        )
    return result
