"""Selective semantic review for P3, not an alternative intent router.

P3 (or its existing recovery path) selects the tool. A complete, independently
bound request may bypass generative review; an unproved request may not. The
executor still validates permissions, schemas, risk and receipts in all cases.
"""

import json
import re
from decimal import Decimal, InvalidOperation

from jsonschema import Draft202012Validator

from heyraspi.brain.interpretation import explicit_level, parts, polite_request
from heyraspi.brain.numbers import duration
from heyraspi.brain.plan import JOIN, predicate
from heyraspi.core.decision import DIRECT_PATTERNS, MEDIA_ORDER, SENSOR_QUERY, _target
from heyraspi.core.home_orders import clean, fixture_order, light_order, resolve
from heyraspi.core.lights import operations_for_batch
from heyraspi.core.models import Proposal
from heyraspi.core.router import (
    PREFIX, action_text, calendar_request, remember_request, timer_prefix,
)
from heyraspi.core.shopping import product_key, shopping_order
from heyraspi.core.tools import TOOLS

WRITES = frozenset({
    "lights.set", "simulation.set", "timer.set", "timer.cancel",
    "shopping.add", "shopping.check", "memory.remember", "memory.forget",
    "media.play", "media.stop",
})

# This deliberately errs toward abstention. It is not a classifier, and these
# are not triggers for executing a tool: an exact parser and a selected tool
# are required in addition to this grammar guard.
UNSAFE = re.compile(
    r"\b(?:no|nunca|jamas|sin|si|cuando|aunque|excepto|salvo|menos|pero|o|"
    r"imagina|supongamos|simula|ejemplo|ojala|quizas|tal vez|hipotetic\w*|"
    r"en caso|a menos que|antes|despues|luego|manana|ayer|cada vez|siempre|"
    r"ademas|durante|a partir de|en vez de|en lugar de)\b"
)
QUOTES = re.compile(r'["«»“”‘’`;\n\r]')


def simple_write(text):
    raw = text.strip()
    plain = action_text(raw)
    if not plain or QUOTES.search(raw) or UNSAFE.search(plain):
        return False
    if "?" in raw or "¿" in raw:
        if not polite_request(plain):
            return False
    # Punctuation inside a command may delimit another sentence or task.
    if re.search(r"[!?]", raw.strip(" .¿?¡!")):
        return False
    if re.search(r"[.!?]\s+\S", raw.strip(" .¿?¡!")):
        return False
    return len(JOIN.split(raw)) == 1


def timer_duration(text):
    """Only a complete duration after an explicit timer request."""
    phrase = clean(text)
    if not simple_write(text):
        return None
    if prefix := timer_prefix(phrase):
        return duration(re.sub(r"^(?:de|para)\s+", "", phrase[prefix.end():].strip()))
    match = re.fullmatch(
        PREFIX + r"(?:avisame|avisa|avisar) (?:en|dentro de) (.+)", phrase
    )
    return duration(match[1]) if match else None


def _cancel(engine, identity, phrase):
    rows = engine.store.rows(
        "SELECT id,payload FROM scheduled WHERE owner=? AND state='pending' ORDER BY due_at_utc",
        (identity.person_id,),
    )
    match = re.fullmatch(
        PREFIX + r"(?:cancela|cancela(?:r)|elimina|deten|para|quita) "
        r"(?:el |mi )?(?:temporizador|cuenta atras) (?:de |del )(.+)", phrase
    )
    if match:
        seconds = duration(match[1])
        if not seconds:
            return None
        ids = [row["id"] for row in rows if json.loads(row["payload"]).get("seconds") == seconds]
    else:
        match = re.fullmatch(DIRECT_PATTERNS["timer.cancel"], phrase)
        if not match or not re.fullmatch(r"[a-f0-9]{8,32}", match["id"]):
            return None
        ids = [row["id"] for row in rows if row["id"] == match["id"]]
    return Proposal("timer.cancel", {"id": ids[0]}) if len(ids) == 1 else None


def _shopping(engine, text, tool):
    result = shopping_order(text)
    if result is None and tool == "shopping.check":
        # A complete mark-as-bought request is a product operation, not a
        # removal of arbitrary text from a list or a report of past activity.
        match = re.fullmatch(
            r"(?:marca|marcar)\s+(.+?)\s+como\s+comprad[oa]s?"
            r"(?:\s+(?:en|de)\s+la\s+lista\s+de\s+(?:la\s+)?compra)?",
            text.strip(" .¡!"), re.I,
        )
        if match:
            items = [item.strip() for item in re.split(r",|\s+y\s+", match[1], flags=re.I)]
            if 1 <= len(items) <= 12 and all(0 < len(item) <= 80 for item in items):
                result = Proposal(tool, {"items": items})
    if result is None or result.tool != tool or tool != "shopping.check":
        return result
    # Resolve an article against the actual shopping list, never a fuzzy match.
    # If both spellings exist, the literal name wins; absent products are no-ops.
    existing = {product_key(row["name"]): row["name"] for row in engine.store.rows(
        "SELECT key,name FROM shopping_item ORDER BY id"
    )}
    resolved = []
    for item in result.args["items"]:
        key = product_key(item)
        without_article = re.sub(r"^(?:el|la|los|las)\s+", "", key)
        name = existing.get(key) or existing.get(without_article)
        # Keep the words from the current request, as the existing literal
        # argument check in approve_plan requires. Capitalization is immaterial.
        if name is not None and product_key(name) != key:
            item = re.sub(r"^(?:el|la|los|las)\s+", "", item, flags=re.I)
        resolved.append(item)
    return Proposal(tool, {"items": resolved})


def _media(engine, phrase):
    if re.fullmatch(
        PREFIX + r"(?:pon(?:me)?|reproduce|quiero escuchar|me gustaria escuchar) "
        r"(?:(?:algo de |la )?musica|una cancion(?: cualquiera)?|algo|lo que quieras)", phrase
    ):
        return Proposal("media.play", {}) if engine.media.tracks() else None
    match = re.fullmatch(
        PREFIX + r"(?:pon(?:me)?|reproduce|quiero escuchar|me gustaria escuchar) "
        r"(?:la cancion |la pista |a )?(.+)", phrase
    )
    if not match:
        return None
    tail = match[1]
    tracks = engine.media.tracks()
    style_match = re.fullmatch(r"(?:algo de |musica de |musica |algo del estilo )(.+)", tail)
    if style_match:
        style = style_match[1]
        if any(action_text(tag) == style for track in tracks for tag in track.get("tags", [])):
            selected = engine.media.select(style=style)
            if selected and any(action_text(tag) == style for tag in selected.get("tags", [])):
                return Proposal("media.play", {"style": style})
    # Literal title or artist from the installed library; not a guess about a
    # mood, style, a partial title or a song that is not present.
    labels = [tail]
    if tail.startswith("musica de "):
        labels.append(tail.removeprefix("musica de "))
    for label in labels:
        names = [track for track in tracks if action_text(track.get("name", "")) == label]
        artists = [track for track in tracks if action_text(track.get("artist", "")) == label]
        if names and len(names) != 1:
            continue
        matches = names or artists
        if not matches:
            continue
        field = "name" if names else "artist"
        query = matches[0][field]
        # The real player's matcher can be broader than equality. Do not
        # authorize a different title/artist by a partial substring.
        from heyraspi.media import words
        query_words = " ".join(words(query))
        possible = [track for track in tracks if query_words and (
            query_words == track["id"] or query_words in " ".join(words(
                track.get("name", "") + " " + track.get("artist", "")
            ))
        )]
        if not possible or any(track["id"] not in {m["id"] for m in matches} for track in possible):
            continue
        selected = engine.media.select(query=query)
        if selected and selected["id"] in {m["id"] for m in matches}:
            return Proposal("media.play", {"query": query})
    return None


def literal_stock(text):
    raw = " ".join(text.strip(" .¿?¡!").split())
    match = re.fullmatch(
        r"(?:dime )?(?:cu[aá]nto cotiza|a cu[aá]nto cotiza|cotizaci[oó]n de|"
        r"cu[aá]nto vale una acci[oó]n de) ([A-Za-z][A-Za-z0-9.:-]{0,19})"
        r"(?: en bolsa)?(?: hoy| ahora)?", raw, re.I,
    )
    if not match:
        return None
    value = match[1]
    if value.casefold() in {"hoy", "ahora", "bolsa", "accion", "acciones", "esto", "eso"}:
        return None
    aliases = {"apple": "AAPL", "microsoft": "MSFT", "tesla": "TSLA", "nvidia": "NVDA"}
    symbol = aliases.get(value.casefold()) or (value if re.fullmatch(r"[A-Z][A-Z0-9.:-]{0,19}", value) else None)
    return Proposal("stocks.quote", {"symbol": symbol}) if symbol else None


def _read(engine, text, tool):
    """Small exact-read grammar for whole-plan proof; normal read routing is unchanged."""
    phrase = clean(text)
    if QUOTES.search(text) or len(JOIN.split(text)) != 1:
        return None
    if tool == "sensor.read":
        match = SENSOR_QUERY.fullmatch(phrase)
        key = _target(match["target"], "sensor", engine.gateway.entities) if match else None
        return Proposal(tool, {"entity_id": key}) if key else None
    if tool == "device.read":
        from heyraspi.brain.slots import LIGHT, STATUS
        match = re.fullmatch(r"(?:(?:dime|comprueba|mira) si )?" + STATUS + " (" + LIGHT + ")", phrase)
        if not match:
            match = re.fullmatch("(" + LIGHT + r") esta (?:encendida|apagada)", phrase)
        if match:
            items = {k: v for k, v in engine.gateway.entities.items() if v["class_"] == "light"}
            targets = resolve(match[1], items, "light", strict=True)
            return Proposal(tool, {"entity_id": targets[0]}) if len(targets) == 1 else None
    if tool == "calendar.agenda":
        return calendar_request(text)
    if tool == "math.calculate":
        from heyraspi.core.calculator import parse_math_request
        expression = parse_math_request(text)
        return Proposal(tool, {"expression": expression}) if expression else None
    if tool == "shopping.list":
        return shopping_order(text)
    if tool == "timer.list" and re.fullmatch(
        r"(?:(?:dime|muestrame|consulta|lista|ensename) )?(?:(?:mis|los) )?"
        r"(?:temporizadores|cuentas atras)(?: activos| pendientes| activas)?|"
        r"(?:que|cuantos) temporizadores (?:tengo|hay)(?: activos)?", phrase
    ):
        return Proposal(tool, {})
    if tool == "memory.list" and re.fullmatch(
        r"(?:que recuerdas de mi|mis recuerdos|(?:dime|muestrame|ensename|consulta|lista) "
        r"(?:mis|los) recuerdos(?: guardados)?|que recuerdos tienes(?: de mi)?)", phrase
    ):
        return Proposal(tool, {})
    if tool == "stocks.quote":
        return literal_stock(text)
    return None


def _derive(engine, identity, text, tool):
    if tool not in WRITES:
        return _read(engine, text, tool)
    if tool == "memory.remember":
        # The memory payload is data, so do not forbid words such as 'no' in it.
        # Still require one full, explicit storage request, not quoted or compound.
        if QUOTES.search(text) or len(JOIN.split(text)) != 1 or "?" in text:
            return None
        if re.search(r"[.!?]\s+\S", text.strip(" .¡!")):
            return None
        return remember_request(text)
    if not simple_write(text):
        return None
    phrase = clean(text)
    if tool in {"lights.set", "simulation.set"} and re.search(
        r"\b(?:mi|mis|nuestro|nuestra) (?:habitacion|dormitorio|cuarto|estudio|despacho)s?\b", phrase
    ):
        # Ownership is contextual, not a removable article. Keep the existing
        # reference/clarification path for these requests.
        return None
    if tool == "lights.set":
        # The existing strict resolver knows casa/piso. Normalize only an
        # explicit universal dwelling label, never a room or partial name.
        normalized = re.sub(
            r"\b(todas las luces|todas las lamparas) de (?:la vivienda|el hogar|el apartamento|el domicilio)$",
            r"\1 de la casa", phrase,
        )
        result = light_order(normalized if normalized != phrase else text,
                             engine.gateway.entities, strict=True)
        if result is None or result.tool != tool or "changes" in result.args:
            return None
        args = dict(result.args)
        if args.get("except_ids"):
            return None
        args.pop("except_ids", None)
        if not args.get("entity_ids"):
            return None
        if args["action"] == "set_brightness" and explicit_level(text) != args["value"]:
            return None
        return Proposal(tool, args)
    if tool == "simulation.set":
        result = fixture_order(text, engine.store, strict=True)
        if not result or result.tool != tool or result.args.get("kind") != "cover":
            return None
        if "%" in phrase or "por ciento" in phrase:
            if explicit_level(text) != result.args.get("value"):
                return None
        return result
    if tool == "timer.set":
        seconds = timer_duration(text)
        return Proposal(tool, {"seconds": seconds}) if seconds else None
    if tool == "timer.cancel":
        return _cancel(engine, identity, phrase)
    if tool in {"shopping.add", "shopping.check"}:
        return _shopping(engine, text, tool)
    if tool == "memory.forget":
        match = re.fullmatch(DIRECT_PATTERNS[tool], phrase)
        if match:
            key = int(match["id"])
            rows = engine.store.memories(identity.person_id)
            return Proposal(tool, {"id": key}) if any(row["id"] == key for row in rows) else None
    if tool == "media.play":
        return _media(engine, phrase)
    if tool == "media.stop" and (MEDIA_ORDER.fullmatch(phrase) or re.fullmatch(
        PREFIX + r"(?:corta|para|deten|pausa|quita|silencia) (?:la )?(?:musica|reproduccion|audio)"
        r"(?: un momento| ahora| por favor)?", phrase
    )):
        return Proposal(tool, {})
    return None


def candidate(engine, identity, text, tool):
    """Pure/read-only binding; never calls either neural model or executes a tool."""
    if tool not in TOOLS:
        return None
    try:
        result = _derive(engine, identity, text, tool)
        if result and result.tool == tool and Draft202012Validator(TOOLS[tool]["schema"]).is_valid(result.args):
            return result
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        # A missing/ambiguous local resource cannot produce a certificate.
        return None
    return None


def equivalent(expected, actual):
    if expected.tool != actual.tool or not Draft202012Validator(TOOLS[actual.tool]["schema"]).is_valid(actual.args):
        return False
    a, b = expected.args, actual.args
    if actual.tool == "lights.set":
        # Compare actual effects rather than optional empty exclusion fields.
        if not isinstance(b.get("entity_ids"), list) or "changes" in b:
            return False
        def effect(args):
            return sorted((op["entity_id"], op["action"], op.get("value")) for op in operations_for_batch(args))
        return (set(a.get("except_ids", [])) == set(b.get("except_ids", []))
                and effect(a) == effect(b) and bool(a.get("ordered")) == bool(b.get("ordered")))
    if actual.tool == "simulation.set":
        return ({**a, "fixtures": sorted(a["fixtures"])} == {**b, "fixtures": sorted(b["fixtures"])})
    if actual.tool in {"shopping.add", "shopping.check"}:
        return sorted(product_key(x) for x in a["items"]) == sorted(product_key(x) for x in b["items"])
    return a == b


def _check(engine, identity, text, node):
    expected = candidate(engine, identity, text, node.task.tool)
    if expected is None:
        return "unproved"
    return "matched" if equivalent(expected, node.task) else "mismatch"


def certify(engine, session, nodes):
    """Prove the entire current request, including every dependency.

    Return (matched|unproved|mismatch, reason). Never approve a partial plan.
    Unsupported language is not a negative decision: it still gets Qwen review.
    """
    selected = session.routing.get("resolved_tool")
    text = session.user_text
    if not nodes or selected not in {"plan", nodes[0].task.tool}:
        return "unproved", "no_selected_route"
    if len(nodes) == 1:
        if nodes[0].after or nodes[0].when:
            return "unproved", "conditional_or_dependency"
        result = _check(engine, session.identity, text, nodes[0])
        return result, "complete_single_request" if result == "matched" else "single_request_not_proved"
    if selected != "plan":
        return "unproved", "multiple_steps_without_plan"
    # Conditional language may be compiled directly only when the exact sensor,
    # comparison, threshold, write, and dependency are independently verified.
    plain = action_text(text)
    split = parts(plain)
    if split and split[0] and len(nodes) == 2:
        if QUOTES.search(text) or "?" in text or "¿" in text:
            return "unproved", "quoted_or_question_condition"
        bound = predicate(split[0], 0)
        if bound is None or nodes[0].task.tool != "sensor.read" or not nodes[1].writes:
            return "unproved", "condition_not_proved"
        query, condition = bound
        expected_sensor = candidate(engine, session.identity, query, "sensor.read")
        write = _check(engine, session.identity, split[1], nodes[1])
        if expected_sensor is None or write == "unproved":
            return "unproved", "condition_or_write_not_proved"
        if (not equivalent(expected_sensor, nodes[0].task) or write == "mismatch"
                or nodes[0].after or nodes[0].when or nodes[1].after != [0]
                or len(nodes[1].when) != 1):
            return "mismatch", "conditional_plan_mismatch"
        actual = nodes[1].when[0]
        try:
            same_threshold = Decimal(actual.threshold) == Decimal(condition.threshold)
        except (InvalidOperation, ValueError, TypeError):
            same_threshold = False
        if ((actual.source, actual.field, actual.op) != (condition.source, condition.field, condition.op)
                or not same_threshold):
            return "mismatch", "condition_mismatch"
        return "matched", "complete_conditional_plan"
    if re.search(r"\bsi\b", plain) or QUOTES.search(text):
        return "unproved", "complex_condition_or_quote"
    pieces = JOIN.split(text)
    clauses = [piece.strip(" ,;") for piece in pieces[::2]]
    if len(clauses) != len(nodes) or any(not clause for clause in clauses):
        return "unproved", "plan_coverage_not_proved"
    for i, (clause, node) in enumerate(zip(clauses, nodes)):
        result = _check(engine, session.identity, clause, node)
        if result != "matched":
            return result, "clause_not_proved"
        expected_after = {i - 1} if i and pieces[2 * i - 1] else set()
        for j, earlier in enumerate(nodes[:i]):
            if (node.writes or earlier.writes) and node.resources() & earlier.resources():
                expected_after.add(j)
        if node.when or set(node.after) != expected_after:
            return "mismatch", "plan_dependency_mismatch"
    return "matched", "complete_multi_step_plan"
