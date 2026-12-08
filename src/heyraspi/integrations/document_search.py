"""Recuperación documental con dos consultas independientes y fuentes trazables."""

import asyncio
import json
from urllib.parse import urlparse
from weakref import WeakKeyDictionary
from xml.etree.ElementTree import ParseError

import httpx

from heyraspi.integrations.internet import feed_items, fetch, search_terms, source_url
from heyraspi.integrations.search_query import (
    SearchLinks,
    YahooResults,
    attribute_request,
    biography_request,
    reference_subject,
)
from heyraspi.integrations.web_page import WIKIMEDIA_HEADERS, is_wikipedia

HEADERS = {"User-Agent": "HeyRaspi/0.2 (interactive local voice assistant)"}


_WIKI_LOCKS: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()


async def _fetch_wikimedia(url, params, transport):
    # La Action API admite una solicitud simultánea para clientes sin autenticar.
    loop = asyncio.get_running_loop()
    lock = _WIKI_LOCKS.setdefault(loop, asyncio.Lock())
    async with lock, asyncio.timeout(7):
        return await fetch(url, params=params, headers=WIKIMEDIA_HEADERS, transport=transport)


async def retrieve(provider, query, language, transport, brave_key):
    wiki = provider == "wikipedia"
    headers = HEADERS
    redirects: tuple[str, ...] = ()
    if wiki:
        url = f"https://{language}.wikipedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": query,
            "gsrlimit": 4,
            "prop": "extracts|info",
            "exintro": 1,
            "explaintext": 1,
            "exchars": 1800,
            "exlimit": 4,
            "inprop": "url",
            "format": "json",
            "formatversion": 2,
        }
    elif provider == "bing":
        url = "https://www.bing.com/search"
        params = {"q": query, "format": "rss", "setlang": language}
    elif provider == "brave":
        url = "https://api.search.brave.com/res/v1/web/search"
        params = {"q": query, "count": 6, "search_lang": language, "text_decorations": "false"}
        headers = {"X-Subscription-Token": brave_key, "Accept": "application/json"}
    elif provider == "yahoo":
        url = (
            "https://es.search.yahoo.com/search"
            if language == "es"
            else "https://search.yahoo.com/search"
        )
        params = {"p": query}
        redirects = ("es.search.yahoo.com", "search.yahoo.com")
    else:
        url = "https://html.duckduckgo.com/html/"
        params = {"q": query, "kl": "es-es" if language == "es" else "us-en"}
    try:
        if wiki:
            raw = await _fetch_wikimedia(url, params, transport)
        else:
            async with asyncio.timeout(4):
                raw = await fetch(
                    url, params=params, headers=headers, transport=transport, redirects=redirects
                )
        if provider == "bing":
            return feed_items(raw, 8)
        if wiki:
            return [
                {
                    "title": page["title"],
                    "url": page["fullurl"],
                    "snippet": page["extract"],
                    "publisher": "Wikipedia",
                    "date": "",
                    "kind": "reference",
                }
                for page in json.loads(raw).get("query", {}).get("pages", [])
                if page.get("fullurl") and page.get("extract")
            ][:4]
        if provider == "brave":
            return [
                {
                    "title": row["title"],
                    "url": row["url"],
                    "snippet": row.get("description", ""),
                    "publisher": "",
                    "date": "",
                }
                for row in json.loads(raw).get("web", {}).get("results", [])[:6]
            ]
        parser = YahooResults() if provider == "yahoo" else SearchLinks()
        parser.feed(raw.decode("utf-8", errors="replace"))
        return parser.rows[:8]
    except (
        httpx.HTTPError,
        TimeoutError,
        ValueError,
        ParseError,
        TypeError,
        KeyError,
        AttributeError,
    ):
        return []


def rank(batches, question, keywords):
    """Combina los rankings de los índices y conserva coincidencias con la pregunta original."""
    original = search_terms(question)
    expanded = search_terms(keywords)
    candidates: dict[str, dict] = {}
    scores: dict[str, list[float]] = {}
    for batch in batches:
        seen = set()
        for position, row in enumerate(batch):
            url = source_url(row["url"])
            if not url or url in seen:
                continue
            seen.add(url)
            title = search_terms(row["title"])
            text = title | search_terms(row["snippet"])
            if not text & (original | expanded):
                continue
            if len(original) >= 3 and not text & original:
                continue
            if len(expanded) >= 3 and len(text & expanded) < 2 and len(text & original) < 2:
                continue
            score = (
                3 * len(title & expanded) / max(1, len(expanded))
                + 2 * len(text & expanded) / max(1, len(expanded))
                + 2 * len(text & original) / max(1, len(original))
                + 1 / (2 + position)
            )
            previous = candidates.get(url)
            if (
                not previous
                or row.get("kind") == "reference"
                or (
                    previous.get("kind") != "reference"
                    and len(row["snippet"]) > len(previous["snippet"])
                )
            ):
                candidates[url] = {**row, "url": url}
            scores.setdefault(url, []).append(score)

    ordered = sorted(
        scores,
        key=lambda url: (is_wikipedia(url), max(scores[url]) + 0.3 * (len(scores[url]) - 1)),
        reverse=True,
    )
    # Primero una fuente por dominio. Repetir un mismo artículo no aumenta por sí solo la cobertura.
    hosts = set()
    preferred: list[dict] = []
    remaining: list[dict] = []
    for url in ordered:
        host = (urlparse(url).hostname or "").removeprefix("www.")
        pool = remaining if host in hosts else preferred
        pool.append(candidates[url])
        hosts.add(host)
    return (preferred + remaining)[:4]


async def document_search(question, keywords, language, mode, transport, *, brave_key=None):
    language = "es" if language == "es" else "en"
    # En paralelo, un índice conserva la pregunta original por si la reescritura pierde la entidad.
    searches = [("yahoo", keywords), ("duckduckgo", keywords), ("bing", question)]
    subject = None
    if mode == "reference":
        attribute = attribute_request(question)
        subject = attribute[0] if attribute else reference_subject(question)
    if bio := biography_request(question):
        subject = bio[1]
    searches.append(("wikipedia", subject or keywords))
    if mode == "current":
        # Se consulta la web actual sin convertir el cargo o relación en una ventana de noticias.
        searches.append(("bing", keywords))
    if brave_key:
        searches.append(("brave", keywords))
    searches = list(dict.fromkeys(searches))
    batches = await asyncio.gather(
        *(retrieve(provider, query, language, transport, brave_key) for provider, query in searches)
    )
    results = rank(batches, question, keywords)
    return results, {
        "mode": mode,
        "attempts": len(searches),
        "examined": sum(map(len, batches)),
        "providers": list(
            dict.fromkeys(name for (name, _), batch in zip(searches, batches, strict=True) if batch)
        ),
    }
