"""Contrato puro compartido por la aplicación y el piloto de Laya."""

import json

FAMILIES = {
    "luces": ("device.read", "lights.set", "simulation.set"),
    "sensores": ("sensor.read",),
    "temporizador": ("timer.set", "timer.list", "timer.cancel"),
    "compra": ("shopping.add", "shopping.list", "shopping.check"),
    "memoria": ("memory.remember", "memory.list", "memory.forget"),
    "musica": ("media.play", "media.stop"),
    "agenda": ("calendar.agenda",),
    "calculo": ("math.calculate",),
    "informacion": (
        "web.search",
        "knowledge.search",
        "weather.current",
        "news.headlines",
        "stocks.quote",
    ),
}
LABELS = {
    "luces": "Consultar o cambiar luces y persianas de la vivienda.",
    "sensores": "Medir temperatura o humedad interior.",
    "temporizador": "Crear, ver o cancelar cuentas atrás.",
    "compra": "Gestionar productos pendientes de comprar.",
    "memoria": "Guardar o consultar recuerdos personales.",
    "musica": "Escuchar o parar música local.",
    "agenda": "Consultar citas de calendario.",
    "calculo": "Resolver una operación matemática.",
    "informacion": "Consultar fuentes públicas o documentación.",
}
QUESTIONS = {
    "modo": (
        "¿Qué debe hacer el asistente ante la petición actual?",
        {
            "accion": "Realizar una sola operación solicitada.",
            "plan": "Resolver pasos múltiples o una acción condicionada.",
            "charla": "Conversar, saludar o dar una respuesta creativa.",
            "aclarar": "Preguntar por un dato imprescindible.",
            "no_actuar": "Conservar el estado: negación, cita o mención sin orden.",
            "sin_capacidad": "Explicar que la capacidad pedida no existe.",
        },
    ),
    "familia": ("¿Qué servicio corresponde a la petición actual?", LABELS),
    "operacion": ("¿Qué herramienta corresponde a la operación solicitada?", {}),
    "alcance": (
        "¿A qué conjunto exacto de equipos se aplica el cambio?",
        {
            "vivienda": "Todos los equipos de esta clase en toda la vivienda, sin excepciones.",
            "destino": "Una estancia, un equipo concreto o una selección limitada.",
            "aclarar": "El destino falta, hay exclusiones sin resolver o no se está pidiendo un cambio.",
        },
    ),
    "estancia": ("¿En qué estancia está el destino pedido?", {}),
    "destino": ("¿A cuál de estos dispositivos se refiere la petición?", {}),
    "polaridad": (
        "¿Qué cambio de iluminación pide la persona?",
        {
            "encender": "Encender la luz sin ajustar el brillo.",
            "apagar": "Apagar la luz por completo.",
            "brillo": "Ajustar el brillo de la luz.",
            "aclarar": "La frase no autoriza cambiar la luz.",
        },
    ),
    "argumentos": (
        "¿Está determinado el argumento necesario para esta operación?",
        {
            "suficiente": "La petición aporta el dato o permite resolverlo inequívocamente.",
            "falta_dato": "Falta el valor imprescindible para ejecutar.",
            "ambiguo": "Más de un valor es posible y se debe preguntar.",
        },
    ),
    "respuesta": (
        "¿Qué hace la persona ante la pregunta pendiente?",
        {
            "confirma": "Acepta el cambio concreto que se acaba de describir.",
            "rechaza": "Descarta el cambio o cancela la propuesta.",
            "aporta_dato": "Entrega el dato solicitado en la pregunta anterior.",
            "peticion_nueva": "Cambia de tema con una nueva petición.",
        },
    ),
    "fuente": (
        "¿Qué tipo de consulta pública solicita la persona?",
        {
            "reference": "Investigar un dato público estable o histórico.",
            "current": "Verificar un dato público vigente o cambiante.",
            "repeat": "Volver a consultar la pregunta pública del turno anterior.",
            "aclarar": "El tema público no es claro o es privado.",
        },
    ),
}
OPEN_ARGUMENTS = frozenset(
    {
        "lights.set",
        "timer.set",
        "shopping.add",
        "shopping.check",
        "memory.remember",
        "memory.list",
        "calendar.agenda",
        "math.calculate",
        "weather.current",
        "knowledge.search",
        "news.headlines",
        "stocks.quote",
    }
)
LIMIT_HEAD = 256
LIMIT_TOTAL = 1024


def state(
    peticion, *, pendiente=None, anterior=None, referentes=None, capacidades=None, propuesta=None
):
    data = {"peticion": peticion[:800]}
    for key, value in (
        ("pendiente", pendiente),
        ("turno_anterior", anterior),
        ("referentes", referentes),
        ("capacidades", capacidades),
        ("propuesta", propuesta),
    ):
        if value:
            data[key] = value
    return data


def serialize(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def spec(stage, options=None):
    text, defaults = QUESTIONS[stage]
    options = dict(defaults if options is None else options)
    if stage == "familia":
        options["varias"] = "La petición combina más de un servicio."
    options.setdefault("aclarar", "Falta información o ninguna opción se ajusta.")
    if not 2 <= len(options) <= 12 or len(set(options.values())) != len(options):
        raise ValueError(f"Menú inválido en {stage}: {len(options)} opciones")
    return {"type": "choice", "instructions": text, "criteria": options}



def baseline_job(data, stage, options=None):
    """The exact P3 rollout_p3.job baseline input; usable without the app."""
    question = spec(stage, options)
    return {"state": serialize(data), "question": question["instructions"], "options": question["criteria"]}


def baseline_state(text, available):
    """Fresh request, ordered real capabilities; previous turns are separate."""
    return state(text, capacidades=[family for family in FAMILIES if available.get(family)])


def baseline_catalogue(schemas, intents):
    available = {
        family: {tool: intents[tool] for tool in tools if tool in schemas}
        for family, tools in FAMILIES.items()
    }
    return {family: menu for family, menu in available.items() if menu}


async def baseline_route(data, available, ask):
    """One accepted cascade. The caller implements confidence and bounded recovery."""
    mode = await ask(data, "modo", None)
    if mode != "accion":
        return mode, None, None
    if not available:
        return mode, None, None
    family = await ask(data, "familia", {key: LABELS[key] for key in available})
    if family not in available:
        return mode, family, None
    operation = await ask(data, "operacion", available[family])
    return mode, family, operation if operation in available[family] else None


def encode_choice(tokenizer, text, question, descriptions):
    """Secuencia que consume el ONNX de Raspi, con las opciones sin prefijos."""

    def encode(value):
        return tokenizer.encode(value.replace("<mask>", " "), add_special_tokens=False).ids

    sep = tokenizer.token_to_id("<eos>")
    ids = [tokenizer.token_to_id("<bos>"), *encode("choice question: " + question), sep]
    markers = []
    option_tokens = []
    for value in descriptions:
        tokens = encode(" " + value)[:48]
        markers.append(len(ids))
        option_tokens.append(tuple(tokens))
        ids.extend([tokenizer.token_to_id("<mask>"), *tokens])
    ids.append(sep)
    content = encode(text)
    if len(set(option_tokens)) != len(markers):
        raise ValueError("Opciones colapsadas")
    if len(ids) > LIMIT_HEAD or len(ids) + len(content) >= LIMIT_TOTAL:
        raise ValueError("Pregunta o contexto fuera de presupuesto")
    return [*ids, *content, sep], markers
