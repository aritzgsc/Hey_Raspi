"""Mil búsquedas web y seiscientas consultas de noticias por la entrada de conversación, con índices HTTP reproducibles.

Ejecutar desde Aplicacion: python bench/search_matrix.py. No usa claves, modelos ni red.
"""

import asyncio
import re
import sys
import tempfile
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from unicodedata import normalize
from xml.etree import ElementTree as ET

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.memory.store import Store

# Afirmaciones de referencia para el ensayo. Los titulares son simulados.
CORPUS = {
    "barómetro": "El barómetro mide la presión atmosférica.",
    "telescopio": "El telescopio recoge luz de objetos lejanos.",
    "anemómetro": "El anemómetro mide la velocidad del viento.",
    "higrómetro": "El higrómetro mide la humedad del aire.",
    "sismógrafo": "El sismógrafo registra el movimiento del suelo.",
    "microscopio": "El microscopio amplía la imagen de objetos diminutos.",
    "radar": "El radar detecta objetos mediante ondas de radio.",
    "sonar": "El sonar utiliza sonido para detectar objetos bajo el agua.",
    "espectrómetro": "El espectrómetro permite analizar el espectro de una señal.",
    "cronómetro": "El cronómetro mide intervalos de tiempo.",
    "energía geotérmica": "La energía geotérmica aprovecha el calor interno de la Tierra.",
    "energía mareomotriz": "La energía mareomotriz aprovecha el movimiento de las mareas.",
    "energía solar": "La energía solar procede de la radiación del Sol.",
    "compostaje": "El compostaje transforma residuos orgánicos en abono.",
    "fotosíntesis": "La fotosíntesis convierte energía luminosa en energía química.",
    "polinización": "La polinización transporta polen hasta los órganos receptores de una planta.",
    "acuífero": "Un acuífero almacena y transmite agua subterránea.",
    "humedal": "Un humedal es un ecosistema cuyo suelo permanece inundado o saturado de agua.",
    "permafrost": "El permafrost permanece congelado durante al menos dos años consecutivos.",
    "glaciar": "Un glaciar es una masa de hielo que se desplaza por gravedad.",
    "imprenta": "La imprenta permite reproducir textos e imágenes sobre un soporte.",
    "litografía": "La litografía es un método de estampación basado en la repulsión entre agua y grasa.",
    "xilografía": "La xilografía utiliza una plancha de madera tallada para imprimir.",
    "cerámica": "La cerámica comprende objetos fabricados con arcilla y endurecidos por cocción.",
    "cartografía": "La cartografía estudia la elaboración y el uso de mapas.",
    "paleografía": "La paleografía estudia las escrituras antiguas.",
    "arqueología": "La arqueología investiga las sociedades humanas a través de sus restos materiales.",
    "lingüística": "La lingüística estudia el lenguaje humano.",
    "numismática": "La numismática estudia las monedas y las medallas.",
    "topografía": "La topografía representa las formas y detalles de un terreno.",
    "diodo": "Un diodo permite que la corriente circule preferentemente en un sentido.",
    "condensador": "Un condensador almacena energía en un campo eléctrico.",
    "transformador": "Un transformador transmite energía eléctrica entre circuitos por inducción.",
    "fibra óptica": "La fibra óptica transporta información mediante pulsos de luz.",
    "brújula": "La brújula indica la dirección del campo magnético terrestre.",
    "dinamo": "Una dinamo convierte energía mecánica en corriente eléctrica continua.",
    "engranaje": "Un engranaje transmite movimiento mediante ruedas dentadas.",
    "polea": "Una polea guía una cuerda o un cable mediante una rueda.",
    "palanca": "Una palanca transmite fuerzas al girar alrededor de un punto de apoyo.",
    "turbina": "Una turbina convierte la energía de un fluido en movimiento de rotación.",
}

WEB = [
    ("¿Qué es {t}?", "reference"),
    ("¿Qué significa {t}?", "reference"),
    ("Busca en la web: {t}", "reference"),
    ("Busca en internet {t}", "reference"),
    ("Dame información sobre {t}", "reference"),
    ("Puedes buscar información sobre {t}", "reference"),
    ("Investiga en la web: {t}", "reference"),
    ("¿Qué es {t}, por favor?", "reference"),
    ("Busca en la web: información técnica sobre {t}", "outage"),
    ("Búscame en internet información contrastada sobre {t}", "irrelevant"),
]
NEWS = [
    ("Noticias sobre {t}", "preferred"),
    ("Dime los titulares sobre {t}", "preferred"),
    ("Cuéntame las noticias sobre {t}, por favor", "preferred"),
    ("Dame noticias sobre {t} hoy", "index"),
    ("Noticias de hoy sobre {t}", "secondary"),
    ("Qué noticias hay esta semana sobre {t}", "index"),
    ("Titulares sobre {t} este mes", "secondary"),
    ("Noticias de ayer sobre {t}", "yesterday"),
    ("Novedades de {t} ayer", "yesterday"),
    ("Busca noticias sobre {t} en los últimos siete días", "index"),
    ("Las últimas noticias sobre {t}", "index"),
    ("Noticias de {t} este mes", "outage"),
    ("Noticias sobre {t} esta semana", "stale"),
    ("Noticias de ayer de {t}", "future"),
    ("Titulares acerca de {t}", "unrelated"),
]
TODAY = date(2026, 5, 20)


def fold(text):
    return normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()


def rss(rows):
    channel = ET.Element("channel")
    for title, description, url, publisher, day in rows:
        item = ET.SubElement(channel, "item")
        for key, value in {
            "title": title,
            "description": description,
            "link": url,
            "source": publisher,
            "pubDate": day.isoformat(),
        }.items():
            ET.SubElement(item, key).text = value
    return httpx.Response(
        200, content=b"<rss>" + ET.tostring(channel, encoding="utf-8") + b"</rss>"
    )


class Index:
    def __init__(self, topic, mode):
        self.topic, self.mode = topic, mode
        self.slug = fold(topic).replace(" ", "-")
        self.url = "https://example.org/" + self.slug
        self.headline = f"Jornada abierta sobre {topic}"
        self.publisher = ""

    def __call__(self, request):
        if self.mode == "outage":
            return httpx.Response(503)
        host, params = request.url.host, request.url.params
        searched = " ".join(params.get(k, "") for k in ("q", "gsrsearch", "titles"))
        found = bool(re.search(r"\b" + re.escape(fold(self.topic)) + r"\b", fold(searched)))
        if host.endswith("wikipedia.org"):
            pages = [
                {
                    "title": "Vídeo musical",
                    "fullurl": "https://example.org/disco",
                    "extract": "El disco de debut se grabó en directo.",
                }
            ]
            if found and self.mode == "reference":
                pages.append(
                    {
                        "title": self.topic.capitalize(),
                        "fullurl": self.url,
                        "extract": CORPUS[self.topic],
                    }
                )
            return httpx.Response(200, json={"query": {"pages": pages}})
        rows = [
            (
                "Inauguran el museo",
                "Programa cultural de la semana.",
                "https://example.org/museo",
                "Archivo",
                TODAY,
            )
        ]
        if host in {"feeds.bbci.co.uk", "feeds.elpais.com", "news.google.com"}:
            preferred = host == "feeds.bbci.co.uk"
            secondary = host == "feeds.elpais.com"
            if (
                self.mode == "preferred"
                and preferred
                or self.mode == "secondary"
                and secondary
                or self.mode in {"index", "yesterday", "stale", "future"}
                and found
            ):
                day = TODAY + timedelta(
                    days={"stale": -60, "future": 1, "yesterday": -1}.get(self.mode, 0)
                )
                self.publisher = (
                    "BBC Mundo" if preferred else "El País" if secondary else "Diario de prueba"
                )
                article = (self.headline, self.headline, self.url, self.publisher, day)
                rows += [article, (*article[:2], self.url + "?utm_source=copia", *article[3:])]
        return rss(rows)


def claim(value, *, rank="normal", qualifiers=None):
    return {
        "rank": rank,
        "qualifiers": qualifiers or {},
        "mainsnak": {"snaktype": "value", "datavalue": {"value": value}},
    }


def observation(number, unit, year=None, **kw):
    qualifiers = kw.pop("qualifiers", {})
    if year:
        qualifiers["P585"] = [{"datavalue": {"value": {"time": f"+{year}-01-01T00:00:00Z"}}}]
    return claim({"amount": f"+{number}", "unit": unit}, qualifiers=qualifiers, **kw)


async def relational_cases(engine, counts, errors, i):
    """Cuarenta pequeños archivos ficticios con entidades casi homónimas y datos incompatibles."""
    region = ("Vega", "Sierra", "Costa", "Valle", "Villa", "Isla", "Cuenca", "Laguna")[i % 8]
    color = ("Ámbar", "Índigo", "Ocre", "Cobalto", "Jade")[i // 8]
    place = f"{region} de {color}"
    tower, book, person = f"Torre de {place}", f"Crónicas de {place}", f"Inés de {place}"
    capital, currency, winner = f"Puerto de {place}", f"Florín de {color}", f"Equipo de {place}"
    cup, bridge = f"Copa de {place}", f"Puente de {place}"
    height, mass, population = 75 + i, 190 + i, 35000 + 17 * i
    building, moved = 1860 + i, 1950 + i
    # El orden de las afirmaciones del proveedor no indica su vigencia.
    data = {
        place: {
            "P36": [claim({"id": "Q9"}, qualifiers={"P582": [{}]}), claim({"id": "Q1"})],
            "P38": [claim({"id": "Q2"})],
            "P1082": [
                observation(population + 800, "1", 2016),
                observation(population, "1", 2023),
                observation(500, "1", 2024, qualifiers={"P518": [{}]}),
            ],
        },
        tower: {
            "P2048": [
                observation(height, "http://www.wikidata.org/entity/Q11573", rank="preferred"),
                observation(
                    310, "http://www.wikidata.org/entity/Q11573", qualifiers={"P582": [{}]}
                ),
            ]
        },
        f"Campana de {place}": {
            "P2067": [observation(mass, "http://www.wikidata.org/entity/Q11570")]
        },
        book: {"P50": [claim({"id": "Q3"})]},
        person: {"P19": [claim({"id": "Q1"})]},
        cup: {"P1346": [claim({"id": "Q4"})]},
        f"Antiguo {place}": {"P1082": [observation(250, "1")]},
    }
    labels = {
        "Q1": capital,
        "Q2": currency,
        "Q3": person,
        "Q4": winner,
        "Q9": "Puerto anterior",
    }
    document = f"https://example.org/archivo/{i}"

    def respond(request):
        params = request.url.params
        if request.url.host == "www.wikidata.org":
            if identifier := params.get("ids"):
                return httpx.Response(
                    200,
                    json={
                        "entities": {identifier: {"labels": {"es": {"value": labels[identifier]}}}}
                    },
                )
            title = params.get("titles", "")
            claims = data.get(title)
            return httpx.Response(
                200,
                json={"entities": {"Q800": {"id": "Q800", "claims": claims}} if claims else {}},
            )
        if request.url.host == "es.wikipedia.org":
            request_title = params.get("gsrsearch", "")
            pages = []
            if fold(request_title) == fold(bridge):
                pages = [
                    {
                        "title": bridge,
                        "fullurl": document,
                        "extract": f"El proyecto fue aprobado en {building - 15}. "
                        f"El {bridge} se inauguró el 14 de mayo de {building}. "
                        f"El monumento de la plaza se trasladó en {moved}.",
                    }
                ]
            if fold(request_title) == fold(tower):
                pages = [
                    {
                        "title": tower,
                        "fullurl": document,
                        "extract": f"La galería de {place} está en el barrio sur. "
                        f"La {tower} se encuentra en el distrito norte, cerca del río.",
                    }
                ]
            return httpx.Response(200, json={"query": {"pages": pages}})
        return httpx.Response(503)

    engine.internet.transport = httpx.MockTransport(respond)
    scenarios = [
        (f"¿Cuál es la capital de {place}?", capital, "#P36"),
        (f"¿Cuál es la moneda de {place}?", currency, "#P38"),
        (f"¿Quién escribió {book}?", person, "#P50"),
        (f"¿Dónde nació {person}?", capital, "#P19"),
        (f"¿Quién ganó {cup}?", winner, "#P1346"),
        (f"¿Cuántos habitantes tiene {place}?", f"{population} habitantes (2023)", "#P1082"),
        (f"¿Cuál es la población de {place}?", f"{population} habitantes (2023)", "#P1082"),
        (f"¿Cuánto mide la {tower}?", f"{height} m", "#P2048"),
        (f"¿Cuál es la altura de la {tower}?", f"{height} m", "#P2048"),
        (f"¿Cuánto pesa la Campana de {place}?", f"{mass} kg", "#P2067"),
        (f"¿Dónde se encuentra la {tower}?", "distrito norte", document),
        (f"¿Cuándo se inauguró el {bridge}?", f"14 de mayo de {building}", document),
        (f"¿Cuántos habitantes tiene Antiguo {place}?", None, None),
        (f"¿Quién escribió Notas de {place}?", None, None),
        (f"Busca en la web: ¿Cuál es la moneda de Nuevo {place}?", None, None),
    ]
    for prompt, expected, suffix in scenarios:
        result = await engine.handle(Identity("archivo", "member", "web"), prompt)
        urls = [row["url"] for row in result.get("sources", [])]
        counts["web.search"] += 1
        if expected is None:
            valid = result["state"] == "UNAVAILABLE" and not urls
        else:
            valid = (
                result["state"] == "APPLIED"
                and expected in result["out"]
                and urls
                and urls[0].endswith(suffix)
            )
        if not valid or not result["results"] or result["results"][0]["name"] != "web.search":
            errors.append((prompt, "archivo", result["state"], result["out"][:140], urls[:1]))


async def check():
    errors, counts = [], Counter()
    with tempfile.TemporaryDirectory() as directory:
        store = Store(Path(directory) / "ensayo.sqlite")
        try:
            engine = Engine(store, SimulatedGateway())
            engine.internet.today = lambda: TODAY
            for topic in CORPUS:
                for question, mode in WEB + NEWS:
                    news = (question, mode) in NEWS
                    fixture = Index(topic, mode)
                    engine.internet.transport = httpx.MockTransport(fixture)
                    prompt = question.format(t=topic)
                    result = await engine.handle(Identity("pruebas", "member", "web"), prompt)
                    urls = [row["url"] for row in result.get("sources", [])]
                    state, answer = result["state"], result["out"]
                    tool = "news.headlines" if news else "web.search"
                    valid = result["results"] and result["results"][0]["name"] == tool
                    if mode in {"outage", "stale", "future", "irrelevant", "unrelated"}:
                        valid = valid and state == "UNAVAILABLE" and not urls
                    elif news:
                        expected = TODAY - timedelta(days=mode == "yesterday")
                        valid = (
                            valid
                            and state == "APPLIED"
                            and urls == [fixture.url]
                            and fixture.headline in answer
                            and expected.strftime("%d/%m/%Y") in answer
                            and fixture.publisher in answer
                        )
                    else:
                        valid = (
                            valid
                            and state == "APPLIED"
                            and urls[0:1] == [fixture.url]
                            and CORPUS[topic].rstrip(".") in answer
                        )
                    counts[tool] += 1
                    if not valid:
                        errors.append((prompt, mode, state, answer[:140], urls[:1]))
            for archive in range(40):
                await relational_cases(engine, counts, errors, archive)
        finally:
            store.close()
    for row in errors[:12]:
        print(*row, sep=" | ")
    print(f"{sum(counts.values()) - len(errors)}/{sum(counts.values())} correctas. {dict(counts)}")
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(check()))
