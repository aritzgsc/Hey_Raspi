"""Google Calendar de lectura con OAuth, PKCE y credenciales en la bóveda local."""

import base64
import hashlib
import json
import secrets
import time
from datetime import datetime, timedelta
from urllib.parse import urlencode

import httpx

SCOPE = "https://www.googleapis.com/auth/calendar.events.readonly"


def begin(vault, person_id: str, redirect: str) -> str:
    raw = vault.get("google.client")
    if not raw:
        raise ValueError("Carga las credenciales de escritorio de Google en Ajustes.")
    client = json.loads(raw)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    vault.set(
        "google.oauth." + person_id,
        json.dumps(
            {
                "state": state,
                "verifier": verifier,
                "redirect": redirect,
                "expires": time.time() + 600,
            }
        ),
    )
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
        {
            "client_id": client["client_id"],
            "redirect_uri": redirect,
            "response_type": "code",
            "scope": SCOPE,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "consent",
        }
    )


async def finish(vault, person_id: str, state: str, code: str) -> None:
    pending_key = "google.oauth." + person_id
    raw = vault.get(pending_key)
    if not raw:
        raise ValueError("El enlace de conexión ha caducado. Inicia la conexión de nuevo.")
    pending = json.loads(raw)
    if pending["expires"] < time.time() or not secrets.compare_digest(pending["state"], state):
        raise ValueError("El enlace de conexión no es válido.")
    client = json.loads(vault.get("google.client") or "{}")
    async with httpx.AsyncClient(timeout=12, trust_env=False) as http:
        response = await http.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client["client_id"],
                "client_secret": client["client_secret"],
                "code": code,
                "code_verifier": pending["verifier"],
                "redirect_uri": pending["redirect"],
                "grant_type": "authorization_code",
            },
        )
        response.raise_for_status()
        tokens = response.json()
    tokens["expires_at"] = time.time() + tokens.get("expires_in", 3600) - 60
    if not vault.set_if_current(
        "google.tokens." + person_id,
        json.dumps(tokens),
        guard=pending_key,
        expected=raw,
        consume=True,
    ):
        raise ValueError("Se ha cancelado la conexión pendiente.")


async def agenda(
    vault,
    identity,
    allow_voice: bool,
    transport=None,
    *,
    period=None,
    limit=5,
    query=None,
    daypart=None,
    on_date=None,
) -> dict:
    owner = identity.person_id
    if identity.channel == "voice" and (identity.role == "voice_local" or not allow_voice):
        return {
            "state": "DENIED",
            "text": "Abre el panel con tu cuenta y permite la lectura de tu agenda desde su micrófono.",
        }
    if identity.role == "guest" or identity.channel == "telegram_group":
        return {"state": "DENIED", "text": "El calendario requiere una cuenta personal."}
    token_key = "google.tokens." + owner
    raw = vault.get(token_key)
    if not raw:
        return {
            "state": "NEEDS_INPUT",
            "text": "Conecta tu cuenta de Google Calendar desde Ajustes.",
        }
    tokens = json.loads(raw)
    async with httpx.AsyncClient(timeout=9, trust_env=False, transport=transport) as http:
        if tokens.get("expires_at", 0) < time.time():
            client = json.loads(vault.get("google.client") or "{}")
            if not client.get("client_id") or not tokens.get("refresh_token"):
                return {
                    "state": "NEEDS_INPUT",
                    "text": "Vuelve a conectar Google Calendar desde Conexiones para renovar el permiso.",
                }
            response = await http.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": client["client_id"],
                    "client_secret": client["client_secret"],
                    "refresh_token": tokens["refresh_token"],
                    "grant_type": "refresh_token",
                },
            )
            if response.status_code == 400 and response.json().get("error") == "invalid_grant":
                return {
                    "state": "NEEDS_INPUT",
                    "text": "Vuelve a conectar Google Calendar desde Conexiones para renovar el permiso.",
                }
            response.raise_for_status()
            renewed = response.json()
            tokens.update(renewed)
            tokens["expires_at"] = time.time() + renewed.get("expires_in", 3600) - 60
            updated = json.dumps(tokens)
            if not vault.set_if_current(token_key, updated, guard=token_key, expected=raw):
                return {
                    "state": "NEEDS_INPUT",
                    "text": "La conexión ha cambiado. Vuelve a consultar la agenda.",
                }
            raw = updated
        now = datetime.now().astimezone()
        bounds = {"timeMin": now.isoformat()}
        exact_day = None
        if on_date:
            try:
                exact_day = datetime.strptime(on_date, "%Y-%m-%d").date()
            except ValueError:
                return {
                    "state": "NEEDS_INPUT",
                    "text": "Indica una fecha válida con día, mes y año.",
                }
            if period:
                return {"state": "NEEDS_INPUT", "text": "Elige una fecha concreta o un periodo."}
        if (daypart or exact_day) and not period:
            period = "today"
        if period:
            weekdays = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
            if period in weekdays:
                offset = (weekdays.index(period) - now.weekday()) % 7
            else:
                offset = {
                    "today": 0,
                    "tomorrow": 1,
                    "day_after_tomorrow": 2,
                    "week": 0,
                    "next_week": 7 - now.weekday(),
                    "weekend": max(0, 5 - now.weekday()),
                }[period]
            day = exact_day or (now.date() + timedelta(days=offset))
            span = 7 - day.weekday() if period in {"week", "next_week", "weekend"} else 1
            end = day + timedelta(days=span)
            if exact_day or offset or (period != "week" and (limit != 1 or query)):
                bounds["timeMin"] = (
                    datetime.combine(day, datetime.min.time()).astimezone().isoformat()
                )
            bounds["timeMax"] = datetime.combine(end, datetime.min.time()).astimezone().isoformat()
            if daypart:
                if span != 1:
                    return {
                        "state": "NEEDS_INPUT",
                        "text": "Indica un solo día para consultar esa franja.",
                    }
                start_hour, end_hour = {
                    "morning": (6, 12),
                    "afternoon": (12, 20),
                    "evening": (20, 24),
                }[daypart]
                midnight = datetime.combine(day, datetime.min.time())
                bounds["timeMin"] = (
                    (midnight + timedelta(hours=start_hour)).astimezone().isoformat()
                )
                bounds["timeMax"] = (midnight + timedelta(hours=end_hour)).astimezone().isoformat()
        params = {
            **bounds,
            **({"q": query} if query else {}),
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": limit,
        }
        events, seen_pages, seen_events = [], set(), set()
        incomplete = False
        for _ in range(5):
            response = await http.get(
                "https://www.googleapis.com/calendar/v3/calendars/primary/events",
                headers={"Authorization": "Bearer " + tokens["access_token"]},
                params=params,
            )
            if response.status_code == 401:
                return {
                    "state": "NEEDS_INPUT",
                    "text": "Vuelve a conectar Google Calendar desde Conexiones.",
                }
            response.raise_for_status()
            page = response.json()
            for event in page.get("items", []):
                start = event.get("start") or {}
                if event.get("status") == "cancelled" or not (
                    start.get("dateTime") or start.get("date")
                ):
                    continue
                eid = event.get("id")
                if eid and eid in seen_events:
                    continue
                seen_events.add(eid)
                events.append(event)
                if len(events) == limit:
                    break
            token = page.get("nextPageToken")
            incomplete = bool(token) and len(events) < limit
            if not incomplete or token in seen_pages:
                break
            seen_pages.add(token)
            params["pageToken"] = token
    if vault.get(token_key) != raw:
        return {
            "state": "NEEDS_INPUT",
            "text": "La conexión ha cambiado. Vuelve a consultar la agenda.",
        }
    summary = [
        {
            "title": item.get("summary", "Cita sin título")[:180],
            "start": item["start"].get("dateTime", item["start"].get("date")),
            "end": (item.get("end") or {}).get("dateTime") or (item.get("end") or {}).get("date"),
            "location": (item.get("location") or "")[:200],
            "url": item.get("htmlLink", "https://calendar.google.com"),
        }
        for item in events
    ]
    label = {
        "today": "de hoy",
        "tomorrow": "de mañana",
        "day_after_tomorrow": "de pasado mañana",
        "week": "de esta semana",
        "next_week": "de la semana que viene",
        "weekend": "del fin de semana",
    }.get(period or "", f"del {period}" if period else "")

    if on_date:
        label = f"del {exact_day:%d/%m/%Y}"
    if daypart:
        label += {
            "morning": " por la mañana",
            "afternoon": " por la tarde",
            "evening": " por la noche",
        }[daypart]

    def display(value):
        if value and "T" in value:
            return datetime.fromisoformat(value).astimezone().strftime("%d/%m a las %H:%M")
        return f"{value}, todo el día"

    heading = f"Tus citas {label}" if label else "Tus próximas citas"
    return {
        "state": "PARTIAL" if incomplete else "APPLIED",
        "text": ("La consulta está incompleta. " if incomplete and summary else "")
        + (
            f"{heading}. "
            + " ".join(f"{item['title']}, {display(item['start'])}." for item in summary)
            if summary
            else (
                "No se pudo revisar toda la agenda."
                if incomplete
                else f"No tienes citas {label or 'próximas'} en este calendario."
            )
        ),
        "events": summary,
        "sources": [{"title": "Google Calendar", "url": "https://calendar.google.com"}],
    }
