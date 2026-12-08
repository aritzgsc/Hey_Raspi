"""Interpretación local y opcional de lecturas ya verificadas."""

import re

from heyraspi.brain.plan import Clarify, Node
from heyraspi.brain.slots import Context, bind
from heyraspi.core.router import action_text
from heyraspi.integrations.internet import PRIVATE_DATA


def inputs(engine, identity, text):
    raw = text.strip(" ¿?¡!.")
    plain = action_text(raw)
    compare = re.fullmatch(
        r"(?:compara|relaciona|contrasta) (.+?) (?:con|y(?: su impacto en)?) (.+)", plain
    )
    advice = re.fullmatch(
        r"(.+?) y (?:dime )?(?:que (?:me )?(?:recomiendas|aconsejas|deberia) .+)", plain
    )
    if not compare and not advice:
        return None
    match = compare or advice
    assert match
    nodes = []
    allowed = {
        "weather.current",
        "calendar.agenda",
        "news.headlines",
        "sensor.read",
        "device.read",
        "stocks.quote",
    }
    for index in range(1, len(match.groups()) + 1):
        clause = raw[match.start(index) : match.end(index)]
        task = bind(engine, identity, clause, Context(), False)
        if not task or task.tool not in allowed:
            raise Clarify("¿Qué datos quieres que consulte para poder compararlos?")
        if any(PRIVATE_DATA.search(str(v)) for v in task.args.values()):
            raise Clarify("Hay información personal en la consulta.", "DENIED")
        nodes.append(Node(task, clause))
    return nodes
