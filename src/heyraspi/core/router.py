import re
import unicodedata
from datetime import date
from typing import Any

from heyraspi.core.models import Proposal

PREFIX = r"(?:(?:por favor),?\s+)?(?:(?:(?:me\s+)?(?:puedes|podrias)|te importaria|quiero que)\s+)?"
PLACE = r"^(?:en [^,.?!]{1,65},\s*)?"
LIGHT = re.compile(
    PLACE
    + PREFIX
    + r"(encien(?:de|da|das)|encender|prend(?:e|er|a|as)|ilumin(?:a|ar|es)|"
    + r"apag(?:a|ar|ue|ues)|pon(?:er|gas)?|ajusta|sube|baja)\b"
)
LIGHT_TOPIC = re.compile(r"\b(?:luz|luces|lamparas?|iluminacion|a oscuras)\b")
LIGHT_SCENE = re.compile(PLACE + PREFIX + r"(?:deja(?:r|me|s)?|pon(?:er|gas)?)\b")
DARK = re.compile(r"\b(?:a oscuras|apagad[oa]s?|oscuro|oscura)\b")
BRIGHT = re.compile(r"\b(?:iluminad[oa]s?|encendid[oa]s?)\b")
LIGHT_REQUEST = re.compile(
    r"\b(?:me gustaria|quisiera|necesito|quiero|podrias|puedes|te importaria|haz que|deja|"
    r"me (?:ayudas|molesta|deslumbra|vendria bien))\b"
)
TIMER = re.compile(
    "^"
    + PREFIX
    + r"(?:(?:pon(?:me|er|ga)?|programa(?:me|r)?|crea(?:me|r)?|inicia(?:me|r)?|arranca(?:me|r)?)\s+(?:(?:una?|otr[ao]|un segundo|uno mas)\s+)?)?"
    + r"(?:temporizador|cuenta atras)\b"
)
NOTIFY = re.compile("^" + PREFIX + r"avis(?:a(?:me)?|ar(?:me)?)\s+(?:en|dentro de)\s+")
NEGATED = re.compile(r"\b(?:no|nunca|sin)\b")
COMPOUND = re.compile(
    r"\b(?:y|o)\s+(?:(?:luego|despues)\s+)?"
    r"(?:encend\w*|enciend\w*|apag\w*|pon\w*|ajust\w*|ilumin\w*|dej\w*|avis\w*|program\w*)\b"
)
HYPOTHETICAL = re.compile(
    r'\b(?:si|cuando|imagina|supongamos|simula|ejemplo)\b|[«»"“”]|^(?:que|como|por que|cual)\b'
)
SENSOR = re.compile(r"\b(?:temperatura|humedad|cuantos grados)\b")
ROOM_ALIASES = {"despacho": "estudio", "estudio": "despacho"}

UNITS = dict(
    zip(
        (
            "cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece "
            "catorce quince dieciseis diecisiete dieciocho diecinueve veinte veintiuno "
            "veintidos veintitres veinticuatro veinticinco veintiseis veintisiete veintiocho "
            "veintinueve"
        ).split(),
        range(30),
        strict=True,
    )
)
UNITS.update({"un": 1, "una": 1, "veintiun": 21, "veintiuna": 21, "cien": 100})
TENS = dict(
    zip(
        "treinta cuarenta cincuenta sesenta setenta ochenta noventa".split(),
        range(30, 100, 10),
        strict=True,
    )
)
ONES = "|".join(word for word, value in UNITS.items() if 1 <= value <= 9)
NUMBER = rf"(?:\d{{1,6}}|(?:{'|'.join(TENS)})(?: y (?:{ONES}))?|{'|'.join(UNITS)})"
PERCENT = re.compile(rf"(?<![\w-])({NUMBER})\s*(?:%|por ciento\b)")
DURATION = re.compile(rf"\s*(?:de\s+)?({NUMBER})\s*(segundos?|minutos?|horas?)")
GENERIC_LIGHT = re.compile(r"(?:la |las |una |unas )?(?:luz|luces|lamparas?)")


def normalize(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c)
    )


def strip_courtesy(text: str) -> str:
    return re.sub(r"(?:,\s*|\s+)por(?:\s*favor|fa)$", "", text, flags=re.I)


def action_text(text: str) -> str:
    cleaned = " ".join(normalize(text).split()).strip(" .¿?¡!")
    return strip_courtesy(cleaned)


def safe_action(text: str) -> bool:
    return not any(pattern.search(text) for pattern in (NEGATED, COMPOUND, HYPOTHETICAL))


def spoken_int(number: str) -> int:
    if number.isdecimal():
        return int(number)
    tens, _, units = number.partition(" y ")
    return TENS[tens] + (UNITS[units] if units else 0) if tens in TENS else UNITS[number]


def light_intent(text: str) -> str | None:
    t = action_text(text)
    if not safe_action(t):
        return None
    if LIGHT_SCENE.match(t):
        dark, bright = bool(DARK.search(t)), bool(BRIGHT.search(t))
        if dark or bright:
            return None if dark and bright else ("off" if dark else "on")
    match = LIGHT.match(t)
    if not match:
        return None
    verb = match.group(1)
    if verb.startswith("ilumin"):
        return "on"
    if not LIGHT_TOPIC.search(t):
        return None
    if verb.startswith("apag"):
        return "off"
    return "on" if verb.startswith(("enc", "prend")) else "set_brightness"


def light_inference_candidate(text: str) -> bool:
    t = action_text(text)
    return safe_action(t) and bool(LIGHT_TOPIC.search(t) and LIGHT_REQUEST.search(t))


def timer_prefix(text: str) -> re.Match[str] | None:
    return TIMER.match(text) or NOTIFY.match(text)


def timer_intent(text: str) -> bool:
    t = action_text(text)
    return safe_action(t) and timer_prefix(t) is not None


def matching_entities(
    text: str, entities: dict[str, dict[str, Any]], kind: str, *, require_mention: bool = False
) -> list[dict[str, Any]]:
    candidates = [item for item in entities.values() if item["class_"] == kind]
    t = action_text(text)

    def mentioned(phrase: str) -> list[dict[str, Any]]:
        named, areas = [], []
        room_names = {normalize(e.get("area") or "") for e in candidates}

        def contains(label):
            return (
                isinstance(label, str)
                and label.strip()
                and re.search(r"(?<!\w)" + re.escape(normalize(label)) + r"(?!\w)", phrase)
            )

        for item in candidates:
            labels = [item.get("device_id")]
            for key in ("name", "plan_name"):
                name = item.get(key)
                if isinstance(name, str):
                    labels.append(name)
                    short = re.sub(
                        r"^(?:luz|lampara|sensor|temperatura)\s+(?:(?:del|de la|de)\s+)?",
                        "",
                        normalize(name),
                    )
                    if short not in room_names:
                        labels.append(short)
            if any(contains(label) for label in labels):
                named.append(item)
            if contains(item.get("area")):
                areas.append(item)
        # A precise device name also often contains its room name.
        return named or areas

    matched = mentioned(t)
    if not matched:
        alias = re.sub(r"\b(?:despacho|estudio)\b", lambda m: ROOM_ALIASES[m[0]], t)
        matched = mentioned(alias) if alias != t else []
    if matched or require_mention:
        return matched
    if kind != "light":
        return candidates
    match = LIGHT.match(t)
    if match and not t.startswith("en "):
        tail = re.sub(r"\s+(?:al|a|en)\s+" + PERCENT.pattern + r"$", "", t[match.end() :])
        if GENERIC_LIGHT.fullmatch(tail.strip()):
            return candidates
    return []


def mixed_lights(text: str, entities: dict[str, dict[str, Any]]) -> Proposal | None:
    phrase = re.sub(r"^(?:(?:oye|hey)[, ]+)?raspi[, ]+", "", action_text(text))
    verb = r"(?:apaga(?:r)?|apagues|enciende(?:s)?|encender|enciendas|prende(?:r)?|ilumina(?:r)?)"
    separator = rf"(?:\s*,\s*(?:y\s+)?|\s+y\s+)(?:(?:luego|despues)\s+)?(?={verb}\b)"
    phrase = re.sub(r",?\s+(?:a la vez|al mismo tiempo|simultaneamente)$", "", phrase)
    clauses = re.split(separator, phrase)
    if not re.match("^" + PREFIX + verb + r"\b", phrase):
        return None
    if len(clauses) < 2 and (
        " y " not in phrase
        or re.search(
            r"\by (?:dime|busca|consulta|lee|pon|recuerda|muestra\w*|reproduce|avisa\w*)\b", phrase
        )
        or not (LIGHT_TOPIC.search(phrase) or re.search(r"\b(?:la|las) de", phrase))
    ):
        return None
    if NEGATED.search(phrase) or HYPOTHETICAL.search(phrase):
        return Proposal(
            "assistant.clarify",
            {"text": "¿Qué luces quieres cambiar ahora y cuáles debo dejar como están?"},
        )
    lights = [item for item in entities.values() if item["class_"] == "light"]
    changes: dict[str, str] = {}
    prefix = r"^(?:(?:el|la|los|las|luz|luces|lampara|lamparas|de|del|en)\s+)+"

    def matches(label):
        return [
            item
            for item in lights
            if label
            in {
                normalize(item.get("area") or ""),
                normalize(item["name"]),
                normalize(item.get("plan_name", "")),
                re.sub(prefix, "", normalize(item.get("plan_name", ""))),
                re.sub(prefix, "", normalize(item["name"])),
                item["entity_id"],
            }
        ]

    for clause in clauses:
        match = re.fullmatch(PREFIX + rf"({verb})\s+(.+)", clause)
        if not match:
            return None
        action = "off" if match[1].startswith("apag") else "on"
        for part in re.split(r"\s+y\s+", match[2]):
            target = re.sub(prefix, "", part).strip()
            found = matches(target)
            if not found and target in {"cuarto", "dormitorio", "habitacion"}:
                found = list(
                    {
                        item["entity_id"]: item
                        for alias in ("cuarto", "dormitorio", "habitacion")
                        for item in matches(alias)
                    }.values()
                )
            if not found and target in ROOM_ALIASES:
                found = matches(ROOM_ALIASES[target])
            plural = bool(re.match(r"(?:las |luces\b|lamparas\b)", part))
            if not found or (len(found) > 1 and not plural):
                return Proposal(
                    "assistant.clarify",
                    {
                        "text": f"¿Qué luz o luces corresponden a «{part}»? El lote está pendiente de aclaración."
                    },
                )
            for item in found:
                key = item["entity_id"]
                if key in changes and changes[key] != action:
                    return Proposal(
                        "assistant.clarify",
                        {"text": f"¿Cómo quieres dejar {item['name']}, encendida o apagada?"},
                    )
                changes[key] = action
    return Proposal(
        "lights.set",
        {
            "changes": [{"entity_id": key, "action": action} for key, action in changes.items()],
            **({"ordered": True} if re.search(r"\b(?:luego|despues)\b", phrase) else {}),
        },
    )


def remember_request(text: str) -> Proposal | None:
    match = re.fullmatch(
        r"(?:recuerda|guarda(?: en (?:tu|mi) memoria)?|anota|ten (?:presente|en cuenta)|acu[eé]rdate de|no olvides|qu[eé]date con) que\s+(.{1,2000})",
        text.strip(),
        re.I,
    )
    if not match or re.search(
        r"\b(?:luego|despu[eé]s|adem[aá]s|y)\s+(?:apaga|enciende|borra|busca|pon|dime|av[ií]same|reproduce|consulta|guarda|anota)\b",
        match[1],
        re.I,
    ):
        return None
    return Proposal("memory.remember", {"text": match[1]})


def route(text: str, entities: dict[str, dict[str, Any]]) -> Proposal | None:
    t = action_text(text)
    if not t or len(t) > 4000:
        raise ValueError("La petición debe tener entre 1 y 4000 caracteres")
    if t in {"hola", "buenos dias", "buenas tardes", "buenas noches"}:
        return Proposal("system.greeting", {})
    if remembered := remember_request(text):
        return remembered
    if "que recuerdas" in t or t in {"memoria", "mis recuerdos"}:
        return Proposal("memory.list", {})
    if (prefix := timer_prefix(t)) and safe_action(t):
        if timer := DURATION.fullmatch(t[prefix.end() :]):
            multiplier = (
                3600 if timer[2].startswith("hora") else 60 if timer[2].startswith("minuto") else 1
            )
            return Proposal("timer.set", {"seconds": spoken_int(timer[1]) * multiplier})
        return None
    if any(x in t for x in ["que puedes hacer", "herramientas", "capacidades", "ayuda"]):
        return Proposal("system.capabilities", {})
    args: dict[str, Any] = {}
    if (action := light_intent(t)) is not None:
        candidates = matching_entities(t, entities, "light")
        tool = "device.set_state"
        amount = PERCENT.search(t)
        if ("%" in t or "por ciento" in t) and not amount:
            return None
        if (action == "set_brightness" and not amount) or (action == "off" and amount):
            return None
        args["action"] = "set_brightness" if amount else action
        if amount:
            args["value"] = spoken_int(amount[1])
    elif SENSOR.search(t):
        candidates = matching_entities(t, entities, "sensor")
        tool = "sensor.read"
    else:
        return None
    if len(candidates) != 1:
        return None
    return Proposal(tool, {"entity_id": candidates[0]["entity_id"], **args})


def news_request(text: str) -> Proposal | None:
    """Extrae el tema y el periodo de una petición de titulares independiente."""
    raw = " ".join(text.strip(" .¿?¡!").split())
    raw = strip_courtesy(raw)
    plain = action_text(raw)
    if re.search(r"\b(?:mi|mis|luego|despues|excepto|pero|contrasena)\b", plain) or COMPOUND.search(
        plain
    ):
        return None
    pattern = (
        r"(?:(?:me (?:puedes|podrias) |(?:puedes|podrias) )?"
        r"(?:dime|dame|cuentame|lee(?:me)?|busca(?:me|rme|r)?|muestra(?:me)?|resume(?:me)?|quiero (?:saber|ver|leer))\s+)?"
        r"(?:(?:cuales son|que hay en|que)\s+)?(?:(?:las|los|algunas|algunos)\s+)?"
        r"(?:(?:ultimas|ultimos|principales)\s+)?(?:noticias|titulares|novedades)"
        r"(?: (?:hay|tienes|recientes|actuales|mas recientes|mas importantes|mas destacadas|mas destacados|importantes))?(?P<tail>.*)"
    )
    match = re.fullmatch(pattern, plain)
    if not match:
        return None
    tail = raw[match.start("tail") :].strip(" ,")
    period = None
    for token, stamp in [
        (r"(?:últimos|ultimos) (?:7|siete) d[ií]as", "last7"),
        (r"(?:últimos|ultimos) (?:30|treinta) d[ií]as", "last30"),
        (r"esta semana", "week"),
        (r"este mes", "month"),
        (r"ayer", "yesterday"),
        (r"hoy|ahora|última hora", "today"),
    ]:
        new = re.sub(r"\b(?:(?:de|del|en) (?:los )?)?(?:" + token + r")\b", "", tail, flags=re.I)
        if new != tail:
            period = stamp
            tail = " ".join(new.split())
            break
    if action_text(tail) in {"del dia", "de la jornada"}:
        tail, period = "", period or "today"
    topic = re.fullmatch(r"(?:sobre|de|del|en|acerca de|relacionad[oa]s con)\s+(.+)", tail, re.I)
    if tail and (not topic or len(topic[1]) > 100):
        return None
    args = {"topic": topic[1]} if topic else {}
    if period:
        args["period"] = period
    return Proposal("news.headlines", args)


def weather_request(text: str) -> Proposal | None:
    raw = " ".join(text.strip(" ¿?¡!.").split())
    raw = strip_courtesy(raw)
    plain = normalize(raw)
    head = re.match(
        r"^(?:(?:dime|dame|consulta|mira|muestrame) )?(?:(?:el |la )?prevision(?: meteorologica)?|(?:el )?que tiempo (?:hace|hara|habra|va a hacer)|como (?:esta|estara) el tiempo|"
        r"que temperatura (?:hace|hay|habra)|a cuantos grados estamos|va a llover|"
        r"llovera|necesitare (?:un |llevar )?paraguas|(?:el )?(?:tiempo|pronostico)(?: meteorologico)?)\b",
        plain,
    )
    if not head:
        return None
    tail = raw[head.end() :].strip()
    day = re.search(r"\b(?:(?:de|para)\s+)?(pasado ma[ñn]ana|ma[ñn]ana|hoy|ahora)\b", tail, re.I)
    period = {
        "pasado manana": "day_after_tomorrow",
        "manana": "tomorrow",
        "hoy": "today",
        "ahora": "now",
    }.get(
        normalize(day[1]) if day else "",
        "today"
        if re.search(r"llover|paraguas|hara|pronostico|habra|prevision", plain[: head.end()])
        else "now",
    )
    if day:
        tail = " ".join((tail[: day.start()] + " " + tail[day.end() :]).split())
    args = {"period": period}
    if tail and normalize(tail) not in {"en casa", "en mi casa"}:
        place = re.fullmatch(r"(?:en|de|para)\s+([^\W\d_][\w ,.'’-]{0,78})", tail, re.I)
        if (
            not place
            or place[1].count(",") > 1
            or normalize(place[1]).startswith(
                (
                    "el salon",
                    "la cocina",
                    "el dormitorio",
                    "mi ",
                    "la habitacion",
                    "el despacho",
                    "el exterior",
                )
            )
            or re.search(
                r"\b(?:y|luego|despues|dime|busca|apaga|enciende|pon|mi|mis|me|si|domingo|lunes|martes|miercoles|jueves|viernes|sabado|semana|tarde|noche|manana|ayer)\b",
                normalize(place[1]),
            )
        ):
            return None
        args["location"] = place[1].strip(" ,")
    return Proposal("weather.current", args)


MONTHS = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
CALENDAR_DATE = re.compile(
    r"\b(?:el\s+)?(?:(?P<iso>\d{4}-\d{2}-\d{2})|(?P<day>\d{1,2})(?:/"
    r"(?P<num>\d{1,2})(?:/(?P<year>\d{4}))?|\s+de\s+(?P<month>"
    + "|".join(MONTHS)
    + r")(?:\s+de\s+(?P<longyear>\d{4}))?))\b"
)


def calendar_day(match: re.Match) -> str:
    if match["iso"]:
        return date.fromisoformat(match["iso"]).isoformat()
    today = date.today()
    month = int(match["num"]) if match["num"] else MONTHS.index(match["month"]) + 1
    day = int(match["day"])
    year = match["year"] or match["longyear"]
    next_year = today.year + ((month, day) < (today.month, today.day))
    return date(int(year) if year else next_year, month, day).isoformat()


def calendar_request(text: str) -> Proposal | None:
    phrase = action_text(text)
    if stamp := CALENDAR_DATE.search(phrase):
        rest = phrase[: stamp.start()] + "hoy" + phrase[stamp.end() :]
        if CALENDAR_DATE.search(rest):
            return None
        base = calendar_request(rest)
        if not base:
            return None
        try:
            exact = calendar_day(stamp)
        except ValueError:
            return Proposal("assistant.clarify", {"text": "¿Qué fecha válida quieres consultar?"})
        return Proposal(
            "calendar.agenda",
            {**{k: v for k, v in base.args.items() if k != "period"}, "date": exact},
        )
    scope = re.search(
        r"\b(?:(?:para|de) )?(?:la |el |este )?(pasado manana|manana|hoy|esta semana|"
        r"proxima semana|semana que viene|lunes|martes|miercoles|jueves|viernes|sabado|domingo)\b",
        phrase,
    )
    if scope:
        phrase = " ".join((phrase[: scope.start()] + " " + phrase[scope.end() :]).split())
    phrase = re.sub(
        r"^(?:(?:me )?(?:puedes|podrias) (?:decir(?:me)?|mostrarme|consultar)|dime|muestrame|ensename|consulta|lee|abre) ",
        "",
        phrase,
    )
    appointment = re.fullmatch(
        r"(?:cuando (?:tengo|es)|a que hora (?:tengo|es)|tengo|hay) "
        r"(?:(?:mi|la|una|alguna) )?(?:cita|reunion|visita) con "
        r"([a-z][a-z '-]{0,58})",
        phrase,
    )
    if appointment and re.search(
        r"\b(?:y|luego|excepto|pero|para|si|no|despues|el lunes|el martes)\b", appointment[1]
    ):
        return None
    if (
        not appointment
        and not re.fullmatch(
            r"(?:(?:que (?:tengo|hay)(?: (?:programado|previsto|pendiente|apuntado))?(?: en (?:mi|la|el) (?:agenda|calendario))?)|"
            r"(?:tengo algo)|(?:que |tengo (?:alguna? )?)(?:citas?|eventos?|reuniones|reunion)(?: tengo)?|"
            r"(?:(?:cuando|a que hora|cual) es )?mi (?:siguiente|proxima|proximo) (?:cita|evento|reunion)|"
            r"(?:(?:mi|la|el) )?(?:agenda|calendario)(?: (?:de|para))?|(?:mis|las) (?:citas|reuniones|proximas citas))",
            phrase,
        )
        or phrase == "que hay"
        or (phrase in {"que tengo", "tengo algo"} and not scope)
    ):
        return None
    args = {}
    if appointment:
        raw = " ".join(text.strip(" ¿?¡!.").split())
        contact = appointment[1].strip()
        match = re.search(r"\bcon\s+", raw, re.I)
        args["query"] = raw[match.end() : match.end() + len(contact)] if match else contact
        args["limit"] = 1
    if scope:
        args["period"] = {
            "hoy": "today",
            "manana": "tomorrow",
            "pasado manana": "day_after_tomorrow",
            "esta semana": "week",
            "proxima semana": "next_week",
            "semana que viene": "next_week",
            "miercoles": "miércoles",
            "sabado": "sábado",
        }.get(scope[1], scope[1])
    if re.search(r"\bmi (?:siguiente|proxima|proximo)\b", phrase):
        args["limit"] = 1
    return Proposal("calendar.agenda", args)


def source_shortcut(text: str) -> Proposal | None:
    """Consultas independientes con argumentos delimitados en el texto."""
    text = re.sub(
        r"^(?:(?:oye|hey)[, ]+)?(?:raspi[, ]+)?(?:por (?:favor|fa)[, ]+)?",
        "",
        text.strip(" ¿?¡!"),
        flags=re.I,
    ).strip()
    t = action_text(text)
    search = re.fullmatch(
        r"(?:(?:(?:me )?(?:puedes|podr[ií]as)|quiero que) )?(?:busca(?:me|r|rme|s)?|búscame|investiga[r]?|mir[ae](?:r|s)?|consulta[r]?|comprueba|comprobar) (?:en |por )(?:internet|la web|la red|l[ií]nea)(:?)\s+(.{1,600})",
        text.strip(),
        re.I,
    )
    if search and (search[1] or not re.search(r"[,;]|\b(?:y|luego|despues|ademas|mi|mis)\b", t)):
        return Proposal("web.search", {"query": search[2]})
    public_lookup = re.fullmatch(
        r"(?:(?:(?:me )?(?:puedes|podr[ií]as) )?(?:buscar(?:me)?|b[uú]sca(?:me)?|investigar?)"
        r" (?:informaci[oó]n (?:sobre|acerca de)|en (?:internet|la web))|"
        r"(?:(?:dame|quiero) )?informaci[oó]n (?:sobre|acerca de))\s+(.{1,600})",
        text.strip(" ¿?¡!."),
        re.I,
    )
    if (
        public_lookup
        and not COMPOUND.search(t)
        and not re.search(
            r"[,;]|\b(?:luego|despues|ademas|mi|mis|recuerdos|contrasena)\b|\by (?:dime|busca|borra|lee|reproduce|envia|guarda)\b",
            t,
        )
    ):
        return Proposal("web.search", {"query": public_lookup[1].strip()})
    recall = re.fullmatch(
        r"(?:qu[eé] (?:recuerdas|sabes|tienes guardado) (?:sobre|de)|"
        r"recu[eé]rdame (?:lo que sabes de|cu[aá]l es)|cu[aá]l es mi|"
        r"c[oó]mo se llama mi)\s+(.{1,100})",
        text.strip(" ¿?¡!."),
        re.I,
    )
    if recall and not re.search(
        r"\b(?:agenda|calendario|proxim[oa]|siguiente|cita|evento|reunion|temporizador|hoy|manana|tiempo|y|luego|pero)\b|[,;]",
        t,
    ):
        return Proposal(
            "memory.list", {} if action_text(recall[1]) == "mi" else {"query": recall[1]}
        )
    if t == "como me llamo":
        return Proposal("memory.list", {"query": "mi nombre"})
    return weather_request(text) or calendar_request(text) or news_request(text)


def information_intent(text: str) -> Proposal | None:
    t = action_text(text)
    if re.search(r"\b(?:musica|cancion|canciones)\b", t) and safe_action(t):
        if re.match(r"^(?:para|deten|pausa|quita|silencia)", t):
            return Proposal("media.stop", {})
        if re.match(r"^(?:pon(?:me)?|reproduce|escuchar|quiero escuchar)", t):
            query = re.sub(
                r"^(?:pon(?:me)?|reproduce|escuchar|quiero escuchar)\s+(?:la |algo de )?(?:musica|cancion)?\s*",
                "",
                t,
            )
            return Proposal("media.play", {"query": query})
    if bound := weather_request(text) or calendar_request(text):
        return bound
    if news := news_request(text):
        return news
    from heyraspi.core.read_intent import bind_read, read_hint

    if domain := read_hint(text):
        reading = bind_read(domain, text)
        return reading if reading and reading.tool == domain else None
    if re.search(r"\b(?:cotiza|cotizacion|bolsa|acciones|stocks)\b", t):
        symbols = {
            "apple": "AAPL",
            "microsoft": "MSFT",
            "tesla": "TSLA",
            "nvidia": "NVDA",
            "google": "GOOGL",
        }
        ticker = next((symbol for company, symbol in symbols.items() if company in t), None)
        if not ticker:
            match = re.search(r"\b[A-Z]{2,6}\b", text)
            ticker = match[0] if match else None
        if ticker:
            return Proposal("stocks.quote", {"symbol": ticker})
        return None
    search = re.match(r"(?:busca(?:me)?|investiga|consulta|averigua)\s+(?:en internet\s+)?(.+)", t)
    if search and not LIGHT_TOPIC.search(t):
        query = re.sub(
            r"^(?:las?|los?)\s+(?:caracteristicas|especificaciones)\s+(?:de|del)\s+", "", search[1]
        )
        return Proposal("web.search", {"query": query})
    return None
