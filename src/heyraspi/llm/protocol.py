"""Contrato común de las decisiones nativas y del sobre público del agente."""

import json
import re
from typing import Any

PROTOCOL = "raspi.agent.v1"
MAX_CALLS = 8


def envelope(request_id: str, out: str = "", tools: list | None = None) -> dict[str, Any]:
    return {"protocol": PROTOCOL, "request_id": request_id, "out": out, "tools": tools or []}


def visible_answer(out: str, names: dict[str, str]) -> str:
    # Algunas plantillas devuelven la función final en content; nunca se ejecuta texto.
    rendered = re.fullmatch(r'([A-Za-z0-9_]+)\{out:<\|"\|>(.*?)<\|"\|>\}', out, re.DOTALL)
    if rendered:
        if names.get(rendered[1]) != "agent.respond":
            raise ValueError("La respuesta final no está expuesta")
        out = rendered[2].strip()
    else:
        wrapped = re.fullmatch(r"([A-Za-z0-9_]+)(\{.*\})", out, re.DOTALL)
        if wrapped:
            if names.get(wrapped[1]) != "agent.respond":
                raise ValueError("El texto no es una respuesta final autorizada")
            # Solo se normaliza la clave literal out; los argumentos físicos nunca se leen de texto.
            body = re.sub(r"^\{\s*out\s*:", '{"out":', wrapped[2], count=1)
            payload = json.loads(body)
            if (
                not isinstance(payload, dict)
                or set(payload) != {"out"}
                or not isinstance(payload["out"], str)
            ):
                raise ValueError("La respuesta final debe contener únicamente out")
            out = payload["out"].strip()
    if "<|" in out or re.match(r"[A-Za-z0-9_]+__\w+\s*\{", out):
        raise ValueError("La respuesta contiene protocolo interno sin resolver")
    return out


def parse_decision(message: dict, names: dict[str, str]) -> tuple[str, list[dict]]:
    """Valida la decisión completa antes de permitir ningún efecto."""
    if not isinstance(message, dict) or message.get("role", "assistant") != "assistant":
        raise ValueError("La decisión no es un mensaje del asistente")
    raw = message.get("content") or ""
    if not isinstance(raw, str) or len(raw) > 8000:
        raise ValueError("Respuesta demasiado grande")
    out = raw.strip()
    if out.startswith("{"):
        data = json.loads(out)
        if not isinstance(data, dict) or set(data) != {"out"} or not isinstance(data["out"], str):
            raise ValueError("El mensaje debe contener únicamente out")
        out = data["out"].strip()
    out = visible_answer(out, names)
    if len(out) > 2000:
        raise ValueError("Respuesta demasiado larga")
    calls = message.get("tool_calls") or []
    if not isinstance(calls, list) or len(calls) > MAX_CALLS:
        raise ValueError("Demasiadas llamadas")
    parsed, ids = [], set()
    for call in calls:
        if not isinstance(call, dict) or call.get("type", "function") != "function":
            raise ValueError("Llamada no válida")
        call_id, function = call.get("id"), call.get("function")
        if not isinstance(call_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", call_id):
            raise ValueError("Identificador de llamada no válido")
        if call_id in ids or not isinstance(function, dict):
            raise ValueError("Identificador duplicado")
        ids.add(call_id)
        name, arguments = function.get("name"), function.get("arguments")
        if not isinstance(name, str) or name not in names:
            raise ValueError("Herramienta no expuesta")
        if isinstance(arguments, str):
            if len(arguments) > 8000:
                raise ValueError("Argumentos demasiado grandes")
            arguments = json.loads(arguments)
        if not isinstance(arguments, dict):
            raise ValueError("Los argumentos deben ser un objeto JSON")
        if names[name] == "agent.respond":
            if (
                len(calls) != 1
                or set(arguments) != {"out"}
                or not isinstance(arguments["out"], str)
            ):
                raise ValueError("La respuesta final debe ir sola y contener out")
            final = arguments["out"].strip()
            if out and final in out:
                pass
            elif out and out not in final:
                out = out + "\n" + final
            else:
                out = final
            if not 1 <= len(out) <= 2000:
                raise ValueError("Respuesta final vacía o demasiado larga")
        else:
            parsed.append({"id": call_id, "name": names[name], "arguments": arguments})
    if not out and not parsed:
        raise ValueError("Decisión vacía")
    return visible_answer(out, names), parsed
