"""Datos concretos desde campos identificados de Wikidata y del registro de PyPI."""

import asyncio
import json
import re
from datetime import UTC, datetime

import httpx

from heyraspi.core.router import action_text
from heyraspi.integrations.search_query import attribute_request, published_day

RELATIONS = [
    (r"(?:cu[aá]l es |dime )?(?:la )?capital de ", "P36", "Capital"),
    (r"(?:cu[aá]l es |dime )?(?:la )?moneda de ", "P38", "Moneda"),
    (r"(?:d[oó]nde|en qu[eé] ciudad) naci[oó] ", "P19", "Lugar de nacimiento"),
    (r"qui[eé]n escribi[oó] ", "P50", "Autoría"),
    (r"(?:qui[eé]n gan[oó]|qui[eé]n fue (?:el |la )?campe[oó]n de) ", "P1346", "Ganador"),
]


def relation(query):
    attribute = attribute_request(query)
    quantities = {
        "habitantes población": ("P1082", "Población"),
        "altura": ("P2048", "Altura"),
        "peso": ("P2067", "Masa"),
    }
    if attribute and attribute[1] in quantities:
        subject = attribute[0]
        return subject[:1].upper() + subject[1:], *quantities[attribute[1]]
    for prefix, prop, label in RELATIONS:
        match = re.fullmatch(prefix + r"([\w][\w '’()-]{0,95})", query.strip(" ¿?¡!."), re.I)
        if match:
            subject = match[1].strip()
            tournament = re.fullmatch(r"el mundial de f[uú]tbol (?:de )?(\d{4})", subject, re.I)
            if prop == "P1346" and tournament:
                subject = f"Copa Mundial de Fútbol de {tournament[1]}"
            return subject[:1].upper() + subject[1:], prop, label
    return None


def fact(text, title, url, publisher, when=""):
    source = {"title": title, "url": url, "publisher": publisher, "date": when}
    return {
        "state": "APPLIED",
        "text": text,
        "verified_fact": True,
        "sources": [source],
        "results": [source],
        "retrieved_at": datetime.now(UTC).isoformat(),
    }


def quantity_fact(item, subject, prop, label, statements):
    """Selecciona la medición vigente y conserva el periodo del dato demográfico."""
    units = {
        "1": "habitantes",
        "Q11573": "m",
        "Q174728": "cm",
        "Q828224": "km",
        "Q11570": "kg",
        "Q41803": "g",
        "Q191118": "toneladas",
    }
    rows = []
    today = datetime.now(UTC).date().isoformat()
    for row in statements:
        qualifiers = row.get("qualifiers", {})
        if prop == "P1082" and any(
            key in qualifiers for key in ("P518", "P1540", "P1539", "P21", "P1013")
        ):
            continue
        value = row["mainsnak"].get("datavalue", {}).get("value", {})
        unit = units.get(value.get("unit", "").rsplit("/", 1)[-1])
        amount = value.get("amount", "").lstrip("+")
        if not unit or not re.fullmatch(r"\d{1,18}(?:\.\d{1,10})?", amount):
            continue
        if (prop == "P1082") != (unit == "habitantes"):
            continue
        when = ""
        for key in ("P585", "P580"):
            stamps = qualifiers.get(key, [])
            if stamps:
                raw = stamps[0].get("datavalue", {}).get("value", {}).get("time", "")
                if re.match(r"^\+\d{4}-\d{2}-\d{2}T", raw):
                    when = raw[1:11]
                    break
        if when > today or (prop == "P1082" and not when):
            continue
        rows.append((when, row.get("rank") == "preferred", amount, unit))
    if not rows:
        return None
    # La población se compara en el mismo periodo. Alturas o masas pueden
    # medir partes distintas: el rango preferido desambigua si la fuente lo indica.
    best = max((r[0], r[1]) if prop == "P1082" else (r[1], r[0]) for r in rows)
    chosen = {(n, u, d) for d, p, n, u in rows if ((d, p) if prop == "P1082" else (p, d)) == best}
    if len(chosen) != 1:
        return None
    amount, unit, when = chosen.pop()
    stamp = f" ({when[:4]})" if when else ""
    return fact(
        f"{label} de {subject}: {amount.replace('.', ',')} {unit}{stamp}.",
        subject,
        f"https://www.wikidata.org/wiki/{item['id']}#{prop}",
        "Wikidata",
    )


async def structured_fact(query, transport, fetch):
    try:
        async with asyncio.timeout(4):
            return await _lookup(query, transport, fetch)
    except (
        httpx.HTTPError,
        TimeoutError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
    ):
        if "version" in action_text(query):
            return {
                "state": "UNAVAILABLE",
                "text": "No he podido comprobar la versión en la fuente oficial.",
            }
        return None


async def _lookup(query, transport, fetch):
    plain = action_text(query)
    release = re.fullmatch(
        r"(?:cual es |dime |busca )?(?:la )?(?:ultima version(?: estable)?|version (?:actual|estable|mas reciente)) "
        r"(?:de|del paquete) ([a-z0-9][a-z0-9._-]{0,79})(?: (?:de python|en pypi))?",
        plain,
    )
    if release:
        package = release[1]
        if package == "python":
            url = "https://www.python.org/downloads/"
            page = (await fetch(url, transport=transport)).decode("utf-8")
            versions = set(
                re.findall(
                    r'href="https://www\.python\.org/ftp/python/(\d{1,2}\.\d{1,2}\.\d{1,3})/[^"]+"[^>]*>\s*Download Python \1\s*</a>',
                    page,
                )
            )
            if len(versions) != 1:
                return {
                    "state": "UNKNOWN",
                    "text": "La página oficial no identifica una única versión estable.",
                }
            version = versions.pop()
            return fact(
                f"Según Python.org, la versión estable es Python {version}.",
                "Descargas oficiales de Python",
                url,
                "Python.org",
            )
        if package not in {
            "django",
            "flask",
            "numpy",
            "pandas",
            "fastapi",
            "requests",
            "scipy",
            "pytest",
            "pydantic",
        } and not re.search(r"\b(?:paquete|pypi|de python)\b", plain):
            return None
        doc = json.loads(
            await fetch(
                f"https://pypi.org/pypi/{package}/json", transport=transport, limit=5_000_000
            )
        )
        version, name = doc["info"]["version"], doc["info"]["name"]
        when = min(row["upload_time_iso_8601"] for row in doc["urls"] if not row.get("yanked"))
        if published_day(when) and re.fullmatch(r"[\w.+!-]{1,80}", version):
            return fact(
                f"PyPI publica {name} {version}. Esta versión se publicó el {when[:10]}.",
                f"{name} · PyPI",
                f"https://pypi.org/project/{package}/{version}/",
                "PyPI",
                when,
            )
    match = relation(query)
    if not match:
        return None
    subject, prop, label = match

    async def wiki(params):
        data = await fetch(
            "https://www.wikidata.org/w/api.php",
            transport=transport,
            params={"action": "wbgetentities", "format": "json", **params},
            headers={"User-Agent": "HeyRaspi/0.2 (local household assistant)"},
            limit=3_000_000,
        )
        return json.loads(data)["entities"]

    subjects = await wiki(
        {
            "sites": "eswiki",
            "titles": subject,
            "props": "claims|labels",
            "languages": "es",
            "redirects": "yes",
        }
    )
    item = next((item for key, item in subjects.items() if re.fullmatch(r"Q\d+", key)), None)
    if not item:
        return None
    statements = [
        row
        for row in item["claims"].get(prop, [])
        if row.get("rank") != "deprecated"
        and not row.get("qualifiers", {}).get("P582")
        and row["mainsnak"].get("snaktype") == "value"
    ]
    if prop in {"P2048", "P2067", "P1082"}:
        subject = item.get("labels", {}).get("es", {}).get("value", subject)
        return quantity_fact(item, subject, prop, label, statements)
    preferred = [r for r in statements if r["rank"] == "preferred"]
    ids = list(
        dict.fromkeys(r["mainsnak"]["datavalue"]["value"]["id"] for r in preferred or statements)
    )
    if not 1 <= len(ids) <= 5 or not all(re.fullmatch(r"Q\d+", key) for key in ids):
        return None
    names = await wiki({"ids": "|".join(ids), "props": "labels", "languages": "es"})
    answer = ", ".join(names[key]["labels"]["es"]["value"] for key in ids)
    subject = item.get("labels", {}).get("es", {}).get("value", subject)
    return fact(
        f"{label} de {subject}: {answer}.",
        subject,
        f"https://www.wikidata.org/wiki/{item['id']}#{prop}",
        "Wikidata",
    )
