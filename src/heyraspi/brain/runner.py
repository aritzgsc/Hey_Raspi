"""Valida el plan completo y ejecuta sus niveles en orden estable."""

import asyncio
import time
from dataclasses import asdict

from heyraspi.brain.plan import Clarify, Node
from heyraspi.brain.receipts import check
from heyraspi.brain.slots import PRIVATE
from heyraspi.core.agent import Session, mutation_scope
from heyraspi.core.models import PolicyError
from heyraspi.core.router import action_text
from heyraspi.llm.protocol import envelope


def call_for(i: int, node: Node) -> dict:
    return {"id": f"n{i + 1}", "name": node.task.tool, "arguments": node.task.args}


def preflight(engine, identity, nodes: list[Node], *, allow_web=False):
    if not 1 <= len(nodes) <= 8:
        raise Clarify()
    for i, node in enumerate(nodes):
        task = node.task
        if any(j < 0 or j >= i for j in node.after) or any(
            c.source not in node.after for c in node.when
        ):
            raise Clarify()
        if task.tool in {"weather.current", "news.headlines", "web.search"}:
            value = (
                task.args.get("location") or task.args.get("topic") or task.args.get("query", "")
            )
            if PRIVATE.search(action_text(value)) or "@" in value:
                raise PolicyError(
                    "No envío datos personales ni referencias de casa a servicios públicos."
                )
            if task.tool == "weather.current" and value:
                places = {
                    action_text(e.get("area", "") or "") for e in engine.gateway.entities.values()
                }
                if action_text(value).removeprefix("el ").removeprefix("la ") in places:
                    raise Clarify("¿Quieres la lectura de casa o la previsión de una localidad?")
        if not allow_web and len(nodes) > 1 and task.tool == "web.search":
            raise Clarify("Pide por separado la investigación en Internet.")
        if task.tool == "calendar.agenda":
            from heyraspi.preferences import personal_preferences

            if (
                identity.role == "voice_local"
                or identity.channel == "voice"
                and not personal_preferences(engine.store, identity.person_id).calendar_voice
            ):
                raise PolicyError("La agenda requiere un canal personal habilitado.")
        _, _, _, _, decision = engine.validate_call(identity, task, 2 if node.confirm else None)
        if decision == "confirm" and len(nodes) > 1:
            raise Clarify(
                "Una acción requiere confirmación. Pídela por separado. No he iniciado el plan."
            )
        partial = Session(identity, "", [], [], {}, user_text=node.clause, route="decision")
        if engine.brain_mode != "laya" and (
            refused := mutation_scope(partial, call_for(i, node), engine.gateway.entities)
        ):
            raise PolicyError(refused)


def skip(node: Node, results: dict[int, dict]) -> dict | None:
    if node.when:
        tested = [cond.evaluate(results[cond.source]) for cond in node.when]
        if None in tested:
            return {
                "state": "SKIPPED_UNVERIFIED",
                "text": "No puedo verificar la condición con una lectura reciente. He omitido la acción.",
            }
        if False in tested:
            return {
                "state": "SKIPPED_FALSE",
                "text": "No se cumple la condición. No he realizado la acción.",
            }
    if any(results[j]["state"] != "APPLIED" for j in node.after):
        return {
            "state": "SKIPPED_UNVERIFIED",
            "text": "He omitido el paso que dependía del anterior.",
        }
    return None


async def run_plan(brain, session: Session, nodes: list[Node], progress, *, research=None):
    engine = brain.engine
    agent = engine.agent
    preflight(engine, session.identity, nodes, allow_web=research is not None)
    if any(n.writes for n in nodes):
        brain.claim_mutation(session)
    results: dict[int, dict] = {}
    elapsed: dict[str, float] = {}
    deadline = time.monotonic() + 60

    async def execute(i):
        node = nodes[i]
        call = call_for(i, node)
        started = time.monotonic()
        try:
            research_node = research is not None and node.task.tool == "web.search"
            limit = 45 if research_node else 18
            async with asyncio.timeout(max(0, min(limit, deadline - started))), brain.capacity:
                if node.writes:
                    async with brain.lock_resources(node):
                        blocked = skip(node, results)
                        if blocked:
                            return blocked
                        for condition in node.when:
                            receipt = results[condition.source]
                            sensor = engine.gateway.entities.get(receipt["entity_id"], {})
                            invalid = (
                                sensor.get("availability") != "online"
                                or sensor.get("state", {}).get(condition.field)
                                != receipt["device_state"][condition.field]
                            )
                            physical = node.task.tool == "lights.set" and any(
                                not engine.gateway.entities.get(k, {}).get("simulated")
                                for k in node.resources()
                            )
                            if invalid or physical and receipt.get("simulated"):
                                return {
                                    "state": "SKIPPED_UNVERIFIED",
                                    "text": "No hay una lectura válida para este destino. He omitido la acción.",
                                }
                        result = await engine.execute(
                            session.identity, node.task, risk=2 if node.confirm else None
                        )
                elif research_node:
                    result = await research(node)
                else:
                    result = await engine.execute(session.identity, node.task)
            if result["state"] == "AWAITING_CONFIRMATION" and len(nodes) > 1:
                await engine._confirm(session.identity, result["cmd_id"], False)
                return {
                    "state": "DENIED",
                    "text": "El riesgo ha cambiado. Pide esta acción por separado.",
                }
            return check(node, result)
        except PolicyError as exc:
            return {"state": "DENIED", "text": str(exc)}
        except (OSError, TimeoutError, ValueError, KeyError, TypeError, RuntimeError):
            return {"state": "UNKNOWN", "text": "No he podido confirmar el resultado de este paso."}
        finally:
            elapsed[call["id"]] = round((time.monotonic() - started) * 1000, 2)

    while len(results) < len(nodes):
        ready = [
            i
            for i, node in enumerate(nodes)
            if i not in results and all(j in results for j in node.after)
        ]
        work = []
        for i in ready:
            if blocked := skip(nodes[i], results):
                results[i] = blocked
            elif time.monotonic() >= deadline:
                results[i] = {"state": "SKIPPED_UNVERIFIED", "text": "Se agotó el plazo del plan."}
            else:
                work.append(i)
        if not work:
            continue
        calls = [call_for(i, nodes[i]) for i in work]
        await agent.notify(
            session,
            "",
            calls,
            progress
            if len(nodes) > 1
            or calls[0]["name"]
            in {"news.headlines", "weather.current", "web.search", "calendar.agenda"}
            else None,
        )
        async with asyncio.TaskGroup() as group:
            tasks = {i: group.create_task(execute(i)) for i in work}
        for i in work:
            result = results[i] = tasks[i].result()
            if result["state"].startswith("SKIPPED"):
                continue
            call = call_for(i, nodes[i])
            session.steps.append(envelope(session.request_id, "", [call]))
            if result["state"] == "AWAITING_CONFIRMATION":
                if len(agent.pending) >= 32:
                    await engine._confirm(session.identity, result["cmd_id"], False)
                    return agent.result(
                        session, "Hay demasiadas confirmaciones pendientes.", "BUSY"
                    )
                session.waiting = call
                agent.pending[result["cmd_id"]] = session
                return agent.result(
                    session,
                    result["text"],
                    result["state"],
                    cmd_id=result["cmd_id"],
                    pending_action=result.get("pending_action"),
                )
            agent.record(session, call, result)
            await agent.announce(session, call, result, progress)
    states = [results[i]["state"] for i in range(len(nodes))]
    unmet = [
        f"n{i + 1}" for i, s in enumerate(states) if s not in {"APPLIED", "SKIPPED_FALSE", "REPLY"}
    ]
    if not unmet:
        state = "REPLY" if "SKIPPED_FALSE" in states or "REPLY" in states else "APPLIED"
    elif "APPLIED" in states or "PARTIAL" in states:
        state = "PARTIAL"
    else:
        state = states[0] if not states[0].startswith("SKIPPED") else "UNKNOWN"
    plan = [
        {
            **call_for(i, n),
            "after": [f"n{j + 1}" for j in n.after],
            "when": [{**asdict(c), "source": f"n{c.source + 1}"} for c in n.when],
            "state": states[i],
        }
        for i, n in enumerate(nodes)
    ]
    answer = " ".join(results[i]["text"] for i in range(len(nodes)))
    if (
        len(nodes) == 1
        and nodes[0].task.tool == "math.calculate"
        and engine.brain_mode != "laya"
        and "total" in action_text(session.user_text)
        and state == "APPLIED"
    ):
        answer = "Sumando el porcentaje a la cantidad inicial, " + answer[0].lower() + answer[1:]
    final = agent.result(
        session,
        answer,
        state,
        plan=plan,
        verification={"status": state if unmet else "SATISFIED", "unmet": unmet},
    )
    if len(nodes) == 1:
        only = results[0]
        if len(only.get("results", [])) == 1 and nodes[0].task.tool == "lights.set":
            only = only["results"][0]
        for field in ("cmd_id", "device_state", "observed_state", "error"):
            if field in only:
                final[field] = only[field]
    final["timings_ms"]["tools"] = elapsed
    return final
