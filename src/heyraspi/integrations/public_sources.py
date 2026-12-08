"""Resuelve cargos españoles desde directorios y comunicados oficiales vigentes."""

import asyncio
import json
import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from heyraspi.core.router import action_text

MONCLOA = "https://www.lamoncloa.gob.es"
ROSTER = MONCLOA + "/gobierno/composiciondelgobierno/Paginas/index.aspx"
ACTIVITY = MONCLOA + "/presidente/actividades/Paginas/index.aspx"
BOE = "https://www.boe.es"
PORTFOLIO = re.compile(
    r"(?:dime |busca |averigua )?(?:quien (?:es|ejerce como) (?:el |la )?)?"
    r"(?:actual )?ministr[oa](?: actual)? (?:de |del |para )"
    r"([a-z ]{2,82}?)(?: (?:en|de) espana| espana)?(?: (?:actual|actualmente|hoy))?"
)
TRANSITION = re.compile(
    r"\banuncia que (.{3,90}?) (?:asumirá|asume|asumió) "
    r"(?:de forma (?:transitoria|temporal) |provisionalmente )"
    r"(?:la gestión d(?:el|e) |el )Ministerio de ([^,.]{2,120})",
    re.IGNORECASE,
)
OFFICE_WORDS = {"el", "la", "los", "las", "de", "del", "para", "y", "en"}


def portfolio(query: str) -> set[str]:
    text = action_text(query)
    match = PORTFOLIO.fullmatch(text)
    if match and not re.search(r"\b(?:dime|busca|enciende|apaga|tambien|luego)\b", match[1]):
        return set(match[1].split()) - OFFICE_WORDS
    return set()


class Directory(HTMLParser):
    def __init__(self):
        super().__init__()
        self.members: list[dict[str, str]] = []
        self.links: list[tuple[str, str]] = []
        self.member: dict[str, str] | None = None
        self.anchor: str | None = None
        self.anchor_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if attributes.get("typeof") == "Person" and attributes.get("property") == "member":
            self.member = {}
            self.members.append(self.member)
        if self.member is not None and tag == "meta":
            key = attributes.get("property")
            if key in {"name", "jobTitle", "url"} and attributes.get("content"):
                self.member[key] = attributes["content"]
        if tag == "a":
            href = attributes.get("href") or ""
            self.anchor = href if "/presidente/actividades/paginas/" in href.lower() else None
            self.anchor_text = []

    def handle_endtag(self, tag):
        if tag == "li":
            self.member = None
        if tag == "a" and self.anchor:
            text = " ".join("".join(self.anchor_text).split())
            self.links.append((self.anchor, text))
            self.anchor = None

    def handle_data(self, data):
        if self.anchor is not None:
            self.anchor_text.append(data)


def official_url(origin: str, value: str) -> str | None:
    url = urljoin(origin, value)
    parsed = urlsplit(url)
    return url if parsed.scheme == "https" and parsed.netloc == urlsplit(origin).netloc else None


def candidate_date(url: str) -> date | None:
    match = re.search(r"/(\d{4})/(\d{2})(\d{2})(\d{2})-", urlsplit(url).path)
    if not match or match[1][-2:] != match[4]:
        return None
    try:
        return date(int(match[1]), int(match[3]), int(match[2]))
    except ValueError:
        return None


def decrees(value):
    if isinstance(value, list):
        for item in value:
            yield from decrees(item)
    elif isinstance(value, dict):
        if isinstance(value.get("titulo"), str) and isinstance(value.get("url_html"), str):
            yield value
        for item in value.values():
            if isinstance(item, (list, dict)):
                yield from decrees(item)


async def resolve_office(terms: set[str], transport, today: date, fetch) -> dict:
    async def load(url, **kwargs):
        try:
            async with asyncio.timeout(3.0):
                return await fetch(url, transport=transport, **kwargs)
        except (httpx.HTTPError, OSError, TimeoutError, ValueError):
            return b""

    # Estas fuentes se consultan en paralelo. La comparación se hace sobre el cargo, no el nombre.
    async def directory(url):
        data = await load(url)
        parsed = Directory()
        parsed.feed(data.decode("utf-8", errors="replace"))
        return parsed

    members, activity = await asyncio.gather(directory(ROSTER), directory(ACTIVITY))

    roster = []
    for member in members.members:
        role = member.get("jobTitle", "")
        person = member.get("name", "")
        match = re.search(r"\bministr[oa] (?:de |del |para )(.*)", action_text(role))
        if match and terms <= set(re.findall(r"\w+", match[1])) and person:
            roster.append((member, role, person))

    transitions = []
    for href, title in activity.links:
        source_url = official_url(MONCLOA, href)
        match = TRANSITION.search(title)
        published = candidate_date(source_url) if source_url else None
        if (
            match
            and published
            and source_url
            and 0 <= (today - published).days <= 30
            and terms <= set(action_text(match[2]).split())
        ):
            transitions.append((published, source_url, match[1], match[2]))
    if transitions:
        published, url, person, office = max(transitions)
        raw = await load(
            BOE + "/datosabiertos/api/boe/sumario/" + published.strftime("%Y%m%d"),
            headers={"Accept": "application/json"},
        )
        boe_item = None
        try:
            for item in decrees(json.loads(raw)):
                title = action_text(item["titulo"])
                link = official_url(BOE, item["url_html"])
                if (
                    link
                    and title.startswith("real decreto ")
                    and ("despacho ordinario" in title and terms <= set(title.split()))
                ):
                    boe_item = {
                        "title": item["titulo"],
                        "url": link,
                        "publisher": "BOE",
                        "date": published.isoformat(),
                    }
                    break
        except (ValueError, TypeError):
            pass
        dated = f"{published.day}/{published.month}/{published.year}"
        sources = [
            {
                "title": f"Comunicado sobre el Ministerio de {office}",
                "url": url,
                "publisher": "La Moncloa",
                "date": published.isoformat(),
            }
        ]
        if boe_item:
            sources.append(boe_item)
            text = (
                f"{person} está al frente del Ministerio de {office} de forma interina. "
                f"La Moncloa anunció el relevo el {dated} y ese día se publicó el decreto en el BOE."
            )
        else:
            text = (
                f"La Moncloa anunció el {dated} que {person} asumiría de forma temporal "
                f"el Ministerio de {office}. Me falta confirmar el decreto."
            )
        return {"state": "APPLIED", "text": text, "verified_fact": True, "sources": sources}

    if len(roster) == 1:
        member, role, person = roster[0]
        url = official_url(MONCLOA, member.get("url", ROSTER)) or ROSTER
        text = f"{person} figura en la composición del Gobierno como {role}."
        return {
            "state": "APPLIED",
            "text": text,
            "verified_fact": True,
            "sources": [{"title": role, "url": url, "publisher": "La Moncloa"}],
        }

    text = (
        "¿A qué ministerio te refieres exactamente?"
        if roster
        else "No he podido confirmar el titular de ese ministerio en las fuentes oficiales."
    )
    return {"state": "NEEDS_INPUT" if roster else "UNAVAILABLE", "text": text, "sources": []}


IREKIA = "https://www.irekia.euskadi.eus"
PUBLIC_DIRECTORY = IREKIA + "/es/politicians"


class LeadershipDirectory(HTMLParser):
    """Extrae cada pareja nombre/cargo, conservando el límite de su ficha."""

    def __init__(self):
        super().__init__()
        self.records: list[dict[str, str]] = []
        self.current: dict[str, str] | None = None
        self.div_depth = 0
        self.field: str | None = None
        self.field_tag: str | None = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = set(attributes.get("class", "").split())
        if tag == "div":
            if self.current is not None:
                self.div_depth += 1
            elif "politician" in classes:
                self.current = {}
                self.div_depth = 1
        if self.current is not None:
            if tag == "a" and "name" in classes:
                self.current["url"] = attributes.get("href", "")
                self.field, self.field_tag = "name", "a"
            elif tag == "div" and "position" in classes:
                self.field, self.field_tag = "role", "div"

    def handle_data(self, data):
        if self.current is not None and self.field:
            self.current[self.field] = self.current.get(self.field, "") + data

    def handle_endtag(self, tag):
        if tag == self.field_tag:
            self.field = self.field_tag = None
        if tag == "div" and self.current is not None:
            self.div_depth -= 1
            if self.div_depth == 0:
                row = {key: " ".join(value.split()) for key, value in self.current.items()}
                if row.get("name") and row.get("role"):
                    self.records.append(row)
                self.current = None


async def resolve_organization(acronym: str, transport=None) -> dict | None:
    from datetime import UTC, datetime
    from difflib import SequenceMatcher, get_close_matches

    from heyraspi.integrations.internet import fetch

    try:
        async with asyncio.timeout(4):
            raw = await fetch(PUBLIC_DIRECTORY, transport=transport)
        parsed = LeadershipDirectory()
        parsed.feed(raw.decode("utf-8", errors="replace"))
    except (httpx.HTTPError, ValueError, OSError, TimeoutError):
        return None
    candidates: dict[str, list[dict]] = {}
    for row in parsed.records:
        role = action_text(row["role"])
        if not re.search(r"\b(?:director|directora|presidente|presidenta|responsable)\b", role):
            continue
        match = re.search(r"\b(?:de|del|en) ([a-z]{3,8})$", role)
        if match:
            candidates.setdefault(match[1].upper(), []).append(row)
    selected = candidates.get(acronym)
    retrieved = datetime.now(UTC).isoformat()
    if not selected:
        similar = get_close_matches(acronym, list(candidates), n=2, cutoff=0.5)
        if similar and (
            len(similar) == 1
            or SequenceMatcher(None, acronym, similar[0]).ratio()
            - SequenceMatcher(None, acronym, similar[1]).ratio()
            >= 0.15
        ):
            return {
                "state": "NEEDS_INPUT",
                "text": f"¿Te refieres a {similar[0]}? He encontrado esa sigla en el directorio oficial; confirma o escribe el nombre completo.",
                "sources": [
                    {
                        "title": "Directorio de cargos públicos de Irekia",
                        "url": PUBLIC_DIRECTORY,
                        "publisher": "Gobierno Vasco",
                    }
                ],
                "query_resolution": {"heard": acronym, "suggested": similar[0]},
            }
        return None
    unique = {(row["name"], row["role"]): row for row in selected}
    if len(unique) != 1:
        return {
            "state": "NEEDS_INPUT",
            "text": f"He encontrado varios cargos de {acronym}. ¿Preguntas por la dirección general o por otra área?",
            "sources": [
                {
                    "title": "Directorio de cargos públicos de Irekia",
                    "url": PUBLIC_DIRECTORY,
                    "publisher": "Gobierno Vasco",
                }
            ],
        }
    row = next(iter(unique.values()))
    url = official_url(IREKIA, row.get("url", "")) or PUBLIC_DIRECTORY
    return {
        "state": "APPLIED",
        "verified_fact": True,
        "text": f"Según el directorio oficial de Irekia, {row['name']} figura como {row['role']}.",
        "sources": [
            {
                "title": row["role"],
                "url": url,
                "publisher": "Gobierno Vasco · Irekia",
                "retrieved_at": retrieved,
            }
        ],
        "query_resolution": {"organization": acronym},
        "evidence": {
            "method": "official_directory",
            "retrieved_at": retrieved,
            "response_cached": False,
        },
    }
