"""Qwen elige entre planes completos ligados a la petición por el núcleo."""

import asyncio
import re
import time
from dataclasses import replace

from heyraspi.brain.model_routing import select_laya
from heyraspi.brain.numbers import number
from heyraspi.brain.plan import Clarify, Node, compile_plan
from heyraspi.brain.runner import preflight
from heyraspi.core.router import action_text

JOIN_READS = re.compile(
    r"\s*[;,]\s*(?:(?P<marked>luego|despu[eé]s|a continuaci[oó]n)\s+)?|"
    r"\s+(?:(?P<sequence>y?\s*(?:luego|despu[eé]s|a continuaci[oó]n))\s+|(?:y(?: tambi[eé]n| adem[aá]s)?|adem[aá]s)\s+)",
    re.I,
)
COMPOUND = re.compile(
    r"[;]|\b(?:luego|despues|a continuacion|ademas)\b|\by (?:tambien |ademas )?(?:dime|lee|consulta|calcula|mira|comprueba|pon|enciende|apaga|repite)\b"
)
LOOP = re.compile(
    r"^repite\b|^(?:lee|mide|dime|consulta|comprueba|mira|apaga|enciende|cambia|pon|crea)\b"
    r".*(?:\bveces$|\bhasta que\b)"
)
LOOP_READS = {"sensor.read", "device.read"}
FLEXIBLE_READS = LOOP_READS | {"math.calculate", "timer.list", "shopping.list"}
GUARDED = re.compile(
    r'["«»“”]|\b(?:no|nunca|jamas|sin|si|cuando|salvo|excepto|hasta|imagina|supongamos|ejemplo|explica|recuerda|busca)\b'
)


def repeat_plan(text, binder):
    plain = action_text(text).strip(" ¿?¡!.")
    if GUARDED.search(text) or GUARDED.search(plain):
        raise Clarify("Solo puedo repetir una lectura inmediata un número fijo de veces.")
    if not plain.endswith(" veces"):
        raise Clarify("Indica cuántas lecturas inmediatas quieres, entre dos y ocho.")
    # Conserva los números que forman una cantidad o el nombre del dispositivo.
    prefix = plain[: -len(" veces")]
    candidates = []
    for boundary in re.finditer(r" ", prefix):
        count = number(prefix[boundary.end() :])
        if count is not None:
            candidates.append((prefix[: boundary.start()].removeprefix("repite "), count))
    for clause, count in candidates:
        try:
            nodes = compile_plan(clause, binder)
        except Clarify:
            continue
        if not nodes or any(node.task.tool not in LOOP_READS for node in nodes):
            continue
        if count != int(count) or not 2 <= count <= 8 or count * len(nodes) > 8:
            raise Clarify("Pide entre dos y ocho lecturas en total.")
        result: list[Node] = []
        for _ in range(int(count)):
            offset = len(result)
            previous = list(range(offset - len(nodes), offset)) if offset else []
            for node in nodes:
                result.append(replace(node, after=[*previous, *(i + offset for i in node.after)]))
        return result
    raise Clarify(
        "Para repetir necesito una lectura de sensor o de estado con un destino identificado."
    )


def extra_read_plan(text, binder):
    if GUARDED.search(text) or GUARDED.search(action_text(text)):
        return []
    parts = list(JOIN_READS.finditer(text))
    if not parts or len(parts) >= 8:
        return []
    nodes: list[Node] = []
    start = 0
    barrier: list[int] = []
    for separator in [*parts, None]:
        clause = text[start : separator.start() if separator else len(text)].strip()
        task = binder(clause, False)
        if not task or task.tool not in FLEXIBLE_READS:
            return []
        nodes.append(Node(task, clause, list(barrier)))
        if separator:
            if separator["marked"] or separator["sequence"]:
                barrier = list(range(len(nodes)))
            start = separator.end()
    return nodes


def show_plan(nodes):
    parts = []
    for i, node in enumerate(nodes, 1):
        clause = node.clause.strip(" .¿?¡!")
        order = (
            f" después del paso {', '.join(str(j + 1) for j in node.after)}" if node.after else ""
        )
        checks = "; ".join(
            f"paso {c.source + 1}: {c.field} {c.op} {c.threshold}" for c in node.when
        )
        condition = f" solo si {checks}" if checks else ""
        parts.append(f"{i}. {clause}{order}{condition}")
    return "; ".join(parts)


async def choose_plan(engine, session, text, preview, binder, progress):
    plain = action_text(text)
    repeating = LOOP.search(plain.strip(" ¿?¡!."))
    # Relatos y consultas que mencionan herramientas no son planes.
    if not repeating and len(preview) < 2 and not COMPOUND.search(plain):
        return None
    if not repeating and not preview and GUARDED.search(plain):
        return None

    model = getattr(engine.model, "select_meaning", None)
    if repeating:
        candidates = [repeat_plan(text, binder)]
    elif preview:
        if len(preview) < 2:
            return None
        candidates = [preview]
    else:
        try:
            extra = extra_read_plan(text, binder)
        except Clarify:
            return None
        if len(extra) < 2:
            return None
        candidates = [extra]

    if not model:
        raise Clarify("Necesito el modelo local para interpretar este plan.")
    for nodes in candidates:
        preflight(engine, session.identity, nodes)
    # Laya puede tratar lo directo y reconocer cuándo hay dependencias o un bucle.
    if engine.laya and engine.laya.installed:
        await select_laya(
            engine,
            session,
            text[:600],
            "¿Qué alcance tiene la petición?",
            {
                "local": "Una operación sencilla sobre un dispositivo o un servicio.",
                "delegate": "Varias tareas, una condición, una secuencia o lecturas repetidas.",
            },
        )

    choices = {f"plan{i}": show_plan(nodes) for i, nodes in enumerate(candidates, 1)}
    choices["abstain"] = (
        "La petición es una cita, no pide hacer esas tareas o solicita otros pasos."
    )
    session.selector = "Planificación Qwen"
    session.routing["route_selector"] = "qwen"
    session.routing["model_route"] = "complex_plan"
    if progress:
        await engine.agent.notify(session, "", [], progress, status="Estoy preparando las tareas.")
    started = time.monotonic()
    try:
        async with asyncio.timeout(18), engine.inference_lock:
            session.routing_turns += 1
            picked = await model(
                "Elige la descripción que coincide con las operaciones que pide la persona. "
                "Los pasos numerados se basan en sus propias palabras. "
                "Escoge la opción de abstención si las tareas, su alcance o su orden contradicen la petición.",
                text[:600],
                choices,
            )
    except (TimeoutError, OSError, ValueError, TypeError, KeyError):
        picked = None
    finally:
        session.timings["fallback_ms"] = (
            session.timings.get("fallback_ms", 0) + (time.monotonic() - started) * 1000
        )
    session.routing["planner_choice"] = picked if picked in choices else "invalid"
    for i, nodes in enumerate(candidates, 1):
        if picked == f"plan{i}":
            return nodes
    if picked == "abstain":
        # Cada candidato ya estaba ligado y validado antes de inferir. Una abstención
        # no crea operaciones nuevas ni cambia las condiciones validadas.
        session.routing["planner_fallback"] = "bound"
        return candidates[0]
    raise Clarify("No he podido vincular todas las tareas. ¿Puedes concretarlas?")
