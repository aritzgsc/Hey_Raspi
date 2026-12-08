"""Lectura pública acotada con DNS fijado, TLS validado y redirecciones revisadas."""

import asyncio
import ipaddress
import re
import socket
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx

WIKIMEDIA_HEADERS = {
    "User-Agent": f"HeyRaspi/0.2 (https://github.com/aritzgsc/Hey_Raspi; user-initiated lookup) httpx/{httpx.__version__}",
    "Accept-Encoding": "gzip",
    "Accept": "application/json",
}

IGNORED_TAGS = {
    "script",
    "style",
    "noscript",
    "svg",
    "nav",
    "footer",
    "aside",
    "form",
    "template",
    "figure",
    "button",
    "header",
}
IGNORED_CLASSES = {"reference", "reflist", "mw-editsection", "navbox", "toc"}
BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "br", "blockquote", "dd"}
VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}


def is_wikipedia(url: str) -> bool:
    host = urlparse(url).hostname or ""
    return host == "wikipedia.org" or host.endswith(".wikipedia.org")


class TextPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.title: list[str] = []
        self.parts: list[str] = []
        self.main: list[str] = []
        self.article: list[str] = []
        self.stack: list[tuple[str, bool, bool, bool]] = []
        self.main_depth = 0
        self.article_depth = 0
        self.published = ""

    def append(self, text: str) -> None:
        if not self.hidden:
            self.parts.append(text)
            if self.main_depth:
                self.main.append(text)
            if self.article_depth:
                self.article.append(text)

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        classes = set((fields.get("class") or "").split())
        if tag == "meta":
            key = (
                fields.get("property") or fields.get("itemprop") or fields.get("name") or ""
            ).lower()
            if key in {"article:published_time", "datepublished", "dc.date.issued"}:
                self.published = (fields.get("content") or "")[:80]
        hidden = (
            tag in IGNORED_TAGS
            or bool(classes & IGNORED_CLASSES)
            or fields.get("role") == "navigation"
            or "hidden" in fields
            or fields.get("aria-hidden") == "true"
        )
        main = tag == "main" or fields.get("role") == "main"
        article = tag == "article" or "mw-parser-output" in classes
        if tag == "br" and any(name == "td" for name, *_ in reversed(self.stack)):
            self.append(" | ")
        elif tag in BLOCK_TAGS:
            self.append("\n")
        if tag not in VOID_TAGS:
            self.stack.append((tag, hidden, main, article))
            self.hidden += hidden
            self.main_depth += main
            self.article_depth += article

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                break
        else:
            return
        if tag in BLOCK_TAGS:
            self.append("\n")
        elif tag == "th":
            self.append(": ")
        elif tag == "td":
            self.append(" ")
        for _, hidden, main, article in self.stack[index:]:
            self.hidden -= hidden
            self.main_depth -= main
            self.article_depth -= article
        del self.stack[index:]

    def handle_data(self, data):
        if self.stack and self.stack[-1][0] == "title":
            self.title.append(data)
        else:
            # Los saltos del HTML fuente en línea separan palabras; los bloques
            # introducen las únicas fronteras de párrafo.
            self.append(re.sub(r"\s+", " ", data))

    def content(self, *, truncated: bool) -> str:
        # El artículo es más preciso que <main>, que puede incluir menús.
        for parts in (self.article, self.main, [] if truncated else self.parts):
            blocks = [" ".join(line.split()) for line in "".join(parts).splitlines()]
            text = "\n".join(line for line in blocks if line)
            if text:
                if len(text) > 32000:
                    return text[:32000].rsplit("\n", 1)[0] or text[:32000]
                return text
        return ""


async def public_target(url: str) -> tuple[str, str]:
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.port not in {None, 443}
        or parsed.fragment
        or parsed.hostname.lower() in {"localhost", "localhost.localdomain"}
    ):
        raise ValueError("Solo se admiten páginas públicas HTTPS")
    host = parsed.hostname.encode("idna").decode("ascii")
    addresses = await asyncio.wait_for(
        asyncio.to_thread(socket.getaddrinfo, host, 443, 0, socket.SOCK_STREAM),
        4,
    )
    ips = list(dict.fromkeys(str(item[4][0]) for item in addresses))
    resolved = [ipaddress.ip_address(ip) for ip in ips]
    if not resolved or any(not address.is_global or address.is_multicast for address in resolved):
        raise ValueError("La dirección no pertenece a Internet público")
    ip = ips[0]
    authority = "[" + ip + "]" if ":" in ip else ip
    pinned = parsed._replace(netloc=authority).geturl()
    return pinned, host


async def read_page(url: str, transport=None) -> dict:
    async with asyncio.timeout(6):
        return await _read_page(url, transport)


async def _read_page(url: str, transport) -> dict:
    original = url
    for _ in range(3):
        pinned, host = await public_target(url)
        headers = (
            {**WIKIMEDIA_HEADERS, "Host": host, "Accept": "text/html"}
            if is_wikipedia(url)
            else {"Host": host, "User-Agent": "HEY-RASPI/0.1"}
        )
        async with httpx.AsyncClient(timeout=9, trust_env=False, transport=transport) as client:
            # Conexión a la IP ya validada; SNI y certificado conservan el dominio de origen.
            async with client.stream(
                "GET",
                pinned,
                headers=headers,
                extensions={"sni_hostname": host},
            ) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    url = urljoin(url, response.headers["location"])
                    continue
                response.raise_for_status()
                if "text/" not in response.headers.get("content-type", "text/html"):
                    raise ValueError("La página no devuelve texto")
                raw = bytearray()
                truncated = False
                async for chunk in response.aiter_bytes(chunk_size=16384):
                    remaining = 600000 - len(raw)
                    raw.extend(chunk[:remaining])
                    if len(chunk) > remaining:
                        truncated = True
                        break
                encoding = response.encoding or "utf-8"
        parser = TextPage()
        parser.feed(bytes(raw).decode(encoding, errors="replace"))
        content = parser.content(truncated=truncated)
        title = re.sub(r"\s+", " ", " ".join(parser.title)).strip()[:220] or host
        if not content:
            raise ValueError("La página no contiene texto legible")
        return {
            "state": "APPLIED",
            "data": {
                "title": title,
                "content": content,
                "untrusted": True,
                "date": parser.published,
            },
            "sources": [{"title": title, "url": url, "requested_url": original}],
            "retrieved_at": datetime.now(UTC).isoformat(),
        }
    raise ValueError("Demasiadas redirecciones")
