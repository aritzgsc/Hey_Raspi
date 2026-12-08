"""API del hogar, preferencias y conexiones externas."""

import json
import os
import re
import secrets
from datetime import date, timedelta
from pathlib import Path
from string import Template
from typing import Literal
from urllib.parse import unquote, urlsplit

import httpx
from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from heyraspi.core.ambience import remove_scene_entities
from heyraspi.core.device_links import link_simulated
from heyraspi.core.models import Identity, Proposal
from heyraspi.integrations import google_calendar
from heyraspi.integrations.internet import InternetTools
from heyraspi.media import MusicPlayer, TrackDetails, cameras, snapshot
from heyraspi.preferences import (
    FloorPlan,
    PersonalPreferences,
    Placement,
    Preferences,
    load_plan,
    personal_preferences,
    preferences,
    save_value,
)
from heyraspi.voice.catalog import VOICES, voice_installed

ROOT = Path(__file__).resolve().parents[3]
CALENDAR_RESULT = Template(
    Path(__file__).with_name("calendar_result.html").read_text(encoding="utf-8")
)


def calendar_result(
    title: str, message: str, status: int = 200, theme: str = "dark"
) -> HTMLResponse:
    return HTMLResponse(
        CALENDAR_RESULT.substitute(
            title=title,
            message=message,
            theme=theme,
            result="connected" if status == 200 else "interrupted",
            mark="✓" if status == 200 else "!",
            action="Iniciar sesión en Raspi" if status == 401 else "Volver a Conexiones",
        ),
        status_code=status,
    )


class ConnectSecret(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service: Literal["google.weather", "alphavantage", "google.client", "brave.search"]
    value: str = Field(min_length=1, max_length=8000)


class Enabled(BaseModel):
    enabled: bool


class Track(BaseModel):
    id: str = Field(pattern=r"^[a-f0-9]{24}$")


class Playlist(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=1, max_length=300)


def playlist_url(value: str) -> str:
    if value.startswith("spotify:playlist:"):
        playlist_id = value.removeprefix("spotify:playlist:")
    else:
        try:
            url = urlsplit(value)
        except ValueError:
            raise HTTPException(422, "Pega el enlace de una playlist de Spotify.") from None
        match = re.fullmatch(r"/(?:intl-[a-z]{2}/)?playlist/([A-Za-z0-9]{22})/?", url.path)
        if url.scheme != "https" or url.netloc.lower() != "open.spotify.com" or not match:
            raise HTTPException(422, "Pega el enlace de una playlist de Spotify.")
        playlist_id = match[1]
    if not re.fullmatch(r"[A-Za-z0-9]{22}", playlist_id):
        raise HTTPException(422, "Pega el enlace de una playlist de Spotify.")
    return "https://open.spotify.com/playlist/" + playlist_id


class FixtureAction(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    action: Literal["on", "off", "play", "pause", "temperature", "volume", "position"]
    value: float | None = None


class FixtureBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["simulation", "module", "panel"]
    target: str | None = Field(default=None, max_length=2048)


class RealDeviceLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: str = Field(pattern=r"^[a-z_]+\.[a-z0-9_]{1,60}$")


class Profile(BaseModel):
    name: Literal["assistant", "responsive", "fast", "previous"]


def register(app, store, engine, voice, vault, user_dependency, admin_dependency):
    from heyraspi.web.house_scan import register_scan

    register_scan(app, store, user_dependency, admin_dependency)
    user_dep, admin_dep = Depends(user_dependency), Depends(admin_dependency)
    music = MusicPlayer(store.path.parent)
    app.state.music = music
    app.state.voice = voice
    internet = InternetTools(store)

    @app.get("/api/v1/preferences")
    def get_preferences(person: Identity = user_dep):
        return preferences(store).model_dump()

    @app.put("/api/v1/preferences")
    async def put_preferences(body: Preferences, person: Identity = admin_dep):
        previous = preferences(store)
        audio_fields = {
            "language",
            "voice",
            "speed",
            "volume",
            "input_device",
            "output_device",
            "stt_engine",
        }
        audio_changed = any(
            getattr(previous, field) != getattr(body, field) for field in audio_fields
        )
        if (
            body.stt_engine == "canary"
            and not (ROOT / ".local/models/canary-int8/encoder.int8.onnx").is_file()
        ):
            raise HTTPException(409, "El reconocimiento rápido todavía no está instalado.")
        if audio_changed:
            if not voice_installed(body.voice):
                raise HTTPException(409, "Esa voz todavía no está instalada.")
            if VOICES[body.voice][1] != body.language:
                raise HTTPException(422, "Elige una voz del mismo idioma que el reconocimiento.")
            listening = voice.continuous
            if listening and voice.state == "WAKE_LISTENING":
                await voice.close()
            elif voice.busy:
                raise HTTPException(409, "Espera a que Raspi termine de atender la petición.")
        save_value(store, "app.preferences", body.model_dump())
        if audio_changed:
            await voice.invalidate()
            if body.prepare_on_start and os.getenv("HEYRASPI_STT_MODEL"):
                voice.start_preparation()
            if listening:
                await voice.set_continuous(True)
        store.audit(person.person_id, "web", "preferences.updated", {})
        return body.model_dump()

    @app.get("/api/v1/me/preferences")
    def get_personal_preferences(person: Identity = user_dep):
        return personal_preferences(store, person.person_id)

    @app.put("/api/v1/me/preferences")
    def put_personal_preferences(body: PersonalPreferences, person: Identity = user_dep):
        if person.role == "guest" and body.calendar_voice:
            raise HTTPException(403, "La agenda requiere una cuenta de miembro o administrador.")
        save_value(store, "personal.preferences." + person.person_id, body.model_dump())
        return body

    @app.get("/api/v1/me/spotify/lists")
    def playlists(person: Identity = user_dep):
        return store.rows(
            "SELECT id,name,url FROM spotify_list WHERE owner=? ORDER BY name,id",
            (person.person_id,),
        )

    @app.post("/api/v1/me/spotify/lists", status_code=201)
    def add_playlist(body: Playlist, person: Identity = user_dep):
        url = playlist_url(body.url)
        playlist_id = secrets.token_hex(12)
        result = store.execute(
            "INSERT OR IGNORE INTO spotify_list(id,owner,name,url) "
            "SELECT ?,?,?,? WHERE (SELECT count(*) FROM spotify_list WHERE owner=?) < 50",
            (playlist_id, person.person_id, body.name, url, person.person_id),
        )
        if not result.rowcount:
            raise HTTPException(409, "Ya guardaste esa lista o has alcanzado el límite de 50.")
        return {"id": playlist_id, "name": body.name, "url": url}

    @app.delete("/api/v1/me/spotify/lists/{playlist_id}", status_code=204)
    def remove_playlist(playlist_id: str, person: Identity = user_dep):
        deleted = store.execute(
            "DELETE FROM spotify_list WHERE id=? AND owner=?", (playlist_id, person.person_id)
        )
        if not deleted.rowcount:
            raise HTTPException(404, "No se ha encontrado esa lista.")
        return Response(status_code=204)

    @app.get("/api/v1/home/activity")
    def home_activity(person: Identity = user_dep):
        today = date.today()
        first = today - timedelta(days=6)
        rows = store.rows(
            """SELECT date(created_at, 'localtime') AS day, count(*) AS total,
                      sum(state = 'APPLIED') AS verified FROM command
               WHERE owner=? AND action='device.set_state'
                 AND created_at >= strftime('%Y-%m-%dT%H:%M:%S', ?, 'utc')
               GROUP BY day""",
            (person.person_id, first.isoformat()),
        )
        counts = {row["day"]: row for row in rows}
        return {
            "days": [
                counts.get(day.isoformat(), {"day": day.isoformat(), "total": 0, "verified": 0})
                for day in (first + timedelta(days=i) for i in range(7))
            ]
        }

    @app.get("/api/v1/home/simulation")
    def fixture_states(person: Identity = user_dep):
        from heyraspi.gateway.plan_simulation import states

        return states(store, load_plan(store))

    @app.post("/api/v1/home/simulation/{fixture_id}")
    def simulate_fixture(fixture_id: str, body: FixtureAction, person: Identity = user_dep):
        from heyraspi.gateway.plan_simulation import change

        if person.role not in {"member", "admin"}:
            raise HTTPException(403, "Necesitas una cuenta del hogar para manejar el simulador.")
        # Lights always pass through the same executor, policy and confirmation as voice.
        kind = next((f.kind for f in load_plan(store).fixtures if f.entity_id == fixture_id), None)
        if kind not in {"tv", "cover", "sensor", "speaker"}:
            raise HTTPException(422, "Utiliza el control de luces del hogar.")
        try:
            return change(store, fixture_id, body.action, body.value, expected_kind=kind)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @app.delete("/api/v1/home/fixtures/{fixture_id}", status_code=204)
    def delete_fixture(fixture_id: str, person: Identity = admin_dep):
        with store.lock, store.db:
            store.db.execute("BEGIN IMMEDIATE")
            plan = load_plan(store)
            fixture = next((f for f in plan.fixtures if f.entity_id == fixture_id), None)
            if fixture is not None:
                plan.fixtures.remove(fixture)
                plan.placements = [p for p in plan.placements if p.entity_id != fixture_id]
                store.db.execute(
                    "UPDATE setting SET value=? WHERE key='home.plan'", (plan.model_dump_json(),)
                )
                store.db.execute("DELETE FROM plan_simulation WHERE fixture=?", (fixture_id,))
                if fixture.kind == "light":
                    remove_scene_entities(
                        store, {"light.plan_" + fixture_id.removeprefix("fixture.")}
                    )
                store.audit(
                    person.person_id,
                    "web",
                    "home.fixture.removed",
                    {"fixture_id": fixture_id, "name": fixture.name},
                )
        return Response(status_code=204)

    @app.put("/api/v1/home/fixtures/{fixture_id}/binding")
    def bind_fixture(fixture_id: str, body: FixtureBinding, person: Identity = admin_dep):
        from heyraspi.preferences import PlanFixture

        with store.lock, store.db:
            store.db.execute("BEGIN IMMEDIATE")
            plan = load_plan(store)
            index = next(
                (i for i, f in enumerate(plan.fixtures) if f.entity_id == fixture_id), None
            )
            if index is None:
                raise HTTPException(404, "El dispositivo ya no figura en el plano.")
            fixture = plan.fixtures[index]
            if (body.mode == "simulation") != (body.target is None):
                raise HTTPException(422, "Elige un módulo o indica su panel.")
            try:
                plan.fixtures[index] = PlanFixture.model_validate(
                    {
                        **fixture.model_dump(),
                        "simulate": body.mode == "simulation",
                        "linked_id": body.target if body.mode == "module" else None,
                        "panel_url": body.target if body.mode == "panel" else None,
                    }
                )
            except ValueError as error:
                raise HTTPException(
                    422, "Comprueba el identificador o la dirección del panel."
                ) from error
            if body.mode == "module" and any(p.entity_id == fixture_id for p in plan.placements):
                plan.placements = [p for p in plan.placements if p.entity_id != body.target]
            check_plan(plan)
            save_value(store, "home.plan", plan.model_dump())
        return plan.fixtures[index]

    @app.post("/api/v1/devices/{source_id}/link-real")
    def link_real(source_id: str, body: RealDeviceLink, person: Identity = admin_dep):
        try:
            fixture, replaced = link_simulated(store, person, source_id, body.target)
        except KeyError as error:
            raise HTTPException(404, "El equipo de origen no existe.") from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if replaced and hasattr(engine, "gateway"):
            engine.gateway.entities.pop(replaced, None)
        return fixture

    @app.get("/api/v1/home/plan")
    def get_plan(person: Identity = user_dep):
        suggested = not bool(store.rows("SELECT 1 FROM setting WHERE key='home.plan'"))
        plan = load_plan(store)
        if person.role == "guest":
            plan.controls = []
            for fixture in plan.fixtures:
                fixture.panel_url = None
            plan.placements = [p for p in plan.placements if not p.entity_id.startswith("panel.")]
        result = plan.model_dump()
        result["_suggested"] = suggested
        return result

    @app.put("/api/v1/home/plan/placement")
    def move_pin(body: Placement, person: Identity = admin_dep):
        with store.lock, store.db:
            store.db.execute("BEGIN IMMEDIATE")
            plan = load_plan(store)
            if not any(r.id == body.room_id for r in plan.rooms):
                raise HTTPException(409, "La estancia ha cambiado. Vuelve a abrir el plano.")
            known = store.rows(
                "SELECT 1 FROM entity JOIN device ON device.id=entity.device_id WHERE entity.id=? AND device.revoked_at IS NULL",
                (body.entity_id,),
            )
            markers = {c.entity_id for c in plan.controls} | {f.entity_id for f in plan.fixtures}
            if not known and body.entity_id not in markers:
                raise HTTPException(422, "El dispositivo ya no está en la casa.")
            others = [p for p in plan.placements if p.entity_id != body.entity_id]
            if len(others) >= 100:
                raise HTTPException(422, "El plano ya tiene cien dispositivos.")
            plan.placements = [*others, body]
            save_value(store, "home.plan", plan.model_dump())
        return body.model_dump()

    @app.put("/api/v1/home/plan/view")
    def select_model(body: dict, person: Identity = admin_dep):
        if body.get("view") != "builder":
            raise HTTPException(422, "Elige una maqueta válida.")
        with store.lock, store.db:
            store.db.execute("BEGIN IMMEDIATE")
            plan = load_plan(store)
            plan.view = body["view"]
            save_value(store, "home.plan", plan.model_dump())
        return {"view": plan.view}

    def check_plan(body: FloorPlan):
        from heyraspi.preferences import validate_plan

        try:
            validate_plan(store, body)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/api/v1/home/plan/preview")
    def preview_plan(body: FloorPlan, person: Identity = admin_dep):
        check_plan(body)
        return body.model_dump()

    @app.put("/api/v1/home/plan")
    def put_plan(body: FloorPlan, person: Identity = admin_dep):
        with store.lock, store.db:
            store.db.execute("BEGIN IMMEDIATE")
            check_plan(body)
            body.view = "builder"
            # Discard readings only for removed or retyped fixtures; a temporary rebind preserves them.
            rows = store.rows("SELECT fixture,kind FROM plan_simulation")
            current = {(f.entity_id, f.kind) for f in body.fixtures}
            for row in rows:
                if (row["fixture"], row["kind"]) not in current:
                    store.db.execute(
                        "DELETE FROM plan_simulation WHERE fixture=?", (row["fixture"],)
                    )
            save_value(store, "home.plan", body.model_dump())
            store.audit(person.person_id, "web", "home.plan.updated", {})
        return body.model_dump()

    @app.get("/api/v1/models/profiles")
    def model_profiles(person: Identity = admin_dep):
        path = ROOT / ".local/voice-profiles/profiles.json"
        installed = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        saved = store.rows("SELECT value FROM setting WHERE key='voice.profile'")
        return {
            "items": [
                {
                    "id": key,
                    "name": {
                        "assistant": "Anterior · Qwen Instruct 4B",
                        "responsive": "Ágil · Gemma 4 y búsqueda verificada",
                        "fast": "Ligero experimental · Qwen 3.5 2B",
                        "previous": "Referencia · large-v3 y Qwen 3.5 4B",
                    }.get(key, key),
                }
                for key in installed
            ],
            "selected": saved[0]["value"] if saved else "fast",
        }

    @app.post("/api/v1/models/profile")
    async def model_profile(body: Profile, person: Identity = admin_dep):
        if voice.busy or voice.continuous:
            raise HTTPException(409, "Silencia el micrófono antes de cambiar el modelo.")
        if not hasattr(engine, "client"):
            raise HTTPException(409, "Este cambio necesita el arranque normal de Raspi.")
        presets = json.loads(
            (ROOT / ".local/voice-profiles/profiles.json").read_text(encoding="utf-8")
        )
        result = await engine.client.call(
            "model.profile", {"identity": engine.actor(person), "name": body.name}
        )
        voice.model_override = presets[body.name]["HEYRASPI_STT_MODEL"]
        await voice.invalidate()
        return result

    @app.get("/api/v1/voice/catalog")
    def voice_catalog(person: Identity = user_dep):
        return {
            "voices": [
                {
                    "id": key,
                    "name": item[0],
                    "language": item[1],
                    "installed": voice_installed(key),
                }
                for key, item in VOICES.items()
            ],
            "continuous": voice.continuous,
            "wake_status": "experimental",
            "error": voice.last_error,
            "phrases": ["Oye Raspi", "Hey Raspi", "Ey Raspi"],
        }

    @app.post("/api/v1/voice/continuous")
    async def continuous(body: Enabled, person: Identity = admin_dep):
        return await voice.set_continuous(body.enabled)

    @app.post("/api/v1/voice/preview")
    async def preview(person: Identity = admin_dep):
        resume = voice.continuous
        if resume and voice.state == "WAKE_LISTENING":
            await voice.close()
        elif voice.busy:
            raise HTTPException(409, "Raspi está atendiendo una petición.")
        phrase = (
            "Hello, I am Raspi. This is my voice."
            if preferences(store).language == "en"
            else "Hola, soy Raspi. Así sonará mi voz."
        )
        try:
            await voice.notify(phrase)
        finally:
            saved = store.rows("SELECT value FROM setting WHERE key='voice.continuous'")
            if resume and saved and saved[0]["value"] == "true":
                await voice.set_continuous(True)
        return {"played": True}

    @app.get("/api/v1/connections")
    def connections(person: Identity = user_dep):
        return {
            **internet.status(),
            "google_client": bool(vault.get("google.client")),
            "calendar": bool(vault.get("google.tokens." + person.person_id)),
            "camera": "on_demand",
            "soloist_installed": any(
                (ROOT / ".local/soloist" / name).is_file() for name in ("soloist", "soloist.exe")
            ),
        }

    @app.put("/api/v1/connections/secret")
    def connect_secret(body: ConnectSecret, person: Identity = admin_dep):
        value = body.value.strip()
        if body.service == "google.client":
            try:
                raw = json.loads(value)
                client = raw.get("installed", raw) if isinstance(raw, dict) else None
                if not isinstance(client, dict) or not all(
                    isinstance(client.get(key), str) and client[key]
                    for key in ("client_id", "client_secret")
                ):
                    raise ValueError
                value = json.dumps(
                    {"client_id": client["client_id"], "client_secret": client["client_secret"]}
                )
            except (ValueError, TypeError):
                raise HTTPException(
                    422, "Pega el JSON de una aplicación de escritorio de Google."
                ) from None
        vault.set(body.service, value)
        store.audit(person.person_id, "web", "connection.configured", {"service": body.service})
        return {"saved": True}

    @app.delete("/api/v1/connections/calendar")
    def disconnect_calendar(person: Identity = user_dep):
        store.execute(
            "DELETE FROM setting WHERE key IN (?,?)",
            (
                "secret.google.tokens." + person.person_id,
                "secret.google.oauth." + person.person_id,
            ),
        )
        if vault.get("google.voice_owner") == person.person_id:
            store.execute("DELETE FROM setting WHERE key='secret.google.voice_owner'")
        return {"disconnected": True}

    @app.post("/api/v1/connections/calendar")
    def connect_calendar(request: Request, person: Identity = user_dep):
        if person.role == "guest":
            raise HTTPException(
                403, "El calendario requiere una cuenta de miembro o administrador."
            )
        if request.url.hostname not in {"127.0.0.1", "localhost"}:
            raise HTTPException(
                409,
                "La autorización OAuth de Google utiliza un callback loopback. La conexión nueva desde HTTPS LAN está pendiente de adaptación; no cambies a HTTP ni expongas Raspi.",
            )
        redirect = str(request.base_url).rstrip("/") + "/api/v1/connections/calendar/callback"
        try:
            url = google_calendar.begin(vault, person.person_id, redirect)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        response = JSONResponse({"url": url})
        response.set_cookie(
            request.app.state.session_cookie,
            request.cookies[request.app.state.session_cookie],
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
            max_age=28800,
        )
        return response

    @app.get("/api/v1/connections/calendar/callback", response_class=HTMLResponse)
    async def calendar_callback(request: Request):
        try:
            person = user_dependency(request)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
            return calendar_result(
                "Vuelve a iniciar sesión",
                "Abre tu sesión de Raspi en este navegador y vuelve a conectar tu agenda.",
                status=401,
            )
        theme = personal_preferences(store, person.person_id).theme
        if person.role == "guest":
            return calendar_result(
                "Tu cuenta de invitado no puede conectar una agenda",
                "Usa una cuenta de miembro o administrador de Raspi para vincular tu calendario.",
                status=403,
                theme=theme,
            )
        if request.query_params.get("error") == "access_denied":
            return calendar_result(
                "Has cancelado la conexión",
                "Puedes volver a Conexiones y autorizar el acceso a tu agenda cuando quieras.",
                status=400,
                theme=theme,
            )
        try:
            await google_calendar.finish(
                vault,
                person.person_id,
                request.query_params.get("state", ""),
                request.query_params.get("code", ""),
            )
        except (ValueError, KeyError, httpx.HTTPError):
            return calendar_result(
                "No se completó la conexión",
                "Vuelve a Conexiones, pulsa «Conectar mi agenda» y autoriza el acceso en Google.",
                status=400,
                theme=theme,
            )
        return calendar_result(
            "Google Calendar conectado",
            "Ya puedes pedirle a Raspi que te lea tus próximas citas.",
            theme=theme,
        )

    @app.get("/api/v1/media/tracks")
    async def tracks(person: Identity = user_dep):
        if hasattr(engine, "client"):
            return await engine.client.call("media.status", {"identity": engine.actor(person)})
        return {"items": engine.media.tracks(), "playing": engine.media.playing}

    @app.post("/api/v1/media/upload")
    async def upload(request: Request, person: Identity = admin_dep):
        extension = request.headers.get("x-file-extension", "").lower()
        if extension not in {"mp3", "wav", "ogg", "flac", "m4a"}:
            raise HTTPException(422, "Usa una canción MP3, WAV, OGG, FLAC o M4A.")
        if len(music.tracks()) >= 100:
            raise HTTPException(409, "La biblioteca admite hasta cien pistas.")
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > 24_000_000:
                raise HTTPException(413, "La pista supera los 24 MB.")
        track_id = secrets.token_hex(12)
        filename = music.directory / (track_id + "." + extension)
        filename.write_bytes(data)
        name = unquote(request.headers.get("x-file-name", "Pista local." + extension))[:120]
        music.save_details(track_id, TrackDetails(name=name.strip() or "Pista local"))
        return {"id": track_id}

    @app.put("/api/v1/media/tracks/{track_id}")
    def track_details(track_id: str, body: TrackDetails, person: Identity = admin_dep):
        try:
            music.save_details(track_id, body)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from None
        return body

    @app.post("/api/v1/media/play")
    async def play(body: Track, person: Identity = user_dep):
        if voice.busy and voice.state != "WAKE_LISTENING":
            raise HTTPException(409, "Raspi está atendiendo una petición de voz.")
        result = await engine.execute(person, Proposal("media.play", {"query": body.id}))
        return {"playing": body.id if result["state"] == "APPLIED" else None, **result}

    @app.post("/api/v1/media/stop")
    async def stop(person: Identity = user_dep):
        result = await engine.execute(person, Proposal("media.stop", {}))
        return {"playing": None, **result}

    @app.get("/api/v1/camera/devices")
    async def camera_devices(person: Identity = admin_dep):
        return {"devices": await cameras()}

    @app.get("/api/v1/camera/snapshot")
    async def camera_snapshot(name: str, person: Identity = admin_dep):
        try:
            photo = await snapshot(name)
        except (OSError, ValueError, TimeoutError):
            raise HTTPException(
                503, "No se pudo abrir la cámara. Comprueba que esté conectada y disponible."
            ) from None
        return Response(photo, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/assistant/conversation/reset")
    async def reset_conversation(person: Identity = user_dep):
        result = await engine.reset_conversation(person)
        if not result.get("reset"):
            raise HTTPException(409, result.get("detail", "No se pudo iniciar un chat nuevo."))
        return result

    @app.get("/api/v1/assistant/context")
    async def assistant_context(person: Identity = admin_dep):
        if hasattr(engine, "assistant_context"):
            return engine.assistant_context(person)
        return {
            "state": "ready",
            "tools": list(__import__("heyraspi.core.tools", fromlist=["TOOLS"]).TOOLS),
        }
