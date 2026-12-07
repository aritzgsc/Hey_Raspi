"""Extrae definiciones literales del índice local sin completar huecos con el modelo."""

import re

from heyraspi.core.router import action_text


def requests_definition(question: str) -> bool:
    plain = action_text(question)
    return bool(
        re.match(
            r"^(?:(?:me )?(?:puedes |podrias )?)?(?:(?:explica\w*|dime) )?(?:que (?:es|son|significa)|define|describe|explica\w*)\b",
            plain,
        )
    ) and not re.search(r"\b(?:como funciona|para que sirve|por que)\b", plain)


def local_definition(rows: list[dict], subject: str, question: str) -> tuple[dict, str] | None:
    if not requests_definition(question):
        return None
    subject = action_text(subject)
    if not subject:
        return None
    pattern = re.compile(
        r"^(?:(?:el|la|los|las|un|una) )?"
        + re.escape(subject)
        + r"\s+(?:es|son|designa|designan|se define como|se definen como|consiste en)\s+\S"
    )
    for row in rows:
        if row.get("match_mode") != "all_terms":
            continue
        for line in (row.get("content") or "").splitlines():
            if "|" in line:
                continue
            for sentence in re.split(r"(?<=[.!?])\s+", line.strip()):
                if len(sentence) <= 480 and pattern.match(action_text(sentence)):
                    return row, sentence
    return None
