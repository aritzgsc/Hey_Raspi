"""La lista de la compra pertenece a la casa y es común al mapa y al asistente."""

import re
import unicodedata

from heyraspi.core.models import Proposal


def product_key(name: str) -> str:
    return unicodedata.normalize("NFC", " ".join(name.split()).casefold())


_TARGET = r"(?:(?:mi|la|nuestra) )?lista (?:de (?:la )?)?(?:compra|compras)"
_ADD = r"(?:añad(?:e|ir)|agreg(?:a|ar)|apunt(?:a|ar)|anot(?:a|ar)|pon(?:me|er)?|met(?:e|er))"
_DONE = r"(?:tach(?:a|ar)|quit(?:a|ar)|borr(?:a|ar)|elimin(?:a|ar))"


def shopping_order(text: str) -> Proposal | None:
    phrase = " ".join(text.split()).strip(" .¿?¡!")
    phrase = re.sub(r"^(?:(?:oye|hey) )?Raspi[, ]+|,? por favor$", "", phrase, flags=re.I)
    phrase = re.sub(r"^(?:por favor[, ]+|(?:me )?(?:puedes|podr[ií]as) )", "", phrase, flags=re.I)
    if re.fullmatch(
        rf"(?:(?:abre|l[eé]e(?:me)?|dime|consulta|ens[eé]ñame|repasa|m[uú]estrame) )?{_TARGET}"
        rf"|qu[eé] (?:hay|queda|tengo|tenemos) en {_TARGET}|qu[eé] (?:me |nos )?(?:falta|queda) por comprar",
        phrase,
        re.I,
    ):
        return Proposal("shopping.list", {})
    for verb, tool in ((_ADD, "shopping.add"), (_DONE, "shopping.check")):
        match = re.fullmatch(
            rf"{verb} (?:a |en |de )?{_TARGET}[: ,]+(.+)|{verb} (.+?) (?:a |en |de ){_TARGET}",
            phrase,
            re.I,
        )
        if not match:
            continue
        content = match[1] or match[2]
        if re.search(
            r"[?!;]|\b(?:pero|luego|despu[eé]s|y (?:pon|apaga|enciende|busca|anota|dime|lee|cancela|tacha|añade))\b",
            content,
            re.I,
        ):
            return None
        items = [s.strip() for s in re.split(r",|\s+y\s+", content)]
        if 1 <= len(items) <= 12 and all(0 < len(s) <= 80 for s in items):
            return Proposal(tool, {"items": items})
    return None


def shopping_result(store, proposal):
    requested = [" ".join(item.split()) for item in proposal.args.get("items", [])]
    if any(not item for item in requested):
        raise ValueError("Escribe el nombre de cada producto.")
    products = {product_key(item): item for item in requested}
    changed = []
    with store.lock, store.db:
        store.db.execute("BEGIN IMMEDIATE" if requested else "BEGIN")
        existing = {
            row["key"]: row["name"]
            for row in store.rows("SELECT key,name FROM shopping_item ORDER BY id")
        }
        if proposal.tool == "shopping.add":
            new = products.keys() - existing.keys()
            if len(existing) + len(new) > 100:
                raise ValueError("La lista admite hasta cien productos pendientes.")
            for key, name in products.items():
                if key in new:
                    store.db.execute("INSERT INTO shopping_item(key,name) VALUES(?,?)", (key, name))
                    changed.append(name)
            text = (
                "He apuntado " + ", ".join(changed) + "." if changed else "Ya estaba en la lista."
            )
        elif proposal.tool == "shopping.check":
            for key in products:
                if key in existing:
                    store.db.execute("DELETE FROM shopping_item WHERE key=?", (key,))
                    changed.append(existing[key])
            text = (
                "He tachado " + ", ".join(changed) + "." if changed else "Ya no figura en la lista."
            )
        else:
            text = (
                "Falta comprar " + ", ".join(existing.values()) + "."
                if existing
                else "La lista de la compra está vacía."
            )
        entries = [row["name"] for row in store.rows("SELECT name FROM shopping_item ORDER BY id")]
    return {"text": text, "items": entries}
