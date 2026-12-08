"""Interpretación del periodo solicitado y lectura del índice HTML sin credenciales."""

import re
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlparse

from heyraspi.core.router import action_text, news_request


def search_topic(query: str) -> str:
    """Quita solo la ventana de publicación; cifras como «Apolo 11» siguen siendo anclas."""
    text = topic_query(query)
    return (
        " ".join(
            re.sub(
                r"\b(?:(?:durante|de|en) (?:los |las )?)?(?:(?:las? |los )?[uú]ltim[ao]s "
                r"(?:24 horas|(?:7|siete|30|treinta) d[ií]as)|esta semana|este mes|ayer|hoy)\b",
                " ",
                text,
                flags=re.I,
            ).split()
        )
        or text
    )


def freshness_days(query: str) -> int | None:
    plain = action_text(query)
    for days, pattern in [
        (2, r"\bayer\b"),
        (30, r"\bultimos (?:30|treinta) dias\b"),
        (1, r"\b(?:hoy|ultimas 24 horas|ultima hora)\b"),
        (7, r"\b(?:esta semana|ultimos (?:siete|7) dias|ultimas noticias|noticias recientes)\b"),
        (31, r"\b(?:este mes|ultimo mes|reciente[s]?|actualidad)\b"),
        (365, r"\b(?:actual(?:mente)?|ahora|ultima version|mas reciente)\b"),
    ]:
        if re.search(pattern, plain):
            return days
    if re.search(
        r"\bquien es (?:el |la )?(?:presidente|presidenta|primer ministro|alcalde|alcaldesa|director|directora|ceo)\b",
        plain,
    ):
        return 365
    return None


def in_period(query: str, stamp: date | None, today: date, days: int) -> bool:
    if stamp is None or stamp > today:
        return False
    plain = action_text(query)
    earliest = today - timedelta(days=days)
    if re.search(r"\bayer\b", plain):
        return stamp == today - timedelta(days=1)
    if re.search(r"\bultimos (?:7|siete|30|treinta) dias\b", plain):
        earliest += timedelta(days=1)
    if re.search(r"\bhoy\b", plain):
        earliest = today
    elif "esta semana" in plain:
        earliest = today - timedelta(days=today.weekday())
    elif "este mes" in plain:
        earliest = today.replace(day=1)
    return stamp >= earliest


def published_day(value: str) -> date | None:
    try:
        try:
            dt = datetime.fromisoformat(value)
        except ValueError:
            dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            return dt.date()
        return dt.astimezone().date()
    except (ValueError, TypeError, OverflowError):
        return None


class SearchLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []
        self.field = ""
        self.tag = ""

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        classes = (fields.get("class") or "").split()
        if "result__a" in classes:
            url = fields.get("href") or ""
            parsed = urlparse(url)
            if parsed.path == "/l/" and parsed.hostname in {
                None,
                "duckduckgo.com",
                "www.duckduckgo.com",
                "html.duckduckgo.com",
            }:
                url = parse_qs(parsed.query).get("uddg", [""])[0]
            url = urljoin("https://duckduckgo.com", url) if url.startswith("//") else url
            self.rows.append(
                {
                    "url": url,
                    "title": "",
                    "snippet": "",
                    "date": "",
                    "publisher": urlparse(url).hostname or "",
                }
            )
            self.field, self.tag = "title", tag
        elif "result__snippet" in classes and self.rows:
            self.field, self.tag = "snippet", tag

    def handle_data(self, data):
        if self.field:
            self.rows[-1][self.field] += data

    def handle_endtag(self, tag):
        if tag == self.tag:
            self.field = self.tag = ""


class YahooResults(HTMLParser):
    """Lee únicamente las tarjetas orgánicas, con su enlace al medio y su descripción."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self.depth = 0
        self.heading = False
        self.summary_depth = 0
        self.row = {}

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        classes = (fields.get("class") or "").split()
        if tag == "div" and "algo-sr" in classes:
            self.depth = 1
            self.row = {"url": "", "title": "", "snippet": "", "date": "", "publisher": ""}
            self.heading = False
            self.summary_depth = 0
        elif self.depth:
            if tag == "div":
                self.depth += 1
                if "compText" in classes:
                    self.summary_depth = self.depth
            elif tag == "h3":
                self.heading = True
            elif tag == "a" and self.heading:
                self.row["url"] = fields.get("href") or ""
                self.row["title"] = fields.get("aria-label") or ""

    def handle_data(self, data):
        if self.summary_depth:
            self.row["snippet"] += data

    def handle_endtag(self, tag):
        if self.depth and tag == "div":
            if self.depth == self.summary_depth:
                self.summary_depth = 0
            self.depth -= 1
            if not self.depth and self.row["url"] and self.row["title"]:
                parsed = urlparse(self.row["url"])
                if (
                    parsed.scheme in {"http", "https"}
                    and parsed.hostname
                    and not parsed.hostname.endswith(".yahoo.com")
                ):
                    self.row["publisher"] = parsed.hostname
                    self.row["snippet"] = " ".join(self.row["snippet"].split())[:840]
                    self.rows.append(self.row)
        if tag == "h3":
            self.heading = False


# El mismo vocabulario guía la reformulación y la selección del pasaje.
# La entidad siempre procede de la petición, nunca de una lista de respuestas.
_ATTRIBUTES = [
    (
        r"cu[aá]ndo naci[oó]|en qu[eé] (?:a[ñn]o|fecha) naci[oó]",
        "nacimiento",
        r"\b(?:naci[oó]|nacimiento|nacid[oa])\b",
    ),
    (
        r"d[oó]nde naci[oó]|en qu[eé] (?:pa[ií]s|ciudad|provincia|lugar) naci[oó]",
        "lugar de nacimiento",
        r"\b(?:naci[oó]|nacimiento|nacid[oa])\b",
    ),
    (
        r"cu[aá]ntos (?:kil[oó]metros|metros|cent[ií]metros) (?:mide|tiene de largo|recorre)|"
        r"qu[eé] longitud tiene|cu[aá]l es la longitud de",
        "longitud",
        r"\b(?:longitud|mide|recorre|largo|extensi[oó]n)\b",
    ),
    (
        r"cu[aá]nto mide|cu[aá]l es la altura de",
        "altura",
        r"\b(?:altura|altitud|mide|metros de alto|metros de altura)\b",
    ),
    (r"cu[aá]nto pesa|cu[aá]l es (?:el peso|la masa) de", "peso", r"\b(?:pesa|peso|masa)\b"),
    (
        r"cu[aá]nto dura|cu[aá]l es la duraci[oó]n de",
        "duración",
        r"\b(?:duracion|dura|tarda|periodo)\b",
    ),
    (
        r"cu[aá]ntos habitantes tiene|cu[aá]l es la poblaci[oó]n de",
        "habitantes población",
        r"\b(?:habitantes|poblacion|residentes)\b",
    ),
    (
        r"qui[eé]n (?:escribi[oó]|es el autor de|es la autora de)",
        "autor",
        r"\b(?:autor[a]?|escrit[oa]|escribio|obra de)\b",
    ),
    (
        r"qui[eé]n (?:fund[oó]|cre[oó]|invent[oó]|dise[ñn][oó])",
        "creación",
        r"\b(?:fundad[oa]|fundador[a]?|diseñad[oa]|disenad[oa]|inventor[a]?|inventad[oa]|cread[oa])\b",
    ),
    (
        r"cu[aá]ndo se inaugur[oó]|en qu[eé] a[ñn]o se inaugur[oó]",
        "inauguración",
        r"\b(?:inaugur\w+|abri[oó])\b",
    ),
    (
        r"d[oó]nde (?:est[aá]|se encuentra|se ubica)",
        "ubicación",
        r"\b(?:situad[oa]|ubicad[oa]|localizad[oa]|se encuentra|se situa|esta en|se extiende|se localiza)\b",
    ),
]


def attribute_request(query: str) -> tuple[str, str, str] | None:
    for question, keyword, signal in _ATTRIBUTES:
        match = re.fullmatch(
            rf"(?:{question})\s+(?:(?:el|la|los|las|un|una)\s+)?(.+)",
            query.strip(" ¿?¡!."),
            re.I,
        )
        if match:
            return match[1], keyword, signal
    return None


def biography_request(query: str) -> tuple[str, str] | None:
    """Distingue una descripción de entidad de una relación con otra persona."""
    text = query.strip(" ¿?¡!.")
    if spouse := re.fullmatch(
        r"qui[eé]n es (?:el |la |su )?(?:actual )?(?:marido|espos[oa]|c[oó]nyuge) de\s+(.+)",
        text,
        re.IGNORECASE,
    ):
        return "spouse", spouse[1]
    if identity := re.fullmatch(r"qui[eé]n (?:es|fue)\s+([^,:;!?]+)", text, re.IGNORECASE):
        subject = identity[1].strip()
        if subject and subject.split()[0].casefold() not in {
            "el",
            "la",
            "los",
            "las",
            "un",
            "una",
            "mi",
            "tu",
            "su",
            "ese",
            "esa",
        }:
            return "identity", subject
    return None


def reference_subject(query: str) -> str | None:
    """Tema de una pregunta explicativa. Conserva el original para evaluar la respuesta."""
    match = re.fullmatch(
        r"(?:qu[ée] (?:es|son|significa)|para qu[ée] (?:sirve[n]?|se (?:usa[n]?|utiliza[n]?))|"
        r"c[oó]mo (?:funciona[n]?|se (?:usa[n]?|forma[n]?|produce[n]?|genera[n]?))|en qu[ée] consiste[n]?|"
        r"(?:dame |busca )?(?:informaci[oó]n|datos) (?:sobre|acerca de)|"
        r"por qu[eé] (?:se (?:forman?|producen?|generan?)|ocurren?|existen?)|"
        r"(?:cu[eé]ntame|h[aá]blame) (?:sobre|de))\s+(?:(?:el|la|los|las|un|una)\s+)?(.+)",
        query.strip(" ¿?¡!."),
        re.I,
    )
    return re.sub(r"[, ]+por favor$", "", match[1], flags=re.I) if match else None


def topic_query(query: str) -> str:
    text = query.strip(" ¿?¡!.")
    request = news_request(text)
    if request and request.args.get("topic"):
        return request.args["topic"]
    news = re.fullmatch(
        r"(?:qu[ée] (?:noticias|novedades) hay|(?:dame |busca )?(?:noticias|novedades))"
        r"(?: (?:hoy|esta semana|este mes|recientes|actuales))? (?:sobre|de|acerca de) (.+)",
        text,
        re.I,
    )
    return news[1] if news else text
