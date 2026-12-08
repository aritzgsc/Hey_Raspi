"""Respuestas extractivas. El texto y las fechas proceden de una fuente de este turno."""

import re
from urllib.parse import urlparse

from heyraspi.core.router import action_text
from heyraspi.integrations.internet import DATED_EVENTS, EVIDENCE_DATE, search_terms, words

CHRONOLOGY = re.compile(
    r"^(?:cuando|en que (?:ano|fecha)|que (?:ano|dia)) (" + "|".join(DATED_EVENTS) + r") (.+)$"
)
METHOD = re.compile(r"^(?:(?:en la web|en internet):?\s+)?como ([a-z]+(?:ar|er|ir)) (.+)$")
ADVICE = re.compile(
    r"\b(?:se recomienda|conviene|hay que|se debe|deben?|pueden?|requieren?)\s+(.+)"
)
UNCERTAIN = re.compile(
    r"\b(?:no|nunca|jamas|quiza(?:s)?|probablemente|habria|podria|se preve|se desconoce)\b"
)
FOLLOWED_BY_DATE = re.compile(r"^[:\s]*(?:(?:oficialmente|oficial|finalmente) )?(?:(?:el|en) )?$")
EVENT_COMPLEMENT = re.compile(r"^\s+(?:como|en|a|al) [\w .'-]{1,100} (?:el|en) $")


def date_question(question):
    return CHRONOLOGY.fullmatch(action_text(question))


def procedure_question(question):
    return METHOD.fullmatch(action_text(question))


def sentences(passage):
    for line in re.split(r"(?<=[.!?])\s+|[\n;]+", passage.strip()):
        if 24 <= len(line) <= 480 and not re.search(r"[<>{}«»]|…|\.\.\.", line):
            yield line


def date_evidence(request, row):
    verb, subject = request.groups()
    actor, _, place = (
        subject.partition(" a ") if verb in {"llego", "llegaron"} else (subject, "", "")
    )
    place_words = search_terms(place)
    actor = re.sub(r"^(?:el|la|los|las|un|una) ", "", actor)
    title = re.sub(r"^(?:el|la|los|las) ", "", action_text(row["title"]))
    title = re.split(r" (?:-|–|—|\|) ", title, maxsplit=1)[0]
    title_scope = actor == title
    subject_phrase = r"(?:(?:el|la|los|las|un|una) )?" + re.escape(actor)
    passage = row["passage"]
    if title_scope:
        # En un artículo sobre la entidad, una cláusula de evento puede omitir el sujeto.
        passage = re.sub(
            r",\s*(?=(?:(?:fue|ha sido)\s+)?(?:" + DATED_EVENTS[verb] + r")\b)",
            "\n",
            passage,
            flags=re.IGNORECASE,
        )
    for sentence in sentences(passage):
        plain = action_text(sentence)
        events = list(re.finditer(r"\b(?:" + DATED_EVENTS[verb] + r")\b", plain))
        dates = list(EVIDENCE_DATE.finditer(plain))
        if len(events) != 1 or len(dates) != 1 or UNCERTAIN.search(plain):
            continue
        event, date = events[0], dates[0]
        if date.start() < event.end():
            continue
        before, between = plain[: event.start()].strip(), plain[event.end() : date.start()]
        # La entidad debe ser el sujeto del suceso, o figurar en el título si el sujeto está elidido.
        linked = re.fullmatch(subject_phrase + r"(?: fue| ha sido)?", before)
        implicit = title_scope and re.fullmatch(
            r"(?:el equipo|la tripulacion|los astronautas|sus tripulantes|fue|ha sido)?", before
        )
        after = not before and re.fullmatch(r"\s+" + subject_phrase + r"\s+(?:en |el )?", between)
        modifier = FOLLOWED_BY_DATE.fullmatch(between) or (
            EVENT_COMPLEMENT.fullmatch(between)
            and not re.search(r"\b(?:y|pero|aunque|cuando|donde|que)\b", between)
        )
        if not (after or (linked or implicit) and modifier):
            continue
        # «Alunizar» identifica la Luna. Para otros destinos exigimos el lugar escrito.
        if place_words and not (
            place_words <= words(plain) or place_words == {"luna"} and event[0].startswith("aluniz")
        ):
            continue
        related = verb == "se fundo" and "inaugur" in event[0]
        yield sentence, date[0], related


def describe(row, sentence):
    source = row["source"] or urlparse(row["url"]).hostname or "la fuente"
    if row["origin"] == "snippet":
        return f"El extracto de {source} dice «{sentence}»", "PARTIAL"
    return f"Según {source}, «{sentence}»", "APPLIED"


def verified_quote(question, rows):
    if request := date_question(question):
        matches = [
            (row, sentence, date, related)
            for row in rows
            for sentence, date, related in date_evidence(request, row)
        ]
        article_urls = {
            row["url"]
            for row, _, _, related in matches
            if row["origin"] == "article" and not related
        }
        matches = [
            match
            for match in matches
            if match[0]["origin"] != "snippet" or match[0]["url"] not in article_urls
        ]
        exact = [match for match in matches if not match[3]]
        matches = exact or matches
        if len({date for _, _, date, _ in matches}) > 1:
            return "Las fuentes dan fechas distintas para ese suceso.", "PARTIAL"
        if matches:
            row, sentence, _, related = max(
                matches, key=lambda match: match[0]["origin"] != "snippet"
            )
            answer, state = describe(row, sentence)
            if related:
                return answer + ". El pasaje solo fecha la inauguración.", "PARTIAL"
            return answer, state
    elif method := procedure_question(question):
        action, item = method.groups()
        focus = search_terms(item)
        for row in sorted(rows, key=lambda row: row["origin"] == "snippet"):
            for sentence in sentences(row["passage"]):
                plain = action_text(sentence)
                signal = ADVICE.search(plain)
                if (
                    signal
                    and focus
                    and focus <= search_terms(plain[: signal.start()])
                    and re.search(r"\b" + re.escape(action) + r"\b", plain[: signal.start()])
                    and len(search_terms(signal[1]) - focus) >= 2
                    and plain != action_text(row["title"])
                ):
                    return describe(row, sentence)
    return None
