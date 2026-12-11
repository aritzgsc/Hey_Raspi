"""Lecturas externas acotadas, con procedencia y sin ejecución del contenido recibido."""

import asyncio
import json
import re
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from html import unescape
from unicodedata import normalize
from urllib.parse import parse_qsl, urlencode, urlparse

import httpx

from heyraspi.core.router import action_text
from heyraspi.integrations.public_sources import portfolio, resolve_office
from heyraspi.integrations.search_query import (
    SearchLinks,
    YahooResults,
    attribute_request,
    freshness_days,
    in_period,
    published_day,
    reference_subject,
    search_topic,
    topic_query,
)
from heyraspi.integrations.structured_facts import relation, structured_fact
from heyraspi.integrations.weather import weather
from heyraspi.preferences import personal_preferences, preferences
from heyraspi.secrets import Vault


async def fetch(
    url: str, *, params=None, headers=None, transport=None, limit=900_000, redirects=()
) -> bytes:
    async with httpx.AsyncClient(timeout=9, trust_env=False, transport=transport) as client:
        for _ in range(3):
            async with client.stream("GET", url, params=params, headers=headers) as response:
                if redirects and response.is_redirect:
                    target = response.url.join(response.headers["location"])
                    if (
                        target.scheme != "https"
                        or target.host not in redirects
                        or target.userinfo
                        or target.port not in {None, 443}
                    ):
                        raise ValueError("Redirección fuera del índice")
                    url, params = str(target), None
                    continue
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(data) + len(chunk) > limit:
                        raise ValueError("La fuente excede el tamaño permitido")
                    data.extend(chunk)
                return bytes(data)
    raise ValueError("Demasiadas redirecciones en el índice")


def words(value: str) -> set[str]:
    plain = normalize("NFKD", value.casefold()).encode("ascii", "ignore").decode("ascii")
    return set(re.findall(r"[a-z0-9]{2,}", plain)) - {
        "que",
        "el",
        "al",
        "la",
        "le",
        "de",
        "un",
        "en",
        "se",
        "lo",
        "me",
        "te",
        "es",
        "su",
        "ha",
        "he",
        "si",
        "mi",
        "tu",
        "no",
        "is",
        "of",
        "to",
        "an",
        "it",
        "in",
        "quien",
        "como",
        "cual",
        "sobre",
        "con",
        "del",
        "los",
        "las",
        "the",
        "who",
        "what",
    }


def search_terms(value: str) -> set[str]:
    return words(value) - {
        "actual",
        "actualmente",
        "ahora",
        "averigua",
        "busca",
        "busqueda",
        "cuando",
        "cual",
        "dato",
        "dime",
        "directora",
        "director",
        "esta",
        "esto",
        "fue",
        "hace",
        "hoy",
        "informacion",
        "jefe",
        "jefa",
        "ministro",
        "ministra",
        "ocupa",
        "para",
        "por",
        "quienes",
        "sabe",
        "son",
        "soy",
        "una",
        "unos",
        "viene",
        "quiero",
        "llego",
        "llegaron",
        "acerca",
        "internet",
        "puedes",
        "podrias",
        "favor",
        "explica",
        "explicame",
        "fundo",
    }


ACRONYM_LOOKUP = re.compile(
    r"(?:quien es (?:el |la )?)?(?:actual )?(?:director|directora|rector|rectora|responsable)(?: general| gerente)?"
    r" (?:de |del |de la )([a-z]{3,8})"
)
PRIVATE_DATA = re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|\b(?:\+34[ -]?)?[67](?:[ -]?\d){8}\b")


def attribute_passage(query: str, content: str) -> str:
    request = attribute_request(query)
    if not request:
        return ""
    subject, keyword, signal = request
    parts = re.split(r"(?<=[.!?])\s+|\n+", content.replace("\u200b", ""))
    matches = []
    for pos, sentence in enumerate(parts):
        sentence = sentence.strip()
        if not 25 <= len(sentence) <= 650 or not re.search(signal, action_text(sentence)):
            continue
        if keyword == "inauguración" and not dated_passages(query, sentence):
            continue
        if keyword == "longitud" and not re.search(
            r"\b\d[\d., ]*\s*(?:km|cm|m|kilometros?|centimetros?|metros?)\b", action_text(sentence)
        ):
            continue
        if keyword in {
            "longitud",
            "altura",
            "peso",
            "duración",
            "habitantes población",
            "inauguración",
        }:
            if not re.search(r"\d", sentence):
                continue
        if keyword == "inauguración" and (
            day := re.search(r"\b\d{1,2} de " + _MONTH + r" de \d{4}\b", action_text(sentence))
        ):
            direct = re.search(
                r"(?:inauguraci[oó]n|se inaugur[oó]|inaugurad[oa])(?: oficial)? (?:el |en )?"
                + re.escape(day[0]),
                sentence,
                re.I,
            )
            if direct:
                return sentence.split(",", 1)[0] if direct.end() <= sentence.find(",") else sentence
        subject_terms = search_terms(subject)
        if keyword in {"altura", "peso"} and re.search(
            r"\b(?:era|fue|entonces|originalmente|mas tarde|posteriormente|antiguamente)\b",
            action_text(sentence),
        ):
            continue
        if keyword == "ubicación" and not subject_terms <= words(sentence):
            continue
        matches.append((len(subject_terms & words(sentence)), -pos, sentence))
    return max(matches)[2] if matches else ""


def relevant_passage(query: str, content: str) -> str:
    if matched := attribute_passage(query, content):
        return matched
    terms = search_terms(query)
    fragments = [
        part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", content) if len(part.strip()) >= 24
    ]
    scored = [(len(terms & search_terms(fragment)), pos) for pos, fragment in enumerate(fragments)]
    if not scored:
        return ""
    score, pos = max(scored, key=lambda row: (row[0], -row[1]))
    if not score:
        return ""
    return " ".join(fragments[max(0, pos - 1) : pos + 2])[:1200]


def normalize_lookup(query: str) -> str:
    letters = {
        "a": "a",
        "be": "b",
        "ce": "c",
        "de": "d",
        "e": "e",
        "efe": "f",
        "ge": "g",
        "hache": "h",
        "i": "i",
        "jota": "j",
        "ka": "k",
        "ele": "l",
        "eme": "m",
        "ene": "n",
        "o": "o",
        "pe": "p",
        "cu": "q",
        "erre": "r",
        "ese": "s",
        "te": "t",
        "u": "u",
        "uve": "v",
        "dobleuve": "w",
        "equis": "x",
        "ygriega": "y",
        "zeta": "z",
    }
    letters.update({letter: letter for letter in "abcdefghijklmnopqrstuvwxyz"})
    text = action_text(query)
    split = re.fullmatch(r"(.+? (?:de|del|de la) )([a-z .,-]+)", text)
    if split:
        pieces = re.findall(r"[a-z]+", split[2])
        if 2 <= len(pieces) <= 8 and all(part in letters for part in pieces):
            return split[1] + "".join(letters[part] for part in pieces).upper()
    return query


def short_organization(query: str) -> str | None:
    match = ACRONYM_LOOKUP.fullmatch(action_text(normalize_lookup(query)))
    return match[1].upper() if match else None


def direct_question(query: str) -> bool:
    text = action_text(query)
    text = re.sub(r"^(?:(?:oye|hey|hola) )?raspi[, ]+", "", text)
    return bool(
        len(text) < 140
        and re.fullmatch(r"[a-z0-9 ñ'-]+", text)
        and (
            attribute_request(query)
            or relation(query)
            or re.match(
                r"(?:que diferencia hay entre|en que se diferencian|compara|diferencias? entre) ",
                text,
            )
            or re.match(
                r"(?:(?:me )?puedes? explicar(?:me)?|dime (?:que es|que son|que significa)|explica(?:rme|me)?|define|describe|como funciona[n]?|para que (?:sirve[n]?|se utiliza[n]?)|por que|cuanto (?:mide|pesa|dura)|cuantos habitantes tiene|en que consiste[n]?|que significa|quien (?:es|fue|gano)|quienes (?:son|fueron)|que (?:es|son|noticias hay|novedades hay)|cual es (?:la capital|la ultima version|el ultimo|la poblacion)|cuando (?:llego|llegaron|nacio|ocurrio|se fundo)) ",
                text,
            )
        )
        and not re.search(
            r"\b(?:mi|mis|nuestro|nuestra|tus|tu|casa|recuerdos|temporizador|raspi|contrasena|usuario|enciende|apaga|pon|busca|haz|luego|ademas)\b",
            text,
        )
        and not re.search(
            r"\b(?:y (?:dime|apaga|enciende|pon|borra|reproduce)|tengo|tienes|tengamos)\b", text
        )
        and not PRIVATE_DATA.search(query)
    )


_MONTH = (
    r"(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)"
)
EVIDENCE_DATE = re.compile(r"\b(?:\d{1,2} de " + _MONTH + r"(?: de \d{4})?|(?:1\d{3}|20\d{2}))\b")


DATED_EVENTS = {
    "llego": r"llego|llegaron|aterrizo|aterrizaron|alunizo|alunizaron",
    "llegaron": r"llego|llegaron|aterrizo|aterrizaron|alunizo|alunizaron",
    "nacio": r"nacio|nacimiento",
    "se inauguro": r"inaugurad[oa]|se inauguro|inauguracion",
    "se fundo": r"se fundo|fundad[oa]|fundacion|se inauguro|inauguro|inauguracion",
    "abrio al publico": r"abrio al publico|abiert[oa] al publico|apertura al publico",
}


def dated_passages(query: str, content: str) -> list[str] | None:
    """Frases que relacionan el suceso solicitado con una fecha de la fuente."""
    text = action_text(query)
    event = next(
        (
            pattern
            for ask, pattern in DATED_EVENTS.items()
            if text.startswith("cuando " + ask + " ")
        ),
        None,
    )
    if not event:
        return None
    passages = []
    for clause in re.split(r"[.!?;\n]+", content):
        clean = action_text(clause)
        matched = re.search(r"\b(?:" + event + r")\b", clean)
        dates = EVIDENCE_DATE.findall(clean)
        if matched and len(set(dates)) == 1 and len(clean) < 550:
            passages.append(clause.strip())
    return passages


def temporal_answer_supported(query: str, answer: str, evidence: list[dict]) -> bool:
    passages = dated_passages(query, "\n".join(row["passage"] for row in evidence))
    if passages is None:
        return True
    supported = [
        date for passage in passages for date in EVIDENCE_DATE.findall(action_text(passage))
    ]
    stated = EVIDENCE_DATE.findall(action_text(answer))
    return bool(stated) and all(
        any(re.search(r"\b" + re.escape(date) + r"\b", observed) for observed in supported)
        for date in stated
    )


async def search_sources(
    query: str,
    transport=None,
    *,
    language="es",
    brave_key: str | None = None,
    diagnostics: dict | None = None,
    alternative: str | None = None,
) -> list[dict]:
    """Exige coincidencia con la entidad y combina resultados con texto y procedencia."""
    days = freshness_days(query)
    issued = search_topic(query) if days else topic_query(query)
    clean = re.sub(
        r"^(?:(?:puedes |podrías )?(?:buscar|busca(?:me|rme)?|búscame|investiga|averigua|dime|explícame)(?: en (?:la web|internet))?\s+)?"
        r"(?:(?:qu[ée] (?:es|son)|qui[ée]n(?:es)? (?:es|son|fue|fueron)|cu[áa]ndo (?:lleg[oó]|llegaron|naci[oó]|ocurri[oó]|se fund[oó]))\s+(?:(?:el|la|los|las|un|una)\s+)?)?",
        "",
        issued.strip(" ¿?¡!.\t\n"),
        flags=re.I,
    ).strip()
    attribute = attribute_request(issued)
    subject_hint = attribute[0] if attribute else reference_subject(issued)
    terms = search_terms(subject_hint or clean)
    if alternative:
        clean = alternative
    release_subject = re.search(
        r"\bversion(?: estable)? (?:de|del paquete) ([\w.-]+)", action_text(query)
    )
    if not terms:
        return []
    # En una explicación situada, el lugar o contexto forma parte de la pregunta.
    # Un artículo que solo menciona esa zona de pasada puede explicar otro fenómeno.
    scoped = re.fullmatch(
        r"por que (.+?) (?:en|durante) (?:el |la |los |las )?(.+)", action_text(query)
    )
    scope_terms = search_terms(scoped[2]) if scoped else set()
    window = f" when:{days}d" if days else ""
    if re.search(r"\bayer\b", action_text(query)):
        window += f" before:{date.today().isoformat()}"
    feeds = (
        ("https://www.bing.com/search", {"q": clean, "format": "rss", "setlang": language}),
        (
            "https://news.google.com/rss/search",
            {
                "q": clean + window,
                "hl": language,
                "gl": "ES",
                "ceid": "ES:" + language,
            },
        ),
    )

    async def read_feed(url, params):
        try:
            async with asyncio.timeout(4):
                rows = feed_items(
                    await fetch(url, params=params, transport=transport), 60 if days else 12
                )
                return rows
        except (httpx.HTTPError, TimeoutError, ValueError, ET.ParseError):
            return []

    async def knowledge(subject=None):
        if days:
            return []
        url = (
            "https://es.wikipedia.org/w/api.php"
            if language == "es"
            else "https://en.wikipedia.org/w/api.php"
        )
        subject = subject or subject_hint
        acronym = re.findall(r"\b[A-Z][A-Z0-9]{1,7}\b", subject or "")
        selector = (
            {"titles": acronym[0], "redirects": 1}
            if len(acronym) == 1 and acronym[0] == subject
            else {"generator": "search", "gsrsearch": subject or clean, "gsrlimit": 3}
        )
        try:
            async with asyncio.timeout(4):
                data = json.loads(
                    await fetch(
                        url,
                        transport=transport,
                        headers={
                            "User-Agent": "HeyRaspi/0.1.0 (interactive educational voice assistant; Windows desktop)"
                        },
                        params={
                            "action": "query",
                            **selector,
                            "exlimit": 3,
                            "prop": "extracts|info",
                            "exintro": 1,
                            "explaintext": 1,
                            **(
                                {}
                                if dated_passages(query, "") is not None
                                else {"exchars": 2400 if attribute else 840}
                            ),
                            "inprop": "url",
                            "format": "json",
                            "formatversion": 2,
                        },
                    )
                )
            return [
                {
                    "title": page["title"],
                    "url": page["fullurl"],
                    "snippet": (
                        ". ".join(dated_passages(query, page["extract"]) or [])
                        or attribute_passage(query, page["extract"])
                        or page["extract"]
                    )[:840],
                    "date": "",
                    "publisher": "Wikipedia",
                    "kind": "reference",
                    "subject": subject or "",
                }
                for page in data.get("query", {}).get("pages", [])
                if page.get("fullurl") and page.get("extract")
            ]
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError, AttributeError):
            return []

    async def brave():
        if not brave_key:
            return []
        try:
            async with asyncio.timeout(4):
                data = json.loads(
                    await fetch(
                        "https://api.search.brave.com/res/v1/web/search",
                        transport=transport,
                        headers={"X-Subscription-Token": brave_key, "Accept": "application/json"},
                        params={
                            "q": clean,
                            "count": 6,
                            "country": "ES",
                            "search_lang": language,
                            "result_filter": "web",
                            "text_decorations": "false",
                            "extra_snippets": "true",
                            **(
                                {
                                    "freshness": {
                                        1: "pd",
                                        2: "pw",
                                        7: "pw",
                                        30: "pm",
                                        31: "pm",
                                        365: "py",
                                    }[days]
                                }
                                if days
                                else {}
                            ),
                        },
                    )
                )
            return [
                {
                    "title": row["title"][:220],
                    "url": row["url"][:1600],
                    "snippet": unescape(
                        re.sub(
                            r"<[^>]+>",
                            " ",
                            " ".join(
                                [row.get("description", ""), *(row.get("extra_snippets") or [])[:3]]
                            ),
                        )
                    )[:840],
                    "date": row.get("page_age") or "",
                    "publisher": urlparse(row["url"]).hostname or "",
                }
                for row in data.get("web", {}).get("results", [])
            ]
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError, AttributeError):
            return []

    search_headers = {
        "User-Agent": "HeyRaspi/0.2 (interactive local voice assistant)",
        "Accept-Language": "es-ES,es;q=0.9" if language == "es" else "en-US,en;q=0.9",
    }

    async def general():
        try:
            async with asyncio.timeout(3.5):
                raw = await fetch(
                    "https://html.duckduckgo.com/html/",
                    params={"q": clean, "kl": "es-es" if language == "es" else "us-en"},
                    headers=search_headers,
                    transport=transport,
                )
            parser = SearchLinks()
            parser.feed(raw.decode("utf-8", errors="replace"))
            return parser.rows[:10]
        except (httpx.HTTPError, TimeoutError, ValueError):
            return []

    compare = re.fullmatch(
        r"(?:en qu[eé] se diferencian|qu[eé] diferencia hay entre|diferencias? entre|compara) (.+?) (?:y|con) (.+)",
        issued,
        re.I,
    )
    sides = (
        [re.sub(r"^(?:el|la|los|las|un|una) ", "", part, flags=re.I) for part in compare.groups()]
        if compare and not days
        else []
    )
    wiki_queries: list[str | None] = [*sides] if sides else [None]
    batches = await asyncio.gather(
        *(knowledge(subject) for subject in wiki_queries),
        brave(),
        *(read_feed(url, params) for url, params in feeds if not days or "bing.com" not in url),
        general(),
    )
    exact_acronyms = set(re.findall(r"\b[A-Z]{2,8}\b", query)) if not query.isupper() else set()
    acronym = short_organization(query)
    if acronym:
        anchors = {acronym.lower()}
    else:
        anchors = set(re.findall(r"\b[A-Z]{2,8}\b", query)) if not query.isupper() else set()
        anchors = {word.lower() for word in anchors} & terms
    if release_subject:
        anchors.add(release_subject[1])
    anchors |= set(re.findall(r"\b\d+\b", issued))
    current = bool(
        re.search(r"\b(?:actual|actualmente|ahora|hoy|nuevo|ultima)\b", action_text(query))
    )

    def relevance(item, *, check_date=True):
        if check_date and days:
            stamp = published_day(item.get("date", ""))
            if not in_period(query, stamp, date.today(), days):
                return None
        if (
            days
            and exact_acronyms
            and not exact_acronyms
            <= set(re.findall(r"\b[A-Z]{2,8}\b", item["title"] + " " + item["snippet"]))
        ):
            return None
        title_terms, snippet_terms = search_terms(item["title"]), search_terms(item["snippet"])
        if scoped and scope_terms and not scope_terms <= title_terms:
            sentences = re.split(r"(?<=[.!?])\s+|\n+", item["snippet"])
            process_terms = search_terms(scoped[1]) - {"mucho", "tanto", "poco", "mas", "menos"}
            if not any(
                scope_terms <= search_terms(sentence) and process_terms & search_terms(sentence)
                for sentence in sentences
            ):
                return None
        found = (
            title_terms
            | snippet_terms
            | set(re.findall(r"\b\d+\b", item["title"] + " " + item["snippet"]))
        )
        if not anchors <= found or len(terms & found) < max(1, (len(terms) * 3 + 4) // 5):
            return None
        host = urlparse(item["url"]).hostname or ""
        primary = host.endswith((".gob.es", ".gov", ".edu")) or host in {
            "boe.es",
            "www.boe.es",
            "www.us.es",
            "www.ehu.eus",
        }
        has_evidence = len(snippet_terms - title_terms) >= 3
        relay = host == "news.google.com"
        exact = subject_hint and action_text(item["title"]) == action_text(subject_hint)
        score = (
            (16 if dated_passages(query, item["snippet"]) else 0)
            + 3 * len(terms & title_terms)
            + len(terms & snippet_terms)
            + (4 if primary else 0)
            + (10 if has_evidence else 0)
            + (24 if exact else 0)
            - (
                10
                if subject_hint
                and action_text(item["title"]).startswith(action_text(subject_hint) + " (")
                else 0
            )
            + (16 if attribute and attribute_passage(query, item["snippet"]) else 0)
            - (15 if relay and not days and not has_evidence else 0)
            + (3 if not current and item.get("kind") == "reference" else 0)
            + (4 if terms <= title_terms else 0)
            - (4 if not has_evidence and not primary else 0)
        )
        try:
            try:
                stamp_time = datetime.fromisoformat(item["date"])
            except ValueError:
                stamp_time = parsedate_to_datetime(item["date"])
            published = (
                stamp_time if stamp_time.tzinfo else stamp_time.replace(tzinfo=UTC)
            ).timestamp()
        except (ValueError, TypeError, OverflowError):
            published = 0.0
        return score, published

    unique: dict[str, dict] = {}
    for batch in batches:
        for item in batch:
            url = source_url(item["url"])
            if not url:
                continue
            previous = unique.get(url)
            row = {**item, "url": url}
            if previous is None or ((relevance(row) or (-1, 0)), len(row["snippet"])) > (
                (relevance(previous) or (-1, 0)),
                len(previous["snippet"]),
            ):
                unique[url] = row

    # En biografías, una página homónima con un calificador puede describir otro objeto.
    person = re.fullmatch(r"quien (?:es|fue) (.+)", action_text(query))
    if person and any(action_text(item["title"]) == person[1] for item in unique.values()):
        unique = {
            url: item
            for url, item in unique.items()
            if not action_text(item["title"]).startswith(person[1] + " (")
        }
    if (
        subject_hint
        and not sides
        and any(
            item.get("kind") == "reference"
            and action_text(item["title"]) == action_text(subject_hint)
            for item in unique.values()
        )
    ):
        unique = {
            url: item
            for url, item in unique.items()
            if item.get("kind") != "reference"
            or action_text(item["title"]) == action_text(subject_hint)
        }
    ranked = [(rating, item) for item in unique.values() if (rating := relevance(item)) is not None]
    if days and not ranked and not alternative:
        from heyraspi.integrations.web_page import read_page

        async def check_article(item):
            try:
                async with asyncio.timeout(2.5):
                    page = await read_page(item["url"], transport)
                data = page.get("data", {})
                if data.get("date"):
                    updated = {**item, "date": data["date"], "snippet": data["content"][:840]}
                    if (rating := relevance(updated)) is not None:
                        return rating, updated
            except (OSError, TimeoutError, httpx.HTTPError, ValueError):
                pass
            return None

        candidates = [
            (rating, item)
            for item in unique.values()
            if not item.get("date")
            and item.get("kind") != "reference"
            and item["url"].startswith("https://")
            and (rating := relevance(item, check_date=False)) is not None
        ]
        candidates.sort(key=lambda x: x[0], reverse=True)
        recovered = await asyncio.gather(*(check_article(item) for _, item in candidates[:2]))
        ranked.extend(row for row in recovered if row is not None)
    if diagnostics is not None:
        diagnostics["examined"] = diagnostics.get("examined", 0) + len(unique)
        diagnostics["attempts"] = diagnostics.get("attempts", 0) + 1
        diagnostics["period_days"] = days
    # Dos definiciones acreditadas permiten comparar entidades que rara vez aparecen juntas.
    pair = []
    for side in sides:
        subject_rows = [item for item in unique.values() if item.get("subject") == side]
        target = search_terms(side)
        matches = [
            item
            for item in subject_rows
            if target <= search_terms(item["title"] + " " + item["snippet"])
        ]
        if matches:
            pair.append(
                max(
                    matches,
                    key=lambda item: (
                        action_text(item["title"]) == action_text(side),
                        len(target & search_terms(item["title"])),
                    ),
                )
            )
    if len(pair) == 2 and pair[0]["url"] != pair[1]["url"]:
        seen = {item["url"] for item in pair}
        return (
            pair
            + [
                item
                for _, item in sorted(ranked, key=lambda row: row[0], reverse=True)
                if item["url"] not in seen
            ][:2]
        )
    thin = not any(
        len(words(item["snippet"]) - words(item["title"])) >= 3
        and (not attribute or attribute_passage(query, item["snippet"]))
        for _, item in ranked
    )
    if thin and not days and not alternative:
        try:
            async with asyncio.timeout(3):
                raw = await fetch(
                    "https://es.search.yahoo.com/search"
                    if language == "es"
                    else "https://search.yahoo.com/search",
                    params={"p": clean},
                    headers=search_headers,
                    transport=transport,
                )
            parser = YahooResults()
            parser.feed(raw.decode("utf-8", errors="replace"))
            for item in parser.rows[:10]:
                url = source_url(item["url"])
                if url and (rating := relevance(item)) is not None:
                    prior = unique.get(url)
                    if prior and (relevance(prior) or (-1, 0)) >= rating:
                        continue
                    ranked = [(score, old) for score, old in ranked if old["url"] != url]
                    item["url"] = url
                    ranked.append((rating, item))
                    unique[url] = item
                    if len(words(item["snippet"]) - words(item["title"])) >= 3:
                        thin = False
        except (httpx.HTTPError, OSError, TimeoutError, ValueError):
            pass
    if thin and not alternative:
        compact = " ".join(
            word for word in re.findall(r"[\w.-]+", clean) if search_terms(word) or word.isdecimal()
        )
        if scoped and scope_terms:
            compact = f'{scoped[1]} "{scoped[2]}"'
        if attribute:
            compact = f"{attribute[0]} {attribute[1]}"
        if compact and compact.casefold() != clean.casefold():
            retried = await search_sources(
                query,
                transport,
                language=language,
                brave_key=brave_key,
                diagnostics=diagnostics,
                alternative=compact,
            )
            combined = {item["url"]: (score, item) for score, item in ranked}
            for item in retried:
                rating = relevance(item)
                prior_result = combined.get(item["url"])
                if rating is not None and (prior_result is None or rating > prior_result[0]):
                    combined[item["url"]] = rating, item
            ranked = list(combined.values())
    # Penaliza repeticiones del mismo medio sin desplazar una fuente mucho más pertinente.
    chosen: list[dict] = []
    publishers: dict[str, int] = {}
    titles: set[str] = set()

    def publisher(row):
        return (
            (row[1].get("publisher") or urlparse(row[1]["url"]).hostname or "")
            .casefold()
            .removeprefix("www.")
        )

    while ranked and len(chosen) < 4:
        index = max(
            range(len(ranked)),
            key=lambda i: (
                ranked[i][0][0] - 6 * publishers.get(publisher(ranked[i]), 0),
                ranked[i][0][1],
            ),
        )
        ranked_item = ranked.pop(index)
        item, outlet = ranked_item[1], publisher(ranked_item)
        headline = action_text(item["title"].removesuffix(" - " + (item.get("publisher") or "")))
        if headline in titles:
            continue
        titles.add(headline)
        publishers[outlet] = publishers.get(outlet, 0) + 1
        chosen.append(item)
    return chosen


def source_url(value: str) -> str | None:
    """Conserva parámetros funcionales y agrupa enlaces con seguimiento del mismo artículo."""
    try:
        url = urlparse(value)
        if url.scheme not in {"https", "http"} or not url.hostname or url.username or url.password:
            return None
        query = [
            (k, v)
            for k, v in parse_qsl(url.query, keep_blank_values=True)
            if not (k.lower().startswith("utm_") or k.lower() in {"fbclid", "gclid"})
        ]
        return url._replace(fragment="", query=urlencode(query)).geturl()
    except ValueError:
        return None


def feed_items(raw: bytes, count=4) -> list[dict]:
    if b"\x00" in raw or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", raw, re.I):
        raise ValueError("La fuente RSS contiene declaraciones no admitidas")
    items = []
    root = ET.fromstring(raw)  # noqa: S314 -- Tamaño acotado y DTD/entidades rechazados antes de analizar.
    seen = set()
    for item in root.iter("item"):
        link = source_url(item.findtext("link", "").strip())
        if not link or link in seen or not item.findtext("title", "").strip():
            continue
        seen.add(link)
        items.append(
            {
                "title": item.findtext("title", "").strip()[:220],
                "url": link[:1600],
                "date": item.findtext("pubDate", "")[:80],
                "snippet": unescape(re.sub(r"<[^>]+>", " ", item.findtext("description", "")))[
                    :600
                ].strip(),
                "publisher": item.findtext("source", "")[:100] or urlparse(link).hostname,
            }
        )
        if len(items) >= count:
            break
    return items


class InternetTools:
    def __init__(self, store, transport=None):
        self.store, self.transport = store, transport
        self.vault = Vault(store, store.path.parent)
        self.today = date.today

    def status(self):
        settings = preferences(self.store)
        return {
            "enabled": settings.internet_enabled,
            "search": "Brave y fuentes públicas"
            if self.vault.get("brave.search")
            else "Fuentes públicas, Wikipedia y noticias",
            "brave": bool(self.vault.get("brave.search")),
            "news": "BBC Mundo" if settings.news_source == "bbc" else "El País",
            "weather": bool(self.vault.get("google.weather")),
            "weather_provider": settings.weather_provider,
            "weather_ready": settings.internet_enabled
            and settings.latitude is not None
            and settings.longitude is not None
            and (
                settings.weather_provider == "open_meteo" or bool(self.vault.get("google.weather"))
            ),
            "stocks": bool(self.vault.get("alphavantage")),
        }

    async def headlines(self, settings, args: dict) -> dict:
        outlets = {
            "bbc": ("BBC Mundo", "https://feeds.bbci.co.uk/mundo/rss.xml"),
            "elpais": (
                "El País",
                "https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/portada",
            ),
        }
        name, url = outlets[settings.news_source]
        topic = (args.get("topic") or "").strip()
        if PRIVATE_DATA.search(topic):
            return {
                "state": "DENIED",
                "text": "Quita el correo o teléfono antes de buscar noticias.",
            }
        terms = words(topic) - {"para", "por", "una", "unos", "unas", "entre", "acerca"}
        acronyms = set(re.findall(r"\b[A-Z]{2,8}\b", topic))
        today = self.today()
        period = args.get("period") or ""
        start, end = {
            "today": (today, today),
            "yesterday": (today - timedelta(days=1), today - timedelta(days=1)),
            "week": (today - timedelta(days=today.weekday()), today),
            "month": (today.replace(day=1), today),
            "last30": (today - timedelta(days=29), today),
        }.get(period, (today - timedelta(days=6), today))
        dated_only = bool(period or topic)
        available_feeds = 0

        async def collect(address, *, publisher=None, params=None):
            nonlocal available_feeds
            try:
                async with asyncio.timeout(4):
                    raw = await fetch(address, params=params, transport=self.transport)
                rows = feed_items(raw, 100)
                available_feeds += 1
            except (httpx.HTTPError, OSError, TimeoutError, ValueError, ET.ParseError):
                return []
            if publisher:
                for row in rows:
                    row["publisher"] = publisher
            return rows

        def topic_matches(row):
            if re.search(
                r"\b(?:historial de enfrentamientos|resultados en directo|clasificacion en directo|"
                r"marcadores en vivo|guia de programacion)\b",
                action_text(row["title"]),
            ):
                return False
            if not topic:
                return True
            title = row["title"].removesuffix(" - " + (row.get("publisher") or ""))
            description = row["snippet"].removesuffix(row.get("publisher") or "").strip()
            content = title + " " + description
            if not acronyms <= set(re.findall(r"\b[A-Z]{2,8}\b", content)):
                return False
            available = words(content)
            if not (available - terms):
                return False
            return bool(terms) and all(
                term in available
                or (len(term) > 3 and (term.rstrip("s") in available or term + "s" in available))
                for term in terms
            )

        def matching(rows):
            seen: set[str] = set()
            selected = []
            for row in rows:
                day = published_day(row["date"])
                if (day and not start <= day <= end) or (not day and dated_only):
                    continue
                if not topic_matches(row):
                    continue
                title = row["title"].removesuffix(" - " + (row.get("publisher") or ""))
                key = action_text(title)
                if key in seen or row["url"] in seen:
                    continue
                seen.update((key, row["url"]))
                selected.append({**row, "title": title})

            def order(row):
                in_outlet = bool(terms and terms <= words(row.get("publisher") or ""))
                in_title = bool(terms and terms <= words(row["title"]))
                return in_outlet, in_title, published_day(row["date"]) or date.min

            return sorted(selected, key=order, reverse=True)[: args.get("count", 4)]

        preferred = await collect(url, publisher=name)
        selected = matching(preferred)
        if len(selected) < args.get("count", 2 if topic else 1):
            other_name, other_url = outlets["elpais" if settings.news_source == "bbc" else "bbc"]
            locale = {"hl": "es", "gl": "ES", "ceid": "ES:es"}
            index = "https://news.google.com/rss"
            if topic:
                index += "/search"
                locale["q"] = f"{topic} when:{max(1, (today - start).days + 1)}d"
            secondary, indexed = await asyncio.gather(
                collect(other_url, publisher=other_name), collect(index, params=locale)
            )
            selected = matching([*preferred, *secondary, *indexed])
        retrieved = datetime.now(UTC).isoformat()
        if selected:
            return {
                "state": "APPLIED",
                "text": "He consultado los titulares.",
                "results": selected,
                "sources": selected,
                "retrieved_at": retrieved,
            }
        if period == "today":
            previous = [
                (day, row)
                for row in preferred
                if (day := published_day(row["date"])) and day < today and topic_matches(row)
            ]
            if previous:
                day, latest = max(previous, key=lambda pair: pair[0])
                return {
                    "state": "PARTIAL",
                    "text": f"La última publicación fechada de {name} es del {day:%d/%m/%Y}: «{latest['title']}».",
                    "results": [latest],
                    "sources": [latest],
                    "retrieved_at": retrieved,
                }
        if not available_feeds:
            return {
                "state": "UNAVAILABLE",
                "text": "Los servicios de noticias no han respondido con una portada legible.",
                "sources": [],
                "results": [],
                "retrieved_at": retrieved,
            }
        subject = f" sobre «{topic}»" if topic else ""
        return {
            "state": "UNAVAILABLE",
            "text": f"No he encontrado titulares verificables{subject} entre el {start:%d/%m} y el {end:%d/%m}.",
            "sources": [],
            "results": [],
            "retrieved_at": retrieved,
        }

    async def call(self, name: str, args: dict, identity) -> dict:
        settings = preferences(self.store)
        if not settings.internet_enabled:
            return {"state": "NEEDS_INPUT", "text": "Activa las consultas de Internet en Ajustes."}
        try:
            if name == "web.search":
                query = normalize_lookup(args["query"])
                if PRIVATE_DATA.search(query):
                    return {
                        "state": "DENIED",
                        "text": "Quita el correo o teléfono antes de buscarlo en Internet.",
                    }
                if args.get("search_mode"):
                    from heyraspi.integrations.document_search import document_search

                    # La consulta del modelo y el original se comprueban antes de la red.
                    keywords = args.get("keywords") or query
                    if PRIVATE_DATA.search(keywords):
                        return {
                            "state": "DENIED",
                            "text": "Quita los datos privados de la búsqueda.",
                        }
                    sources, document_diagnostics = await document_search(
                        query,
                        keywords,
                        settings.language,
                        args["search_mode"],
                        self.transport,
                        brave_key=self.vault.get("brave.search"),
                    )
                    return {
                        "state": "APPLIED" if sources else "UNAVAILABLE",
                        "text": (
                            "He encontrado fuentes para la consulta."
                            if sources
                            else "Los índices disponibles no devolvieron documentos pertinentes."
                        ),
                        "sources": sources,
                        "results": sources,
                        "search": document_diagnostics,
                        "retrieved_at": datetime.now(UTC).isoformat(),
                    }
                if precise := await structured_fact(query, self.transport, fetch):
                    return precise
                terms = portfolio(query)
                if terms:
                    answer = await resolve_office(terms, self.transport, self.today(), fetch)
                    return {
                        **answer,
                        "results": answer["sources"],
                        "retrieved_at": datetime.now(UTC).isoformat(),
                        "evidence": {
                            "method": "official_sources",
                            "retrieved_at": datetime.now(UTC).isoformat(),
                            "response_cached": False,
                        },
                    }
                if organization := short_organization(query):
                    from heyraspi.integrations.public_sources import resolve_organization

                    resolved = await resolve_organization(organization, self.transport)
                    if resolved:
                        return {
                            **resolved,
                            "results": resolved.get("sources", []),
                            "retrieved_at": datetime.now(UTC).isoformat(),
                        }
                diagnostics: dict = {}
                sources = await search_sources(
                    query,
                    self.transport,
                    language=settings.language,
                    brave_key=self.vault.get("brave.search"),
                    diagnostics=diagnostics,
                )
                if organization := short_organization(query):
                    return {
                        "state": "NEEDS_INPUT",
                        "text": f"¿Cuál es el nombre completo de {organization} o en qué localidad está? Así puedo buscar a la persona adecuada.",
                        "sources": sources,
                    }
                if not sources:
                    return {
                        "state": "UNAVAILABLE",
                        "text": (
                            f"No encontré publicaciones fechadas en el periodo solicitado sobre «{query[:130]}»."
                            if diagnostics.get("period_days")
                            else f"Las páginas recuperadas no identifican con suficiente precisión «{query[:130]}»."
                            if diagnostics.get("examined")
                            else f"Los índices consultados no devolvieron páginas utilizables para «{query[:130]}»."
                        ),
                        "search": diagnostics,
                        "results": [],
                    }
                return {
                    "state": "APPLIED",
                    "text": "He encontrado fuentes para la consulta.",
                    "sources": sources,
                    "results": sources,
                    "search": diagnostics,
                    "retrieved_at": datetime.now(UTC).isoformat(),
                }
            elif name == "web.read":
                from heyraspi.integrations.web_page import read_page

                return await read_page(args["url"], self.transport)
            elif name == "news.headlines":
                return await self.headlines(settings, args)
            elif name == "weather.current":
                result = await weather(
                    settings,
                    args.get("period", "now"),
                    self.vault.get("google.weather"),
                    fetch,
                    self.transport,
                    args.get("location"),
                    args.get("daypart"),
                )
                if result["state"] == "APPLIED":
                    result["retrieved_at"] = datetime.now(UTC).isoformat()
                return result
            elif name == "stocks.quote":
                key = self.vault.get("alphavantage")
                if not key:
                    return {
                        "state": "NEEDS_INPUT",
                        "text": "Conecta Alpha Vantage en Ajustes para consultar cotizaciones con su fecha.",
                    }
                symbol = args["symbol"].upper()
                data = json.loads(
                    await fetch(
                        "https://www.alphavantage.co/query",
                        params={"function": "GLOBAL_QUOTE", "symbol": symbol, "apikey": key},
                        transport=self.transport,
                    )
                )
                quote_data = data.get("Global Quote", {})
                if not quote_data.get("05. price"):
                    return {
                        "state": "UNAVAILABLE",
                        "text": "El proveedor no devolvió la cotización. Revisa el símbolo o el límite de consultas.",
                    }
                day, price = quote_data["07. latest trading day"], quote_data["05. price"]
                text = (
                    f"{symbol}, {price}. Cotización con fecha {day}. El dato puede tener retraso."
                )
                sources = [
                    {
                        "title": "Alpha Vantage",
                        "url": "https://www.alphavantage.co/documentation/#latestprice",
                        "date": day,
                    }
                ]
            elif name == "calendar.agenda":
                from heyraspi.integrations.google_calendar import agenda

                return await agenda(
                    self.vault,
                    identity,
                    personal_preferences(self.store, identity.person_id).calendar_voice,
                    self.transport,
                    period=args.get("period"),
                    on_date=args.get("date"),
                    limit=args.get("limit", 5),
                    query=args.get("query"),
                    daypart=args.get("daypart"),
                )
            else:
                raise ValueError("Herramienta de Internet no disponible")
        except (
            httpx.HTTPError,
            OSError,
            TimeoutError,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
            ET.ParseError,
        ):
            return {
                "state": "UNAVAILABLE",
                "text": "La fuente de Internet no ha respondido correctamente. Puedes volver a intentarlo.",
                "sources": [],
            }
        return {
            "state": "APPLIED",
            "text": text[:1300],
            "results": sources,
            "sources": sources,
            "retrieved_at": datetime.now(UTC).isoformat(),
        }
