"""Órdenes habladas cuyos destinos se pueden verificar íntegramente en el inventario."""

import re

from heyraspi.core.models import Proposal
from heyraspi.core.router import (
    DARK,
    HYPOTHETICAL,
    NEGATED,
    PERCENT,
    PREFIX,
    action_text,
    spoken_int,
)

VERB = (
    r"encien(?:de|das)|encender|prend(?:e|er)|apag(?:a|ar|ues)|ilumin(?:a|ar)|"
    r"pon(?:er|gas)?|ajusta(?:r)?|deja(?:r)?|sube|baja|abre|cierra|pausa|reproduce"
)
ORDER = re.compile(PREFIX + rf"(?P<verb>{VERB})\b\s+(?P<target>.+)")
NEXT_ACTION = re.compile(rf"(?:,\s*(?:y\s+)?|\s+y\s+)(?:(?:luego|despues)\s+)?(?=(?:{VERB})\b)")
LIGHT_WORD = re.compile(r"\b(?:luz|luces|lamparas?|iluminacion)\b")
KINDS = {
    "light": r"luz|luces|lamparas?|iluminacion",
    "cover": r"persianas?",
    "tv": r"teles?|televisor(?:es)?|television(?:es)?",
    "speaker": r"altavo(?:z|ces)",
}
ALIAS = {"dormitorio": "habitacion", "cuarto": "habitacion", "despacho": "estudio"}
FILLER = {"el", "la", "los", "las", "de", "del", "en", "mi", "mis", "un", "una", "todas", "todos"}
HOUSE = {"", "casa", "piso", "toda casa", "todo piso", "todo hogar"}


def clean(text):
    phrase = re.sub(r"^(?:(?:oye|hey|ey)[, ]+)?raspi[, ]+", "", action_text(text))
    phrase = re.sub(r"^por favor[, ]+", "", phrase)
    phrase = re.sub(r"^quiero (?=(?:encender|apagar|iluminar)\b)", "", phrase)
    phrase = re.sub(r"^(enciende|apaga|prende)me\b", r"\1", phrase)
    return re.sub(r",?\s+(?:a la vez|al mismo tiempo|simultaneamente)$", "", phrase)


def incomplete_device_phrase(text):
    """Devuelve el destino oído si falta el verbo o se parece a uno mal transcrito."""
    from difflib import get_close_matches

    phrase = clean(text)
    match = re.fullmatch(
        r"(?:(?P<head>[a-z]+) )?(?P<target>(?:(?:todas|todos) )?(?:(?:la|las|el|los) )?(?:luz|luces|lamparas?|"
        r"persianas?|tele|televisor|television|altavoz)\b(?: [\w %]+)?)",
        phrase,
    )
    if (
        not match
        or ORDER.fullmatch(phrase)
        or NEXT_ACTION.search(phrase)
        or NEGATED.search(phrase)
        or HYPOTHETICAL.search(phrase)
    ):
        return None
    head = match["head"] or ""
    if head in {"", "el", "la", "las", "los", "a", "con", "para"} or get_close_matches(
        head,
        [
            "enciende",
            "apaga",
            "prende",
            "ilumina",
            "baja",
            "sube",
            "cierra",
            "abre",
            "ajusta",
            "pausa",
        ],
        n=1,
        cutoff=0.73,
    ):
        return match["target"]
    return None


def tokens(text, kind):
    text = re.sub(r"\b(?:papa y mama|mama y papa)\b", "padres", action_text(text))
    text = re.sub(r"^(?:(?:el|la|las|los|todas|todos|una)\s+)*(?:" + KINDS[kind] + r")\b", "", text)
    return tuple(ALIAS.get(w, w) for w in text.split() if w not in FILLER)


def resolve(label, items, kind, *, plural=False, strict=False):
    """Preferir una estancia en plural y el nombre completo del equipo en singular."""
    words = tokens(label, kind)
    if not words:
        return list(items) if len(items) == 1 else []
    exact, rooms, qualified, partial = [], [], [], []
    for key, item in items.items():
        room = tokens(item.get("area") or "", kind)
        names = [tokens(n, kind) for n in (item.get("name"), item.get("plan_name")) if n]
        if words in names:
            exact.append(key)
        if words == room:
            rooms.append(key)
        if any(set(words) == set(name + room) for name in names):
            qualified.append(key)
        if any(set(words) <= set(name + room) and set(words) & set(name) for name in names):
            partial.append(key)
    return (rooms if plural else exact) or exact or rooms or qualified or ([] if strict else partial)


def clarify(label, items, keys=()):
    choices = ", ".join(
        dict.fromkeys(items[k].get("plan_name") or items[k]["name"] for k in keys[:4])
    )
    noun = "luz" if all(e["class_"] == "light" for e in items.values()) else "equipo"
    message = f"¿Qué {noun} quieres controlar con «{label}»?"
    return Proposal(
        "assistant.clarify",
        {
            "text": message
            + (" Puedes decir: " + choices + "." if choices else " Dime su nombre o estancia.")
        },
    )


def select(label, items, kind, *, strict=False):
    plural = bool(
        re.match(r"(?:todas?\b|todos?\b|las\b|los\b|luces\b|lamparas\b|persianas\b)", label)
    )
    if (
        re.match(r"^(?:todas|todos)\b", label)
        and " ".join(tokens(label, kind)) in HOUSE
        or label in {"las luces", "las persianas", "los televisores", "los altavoces"}
    ):
        return list(items) or clarify(label, items)
    keys = resolve(label, items, kind, plural=plural, strict=strict)
    if keys and (len(keys) == 1 or plural):
        return keys
    # Intentar el nombre entero antes de interpretar la conjunción como una lista.
    for join in re.finditer(r"\s+y\s+", label):
        left = resolve(label[: join.start()], items, kind, plural=plural, strict=strict)
        if left and (len(left) == 1 or plural):
            right = select(label[join.end() :], items, kind, strict=strict)
            if isinstance(right, list):
                return list(dict.fromkeys(left + right))
    return clarify(label, items, keys)


def similar_name(label, items):
    from difflib import SequenceMatcher

    heard = tokens(label, "light")
    matches = set()
    for key, item in items.items():
        for name in (item.get("plan_name"), item["name"]):
            if not name:
                continue
            words = tokens(name, "light")
            if len(words) != len(heard):
                continue
            differences = [(a, b) for a, b in zip(heard, words, strict=True) if a != b]
            if len(differences) != 1:
                continue
            a, b = differences[0]
            if min(len(a), len(b)) >= 4 and a.isalpha() and b.isalpha():
                common = sum(
                    block.size for block in SequenceMatcher(None, a, b).get_matching_blocks()
                )
                if max(len(a), len(b)) - common == 1:
                    matches.add(key)
    return matches.pop() if len(matches) == 1 else None


def light_order(text, entities, *, spoken=False, strict=False):
    phrase = clean(text)
    command = ORDER.fullmatch(phrase)
    if not command or not (
        LIGHT_WORD.search(phrase)
        or re.search(r"\b(?:la|las) del?\b", phrase)
        or re.search(r"\b(?:ilumina|a oscuras)\b", phrase)
    ):
        return None
    if (
        NEGATED.search(phrase)
        or HYPOTHETICAL.search(phrase)
        or re.search(r"\b(?:pero|o)\b", phrase)
    ):
        return None
    if re.search(
        r"\by (?:dime|busca|consulta|lee|recuerda|muestra\w*|avisa\w*|programa\w*)\b", phrase
    ):
        return None
    items = {k: e for k, e in entities.items() if e["class_"] == "light"}
    changes: dict[str, dict[str, str | int]] = {}
    excluded = []
    clauses = NEXT_ACTION.split(phrase)
    for clause in clauses:
        match = ORDER.fullmatch(clause.strip())
        if not match:
            return None
        verb, label = match.group("verb", "target")
        if verb.startswith(("enc", "prend", "ilumin")):
            action = "on"
        elif verb.startswith("apag"):
            action = "off"
        elif verb.startswith(("pon", "ajusta", "sube", "baja", "deja")):
            action = None
        else:
            return None
        if re.match(r"^(?:el|la|las|los)?\s*(?:tele|televisor|persiana|altavoz)\b", label):
            return None
        split = re.split(r"\s+(?:excepto|menos|salvo)\s+", label, maxsplit=1)
        label = split[0]
        amount = PERCENT.search(label)
        value = None
        if amount and amount.end() == len(label):
            value = spoken_int(amount[1])
            if action == "off" or not 0 <= value <= 100:
                return clarify(label, items)
            action = "set_brightness"
            label = re.sub(r"\s+(?:al?|en)$", "", label[: amount.start()].rstrip())
        elif not action:
            state = re.search(r"\s+(a oscuras|apagad[oa]s?|encendid[oa]s?|iluminad[oa]s?)$", label)
            if not state:
                return None
            action = "off" if DARK.fullmatch(state[1]) else "on"
            label = label[: state.start()]
        targets = select(label, items, "light", strict=strict)
        if isinstance(targets, Proposal):
            if (
                spoken
                and len(clauses) == len(split) == 1
                and not resolve(label, items, "light")
                and not re.search(r"\b(?:todas|las|luces|lamparas)\b", label)
                and (near := similar_name(label, items))
            ):
                return Proposal(
                    "assistant.confirm_light",
                    {
                        "entity_ids": [near],
                        "except_ids": [],
                        "action": action,
                        **({"value": value} if value is not None else {}),
                    },
                )
            return targets
        if len(split) == 2:
            keep = select(split[1], items, "light", strict=strict)
            if isinstance(keep, Proposal):
                return keep
            if len(clauses) != 1:
                return clarify(phrase, items)
            excluded = keep
        for key in targets:
            op: dict[str, str | int] = {"entity_id": key, "action": action}
            if value is not None:
                op["value"] = value
            if key in changes and changes[key] != op:
                return clarify(label, items, [key])
            changes[key] = op
    if len(clauses) == 1:
        op = next(iter(changes.values()))
        return Proposal(
            "lights.set",
            {
                "entity_ids": list(changes),
                "except_ids": excluded,
                **{k: v for k, v in op.items() if k != "entity_id"},
            },
        )
    return Proposal(
        "lights.set",
        {
            "changes": list(changes.values()),
            **({"ordered": True} if re.search(r"\b(?:luego|despues)\b", phrase) else {}),
        },
    )


def fixture_order(text, store, *, strict=False):
    from heyraspi.gateway.plan_simulation import active
    from heyraspi.preferences import load_plan

    phrase = clean(text)
    match = ORDER.fullmatch(phrase)
    if not match or NEGATED.search(phrase) or HYPOTHETICAL.search(phrase):
        return None
    verb, label = match.group("verb", "target")
    kind = next(
        (
            k
            for k in ("cover", "tv", "speaker")
            if re.match(
                r"^(?:(?:todos|todas|el|la|los|las|mi|mis)\s+)*(?:" + KINDS[k] + r")\b", label
            )
        ),
        None,
    )
    if kind is None:
        return None
    amount = PERCENT.search(label)
    value = None
    if amount and amount.end() == len(label):
        value = spoken_int(amount[1])
        if value > 100:
            return Proposal(
                "assistant.clarify", {"text": "Indica un porcentaje entre cero y cien."}
            )
        label = re.sub(r"\s+(?:al?|en)$", "", label[: amount.start()].rstrip())
    if kind == "cover" and verb in {"abre", "sube", "cierra", "baja", "pon", "ajusta"}:
        action = "position"
        if value is None:
            if verb in {"pon", "ajusta"}:
                return Proposal(
                    "assistant.clarify", {"text": "¿Qué porcentaje de apertura quieres?"}
                )
            value = 100 if verb in {"abre", "sube"} else 0
    elif (
        kind in {"speaker", "tv"}
        and value is not None
        and verb in {"pon", "ajusta", "sube", "baja"}
    ):
        action = "volume"
    elif kind == "tv" and value is None and verb.startswith(("enc", "prend", "apag")):
        action = "off" if verb.startswith("apag") else "on"
    elif (
        kind == "speaker" and value is None and verb in {"reproduce", "pausa", "enciende", "apaga"}
    ):
        action = "play" if verb in {"reproduce", "enciende"} else "pause"
    else:
        return None
    plan = load_plan(store)
    rooms = {room.id: room.name for room in plan.rooms}
    areas = {p.entity_id: rooms.get(p.room_id, "") for p in plan.placements}
    items = {
        f.entity_id: {
            "name": f.name,
            "class_": kind,
            "area": areas.get(f.entity_id, ""),
            "active": active(f),
        }
        for f in plan.fixtures
        if f.kind == kind
    }
    targets = select(label, items, kind, strict=strict)
    if isinstance(targets, Proposal):
        return targets
    if any(not items[key]["active"] for key in targets):
        return Proposal(
            "assistant.clarify",
            {"text": "Ese equipo no está en simulación. Revisa su vinculación en el plano."},
        )
    return Proposal(
        "simulation.set",
        {
            "fixtures": targets,
            "kind": kind,
            "action": action,
            **({"value": value} if value is not None else {}),
        },
    )
