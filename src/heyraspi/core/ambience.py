"""Ambientes de luces compartidos. Aplicar uno vuelve a pasar por lights.set."""

import json
import re
import unicodedata

from heyraspi.core.models import Proposal


def scene_key(name: str) -> str:
    return unicodedata.normalize("NFC", " ".join(name.split()).casefold())


def scene_order(store, text: str) -> Proposal | None:
    phrase = " ".join(text.split()).strip(" .¿?¡!")
    match = re.fullmatch(
        r"(?:(?:oye |hey )?raspi[, ]+)?(?:por favor[, ]+)?(?:(?:puedes|podrías) )?"
        r"(?:activa(?:r)?|aplica(?:r)?|pon(?:er)?) (?:el |la )?(?:ambiente|escena) (.{1,48}?)(?:,? por favor)?",
        phrase,
        re.I,
    )
    if not match:
        return None
    rows = store.rows("SELECT changes FROM light_scene WHERE key=?", (scene_key(match[1]),))
    if not rows:
        return Proposal(
            "assistant.clarify",
            {
                "text": "No encuentro ese ambiente. Puedes consultar los guardados en la mochila de Raspi."
            },
        )
    return Proposal("lights.set", {"changes": json.loads(rows[0]["changes"])})


def remove_scene_entities(store, entity_ids: set[str]) -> None:
    """Remove retired lights inside the caller's transaction."""
    for scene in store.rows("SELECT id,changes FROM light_scene"):
        previous = json.loads(scene["changes"])
        changes = [change for change in previous if change["entity_id"] not in entity_ids]
        if len(changes) == len(previous):
            continue
        if changes:
            store.db.execute(
                "UPDATE light_scene SET changes=? WHERE id=?", (json.dumps(changes), scene["id"])
            )
        else:
            store.db.execute("DELETE FROM light_scene WHERE id=?", (scene["id"],))
