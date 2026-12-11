"""Ligadura de una cláusula. Los valores personales se consultan solo en su dominio."""

import json
import re
import time
from dataclasses import dataclass

from heyraspi.brain.interpretation import Interpretation
from heyraspi.brain.numbers import duration, number
from heyraspi.brain.plan import Clarify
from heyraspi.brain.receipts import interval
from heyraspi.core.agent import local_home_reference, personal_context_request
from heyraspi.core.ambience import scene_order
from heyraspi.core.calculator import parse_math_request
from heyraspi.core.catalog import sync_rooms
from heyraspi.core.decision import direct_candidate, implicit_calendar, reading_options
from heyraspi.core.home_orders import ORDER, clean, fixture_order, light_order, resolve
from heyraspi.core.models import Proposal
from heyraspi.core.read_intent import bind_read, read_hint
from heyraspi.core.router import (
    NUMBER,
    action_text,
    news_request,
    remember_request,
    source_shortcut,
    timer_prefix,
    weather_request,
)
from heyraspi.core.shopping import shopping_order

ORDINALS = "primero segundo tercero cuarto quinto sexto septimo octavo ultimo".split()
LIGHT = r"(?:(?:la |el )?(?:luz|lampara|foco)\b.*)"
STATUS = r"(?:(?:esta|sigue)(?: (?:encendid[ao]|apagad[ao]|prendid[ao]))?|como esta|(?:cual es |dime )?(?:el )?(?:estado|brillo) de|a que (?:nivel|brillo|porcentaje) esta)"
CONCEPT = re.compile(
    r"^(?:(?:me )?(?:puedes |podrias )?)?(?:explica\w*|define|describe|compara|diferencia|en que se diferencian|cual es la diferencia|que (?:es|son|significa|diferencia)|como funciona|por que|para que sirve)\b"
)
PRIVATE = re.compile(
    r"\b(?:mi|mis|nuestro|nuestra|contrasena|password|direccion personal|clave privada|recuerdos|en casa|de casa|del dormitorio|del salon|del cuarto)\b|\b(?:light|sensor)\."
)
FRESH = re.compile(
    r"\b(?:ultim[oa]s?|actual(?:es|mente)?|mas reciente|hoy|ahora|precio|cotiza|presidente|alcalde|ceo|vigente|resultado del partido)\b"
)


@dataclass
class Context:
    task: Proposal | None = None
    expires: float = 0
    currency: bool = False
    choices: tuple[str, ...] = ()
    chat: tuple[str, str] | None = None
    exchange: tuple[str, str] | None = None
    summary: str = ""
    interpretation: Interpretation | None = None
    open_chat: bool = False
    repeated_confirmation: bool = False
    public_question: str = ""
    public_keywords: str = ""
    public_mode: str = "reference"
    pending_target: dict | None = None


def social(t: str) -> str | None:
    t = re.sub(r"[, ]+raspi$", "", t)
    if re.fullmatch(
        r"(?:(?:hola|buenas)[ ,¿]+)?(?:como estas|como te va|que tal(?: estas| va todo)?|como te encuentras)(?: hoy)?",
        t,
    ):
        return "¡Bien, gracias! ¿Y tú cómo estás?"
    if t in {"hola", "buenas", "buenos dias", "buenas tardes", "buenas noches"}:
        return "¡Hola! ¿En qué te ayudo?"
    if t in {"gracias", "muchas gracias", "te lo agradezco"}:
        return "¡De nada!"
    if t in {"adios", "hasta luego", "hasta manana"}:
        return "¡Hasta pronto!"
    if re.fullmatch(
        r"(?:(?:hoy|aqui|ahora) )?(?:hace|tengo|menudo|que) (?:(?:mucho|bastante|un poco de) )?(frio|calor)(?: hoy| aqui)?",
        t,
    ):
        return "Apetece abrigarse." if "frio" in t else "Apetece ponerse a la sombra."
    return None


def timer_targets(
    engine, identity, t: str, previous: Context, current: Context
) -> list[Proposal] | None:
    cancel = re.fullmatch(
        r"(?:cancela|cancele|anula|quita|elimina|para) (?:(?:el|al|los) )?(.*)", t
    )
    pending = previous.choices and re.fullmatch(
        r"(?:el )?(?:" + "|".join(ORDINALS) + r")(?: de (?:los|las) .+)?", t
    )
    if not cancel and not pending:
        return None
    target = cancel[1] if cancel else t.removeprefix("el ").split(" de ", 1)[0]
    key = re.sub(r"\btemporizador\b", "", target).strip()
    key = {"primer": "primero", "tercer": "tercero"}.get(key, key)
    seconds = duration(key.removeprefix("de "))
    if (
        not pending
        and "temporizador" not in target
        and seconds is None
        and not (
            previous.task
            and previous.task.tool.startswith("timer.")
            and (target in ORDINALS or target.startswith("de ") or target == "todos")
        )
    ):
        return None
    engine.validate_call(identity, Proposal("timer.list", {}))
    active = engine.store.rows(
        "SELECT id,payload FROM scheduled WHERE owner=? AND state='pending' AND due_at_utc>? ORDER BY rowid",
        (identity.person_id, time.time()),
    )
    ids = [x["id"] for x in active]
    lengths = {x["id"]: json.loads(x["payload"]).get("seconds") for x in active}
    all_items = target in {"todos", "todos los temporizadores", "temporizadores"}
    if all_items or not key:
        selected = ids
    elif key in ORDINALS:
        options = list(previous.choices) if pending else ids
        idx = ORDINALS.index(key) if key != "ultimo" else -1
        selected = [options[idx]] if options and idx < len(options) and options[idx] in ids else []
    elif key in ids:
        selected = [key]
    elif seconds is not None:
        selected = [k for k in ids if lengths[k] == seconds]
    else:
        selected = []
    if not selected:
        raise Clarify(
            "No tienes un temporizador activo que coincida. No he cancelado ninguno.",
            local_only=True,
        )
    if len(selected) > 1 and not all_items:
        current.choices = tuple(selected)
        if len(selected) > 8:
            raise Clarify(
                f"Hay {len(selected)} temporizadores que coinciden. Puedes indicar el primero o el último."
            )
        options_text = ", ".join(
            ORDINALS[i] + (f" de {interval(lengths[k])}" if lengths[k] else "")
            for i, k in enumerate(selected)
        )
        raise Clarify(f"¿Cuál cancelo? Por orden de creación, {options_text}.")
    return [Proposal("timer.cancel", {"id": k}) for k in selected]


def news(text: str) -> Proposal | None:
    raw = text.strip(" ¿?¡!.")
    m = re.search(
        r"\b("
        + NUMBER
        + r") (?=(?:(?:ultim[oa]s|primer[oa]s|principales) )?(?:noticias|titulares)\b)",
        action_text(raw),
    )
    if not m:
        return None
    count = number(m[1])
    if count is None or not 1 <= count <= 12:
        raise Clarify("¿Cuántos titulares quieres, entre uno y doce?")
    request = re.sub(r"\bprimer[oa]s ", "", raw[: m.start()] + raw[m.end() :], flags=re.I)
    if item := news_request(request):
        return Proposal(item.tool, {**item.args, "count": int(count)})
    raise Clarify("¿De qué tema o periodo quieres los titulares?")


def bind(engine, identity, text: str, previous: Context, follow: bool) -> Proposal | None:
    t = clean(text)
    agent = engine.agent
    last = previous.task if follow else None
    if CONCEPT.match(t) and not re.fullmatch(r"que es lo que (?:tengo|hay).*", t):
        return None
    if remembered := remember_request(text):
        return remembered
    if t.startswith(("no ", "nunca ", "sin ")):
        raise Clarify("De acuerdo. No he cambiado nada.", "REPLY")
    if expression := parse_math_request(text):
        return Proposal("math.calculate", {"expression": expression})
    if re.fullmatch(
        r"(?:y )?(?:(?:cuanto|cual) (?:es|seria|da) )?(?:entonces )?(?:el )?total(?: entonces)?", t
    ):
        if last and last.tool == "math.calculate":
            expr = last.args["expression"]
            if match := re.fullmatch(r"\(([-\d.]+) / 100\) \* ([-\d.]+)", expr):
                return Proposal("math.calculate", {"expression": f"{match[2]} + {expr}"})
        raise Clarify("¿Qué cantidades quieres sumar?")
    timer = re.sub(r"^un temporizador", "temporizador", t)
    if (
        last
        and last.tool.startswith("timer.")
        and (again := re.fullmatch(r"(?:(?:pon|crea|programa) )?(?:otro|uno mas) de (.+)", t))
    ):
        timer = "temporizador de " + again[1]
    if postposed := re.fullmatch(
        r"(?:pon(?:me)?|programa(?:me)?|inicia|arranca|dame|crea) (.+?) "
        r"(?:(?:con (?:un |una )?)|(?:de ))(?:temporizador|cuenta atras)",
        timer,
    ):
        timer = "temporizador de " + postposed[1]
    if prefix := timer_prefix(timer):
        quantity = re.sub(r"^(?:de|para)\s+", "", timer[prefix.end() :].strip())
        if seconds := duration(quantity):
            return Proposal("timer.set", {"seconds": seconds})
        raise Clarify("Indica una duración de entre un segundo y un día.")
    if personal := shopping_order(text) or scene_order(engine.store, text):
        return personal
    if item := news(text):
        return item
    if follow:
        if last and last.tool == "weather.current":
            reply = re.sub(r"^(?:s[ií]|y)[, ]+", "", text.strip(" ¿?¡!."), flags=re.I)
            day = re.match(r"^(?:pasado ma[ñn]ana|ma[ñn]ana|hoy|ahora)\b", reply, re.I)
            place = re.match(r"^(?:en|de|para)\s+", reply, re.I)
            if (day or place) and (updated := weather_request("tiempo " + reply)):
                args = {**last.args, **updated.args}
                if place and not re.search(
                    r"\b(?:pasado manana|manana|hoy|ahora)\b", action_text(reply)
                ):
                    args["period"] = last.args["period"]
                return Proposal("weather.current", args)
        if carried := agent.continued_read(identity, text):
            return carried
    if match := re.fullmatch(
        r"(?:(?:dime|comprueba|mira) si )?" + STATUS + " (" + LIGHT + ")", t
    ) or re.fullmatch("(" + LIGHT + r") esta (?:encendida|apagada)", t):
        sync_rooms(engine)
        lights = {k: v for k, v in engine.gateway.entities.items() if v["class_"] == "light"}
        targets = resolve(match[1], lights, "light", strict=True)
        if len(targets) != 1:
            raise Clarify("¿Qué luz quieres consultar? Dime su nombre o estancia.")
        return Proposal("device.read", {"entity_id": targets[0]})
    if follow and (
        m := re.fullmatch(r"(?:y )?(?:ahora )?(apagala|enciendela)(s?)(?:,? entonces)?", t)
    ):
        recent = engine.last_lights.get((identity.person_id, identity.channel))
        if last and recent and time.monotonic() - recent[1] < 120 and (m[2] or len(recent[0]) == 1):
            return Proposal(
                "lights.set",
                {
                    "entity_ids": list(recent[0]),
                    "except_ids": [],
                    "action": "on" if m[1] == "enciendela" else "off",
                },
            )
        raise Clarify("¿Qué luz quieres controlar?")
    if follow and last and (same := re.fullmatch(r"(?:haz )?lo mismo en (.+)", t)):
        if last.tool == "lights.set" and last.args.get("action") in ("on", "off"):
            text = (
                ("enciende" if last.args["action"] == "on" else "apaga") + " la luz de " + same[1]
            )
            t = clean(text)
        elif last.tool == "sensor.read":
            text = "temperatura de " + same[1]
    if local := local_home_reference(engine, identity, text, last):
        return local
    if ORDER.fullmatch(t):
        sync_rooms(engine)
        if device := fixture_order(text, engine.store, strict=True) or light_order(
            text, engine.gateway.entities, spoken=identity.channel == "voice", strict=True
        ):
            return device
    if source := source_shortcut(text):
        return source
    if agenda := implicit_calendar(text):
        return agenda
    options = reading_options(text)
    if len(options) == 1:
        return Proposal(next(iter(options)), {})
    if candidate := direct_candidate(text, engine.gateway.entities):
        if candidate.tool not in {"lights.set", "timer.set", "timer.cancel", "sensor.read"}:
            return candidate
        if candidate.tool == "sensor.read" and not re.search(
            r"\b(?:ejemplo|funciona|significa)\b", t
        ):
            return candidate
    if re.match(r"^(?:abre|cierra|desbloquea|enciende|apaga|activa|desactiva|enciendeme)\b", t):
        raise Clarify(
            "No tengo un dispositivo compatible identificado para esa orden. No he cambiado nada.",
            "UNSUPPORTED",
        )
    if re.match(r"^(?:busca(?:me)?|investiga|averigua)\s+", t):
        if PRIVATE.search(t):
            raise Clarify("Esa consulta contiene datos personales.", "DENIED")
        return Proposal("web.search", {"query": re.sub(r"^\S+\s+", "", text.strip(" ¿?¡!."))[:600]})
    if hint := read_hint(text):
        if hint == "weather.current" and (
            personal_context_request(text)
            or not (
                "?" in text
                or re.match(
                    r"^(?:que|como|llovera|necesito|va a|dime|consulta|prevision|tiempo|hace)\b", t
                )
            )
        ):
            return None
        return bind_read(hint, text)
    return None
