import asyncio
import contextlib
import json
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from heyraspi.core.ambience import remove_scene_entities
from heyraspi.core.engine import Engine
from heyraspi.core.models import Identity, PolicyError, Proposal
from heyraspi.core.tools import TOOLS
from heyraspi.gateway.physical import PhysicalNode
from heyraspi.gateway.simulated import SimulatedGateway, registered_simulators
from heyraspi.memory.store import Store, canonical, now
from heyraspi.plugins.registry import TimerRegistry
from heyraspi.preferences import Placement, load_plan
from heyraspi.voice.errors import VoiceUnavailable
from heyraspi.voice.service import VoiceService
from heyraspi.web.security import (
    RequestBodyLimit,
    Sessions,
    password_hash,
    password_matches,
    token_hash,
)
from heyraspi.web.system_monitor import HostMonitor, command_history

logger = logging.getLogger(__name__)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


PasswordValue = Annotated[
    str, StringConstraints(strip_whitespace=False, min_length=1, max_length=128)
]


class Credentials(Input):
    username: str = Field(pattern=r"^[a-z][a-z0-9_]{2,31}$")
    password: PasswordValue


DisplayName = Annotated[str, Field(min_length=1, max_length=60, pattern=r"^[^\x00-\x1f\x7f]+$")]


class AdminSetup(Credentials):
    setup_token: str = Field(min_length=1, max_length=128)
    display_name: DisplayName | None = None


class Invitation(Input):
    role: Literal["member", "guest"]


class Registration(Credentials):
    display_name: DisplayName
    code: str = Field(min_length=1, max_length=64)


class ProfileUpdate(Input):
    display_name: DisplayName


class PasswordChange(Input):
    current_password: PasswordValue
    new_password: Annotated[PasswordValue, Field(min_length=12)]


class Chat(Input):
    text: str = Field(min_length=1, max_length=4000)
    request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,80}$")


class Naming(Input):
    name: str = Field(min_length=1, max_length=60)
    area: str = Field(min_length=1, max_length=60)


class RiskPolicy(Input):
    risk: int = Field(ge=1, le=2)


class EnrollmentTest(Input):
    token: str = Field(min_length=1, max_length=128)


class Confirmation(Input):
    accept: bool = True


class TelegramConfig(Input):
    token: str = Field(pattern=r"^[0-9]{6,15}:[A-Za-z0-9_-]{20,100}$", max_length=128)
    user_id: int = Field(gt=0)
    chat_id: int


class PluginControl(Input):
    enabled: bool


class PluginInstallation(Input):
    installed: bool = Field(strict=True)


class SceneCapture(Input):
    name: str = Field(min_length=1, max_length=48)
    lights: list[Annotated[str, Field(pattern=r"^light\.[a-z0-9_]+$", max_length=80)]] = Field(
        min_length=1, max_length=64
    )


class ShoppingChange(Input):
    items: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        min_length=1, max_length=12
    )


class TimerCreate(Input):
    seconds: int = Field(strict=True, ge=1, le=86400)


class MemoryNote(Input):
    text: str = Field(min_length=1, max_length=2000)


class Mute(Input):
    muted: bool


class Person(Credentials):
    role: Literal["member", "guest"] = "member"


def create_app(
    data_dir: str | Path | None = None, bootstrap_token: str | None = None, gateway: Any = None
) -> FastAPI:
    directory = Path(data_dir or os.getenv("HEYRASPI_DATA_DIR") or ".local/state")
    directory.mkdir(parents=True, exist_ok=True)
    store = Store(directory / "heyraspi.sqlite")
    monitor = HostMonitor(directory)
    gateway = gateway or SimulatedGateway()
    for row in registered_simulators(store):
        gateway.add_node(row["id"], row["name"], row["area"], kinds=set(row["kinds"].split(",")))
    for row in store.rows("SELECT id,policy FROM entity WHERE policy IS NOT NULL"):
        if row["id"] in gateway.entities:
            gateway.entities[row["id"]]["risk"] = json.loads(row["policy"]).get("risk", 1)
    sessions = Sessions(store)
    # Cookies are scoped by hostname, not port. Isolate the two house sessions.
    session_cookie = "heyraspi_session"
    if directory.parent.name == "houses" and directory.name in {"fisica", "personal"}:
        session_cookie += "_" + directory.name
    tls_required = os.getenv("HEYRASPI_WEB_TLS_REQUIRED") == "1"
    allowed_hosts = [h for h in os.getenv("HEYRASPI_WEB_ALLOWED_HOSTS", "").split(",") if h]
    if tls_required and (not allowed_hosts or any("*" in h for h in allowed_hosts)):
        raise ValueError("HTTPS requiere una lista de hosts concretos del certificado.")
    engine: Any
    endpoint = os.getenv("HEYRASPI_CORE_ENDPOINT")
    if endpoint:
        from heyraspi.core.rpc import CoreClient, RemoteEngine

        engine = RemoteEngine(
            store, CoreClient(endpoint, (directory / "ipc.token").read_text().strip())
        )
    else:
        from heyraspi.llm.laya import Laya

        engine = Engine(store, gateway)
        engine.laya = Laya.configured(directory)
    if not endpoint and os.getenv("HEYRASPI_LLM_MODEL"):
        from heyraspi.llm.backends import OllamaModel

        engine.model = OllamaModel(os.environ["HEYRASPI_LLM_MODEL"])
    token_file = directory / "setup.token"
    if bootstrap_token is None:
        if not token_file.exists():
            token_file.write_text(secrets.token_urlsafe(32), encoding="utf-8")
            token_file.chmod(0o600)
        bootstrap_token = token_file.read_text(encoding="utf-8").strip()
    voice = VoiceService(engine)
    from heyraspi.secrets import Vault

    vault = Vault(store, directory)

    async def scheduler() -> None:
        while True:
            engine.due_timers()
            for timer in store.rows(
                "SELECT id FROM scheduled WHERE owner='voice_local' AND state='fired' LIMIT 8"
            ):
                if not voice.busy:
                    try:
                        await voice.notify("Tu temporizador ha terminado.")
                        store.execute(
                            "UPDATE scheduled SET state='notified' WHERE id=? AND state='fired'",
                            (timer["id"],),
                        )
                    except (ValueError, RuntimeError, OSError):
                        pass
            await asyncio.sleep(0.5)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        gpio_controller = None
        button_pin = os.getenv("HEYRASPI_GPIO_BUTTON_PIN", "").strip()
        led_pin = os.getenv("HEYRASPI_GPIO_LED_PIN", "").strip()
        app.state.gpio_status = {"enabled": False, "reason": "GPIO no configurado"}
        if button_pin or led_pin:
            try:
                if not button_pin or not led_pin:
                    raise ValueError(
                        "Configura tanto HEYRASPI_GPIO_BUTTON_PIN como HEYRASPI_GPIO_LED_PIN."
                    )
                led_polarity = os.getenv("HEYRASPI_GPIO_LED_ACTIVE_HIGH", "true").strip().casefold()
                if led_polarity not in {"true", "false", "1", "0"}:
                    raise ValueError("HEYRASPI_GPIO_LED_ACTIVE_HIGH debe ser true o false.")
                from heyraspi.hardware.gpio import RaspberryGPIO

                gpio_controller = RaspberryGPIO(
                    voice,
                    int(button_pin),
                    int(led_pin),
                    led_active_high=led_polarity in {"true", "1"},
                )
                app.state.gpio_status = {
                    "enabled": True,
                    "button_pin": int(button_pin),
                    "led_pin": int(led_pin),
                }
            except Exception as exc:
                app.state.gpio_status = {"enabled": False, "reason": str(exc)}
                logger.warning("GPIO de Raspberry Pi no disponible: %s", exc)

        task = asyncio.create_task(scheduler())
        from heyraspi.preferences import preferences

        if os.getenv("HEYRASPI_STT_MODEL") and preferences(store).prepare_on_start:
            voice.start_preparation()
        wake_setting = store.rows("SELECT value FROM setting WHERE key='voice.continuous'")
        if not voice.privacy_muted and wake_setting and wake_setting[0]["value"] == "true":
            try:
                await voice.set_continuous(True)
            except VoiceUnavailable as exc:
                voice.last_error = str(exc)
                voice.change("ERROR")
                logger.warning("Escucha física no disponible: %s", exc)
        telegram_task = None
        if vault.get("telegram.token"):
            from heyraspi.channels.telegram import run_configured

            telegram_task = asyncio.create_task(
                run_configured(directory, engine, voice.transcribe_note)
            )
        yield
        if telegram_task:
            telegram_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await telegram_task
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await voice.close()
        if gpio_controller is not None:
            await gpio_controller.close()
        app.state.music.stop()
        store.close()

    app = FastAPI(
        title="HEY RASPI",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.store, app.state.engine, app.state.sessions = store, engine, sessions
    app.state.session_cookie = session_cookie
    app.state.tls_required = tls_required

    app.add_middleware(RequestBodyLimit)
    if tls_required:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts, www_redirect=False)

    @app.middleware("http")
    async def protections(request: Request, call_next: Any):
        if tls_required and request.url.scheme != "https":
            return JSONResponse({"detail": "HTTPS obligatorio"}, status_code=400)
        origin = request.headers.get("origin")
        if origin and origin.rstrip("/") != str(request.base_url).rstrip("/"):
            return JSONResponse({"detail": "Origen no permitido"}, status_code=403)
        response = await call_next(request)
        response.headers.update(
            {
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; worker-src 'self' blob:; style-src 'self'; connect-src 'self' blob:; img-src 'self' data: blob:; font-src 'self'; media-src 'self' blob: https://stream.radioparadise.com; frame-src https://open.spotify.com; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
                "Permissions-Policy": "camera=(), microphone=(self), geolocation=(self)",
                "Cache-Control": "no-store",
            }
        )
        # Vosk 0.0.8 embeds an older Emscripten runtime that uses new Function.
        # Only the extracted, local dedicated worker receives this permission.
        # The document and all other scripts retain the strict policy above.
        if request.url.path == "/static/wake-assets/vosk-worker.js" and response.status_code == 200:
            model_url = str(request.base_url).rstrip("/") + "/static/wake-assets/model.tar.gz"
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; script-src 'unsafe-eval'; "
                f"connect-src {model_url} data:; worker-src 'none'; object-src 'none'"
            )
        if tls_required:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    @app.exception_handler(PolicyError)
    async def policy_error(_: Request, exc: PolicyError):
        return JSONResponse(
            {"type": "policy", "title": "Acción no permitida", "detail": str(exc)}, status_code=403
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_: Request, exc: RequestValidationError):
        return JSONResponse(
            {
                "type": "validation",
                "title": "Entrada no válida",
                "detail": "Comprueba los campos y sus límites.",
            },
            status_code=422,
        )

    def identity(request: Request) -> Identity:
        session = sessions.get(request.cookies.get(session_cookie, ""))
        if session is None:
            raise HTTPException(401, "Inicia sesión")
        person, csrf = session
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not secrets.compare_digest(
            request.headers.get("x-csrf-token", ""), csrf
        ):
            raise HTTPException(403, "La sesión necesita un token CSRF válido")
        return person

    def admin(person: Annotated[Identity, Depends(identity)]) -> Identity:
        if person.role != "admin":
            raise HTTPException(403, "Esta acción necesita un administrador")
        return person

    User = Annotated[Identity, Depends(identity)]
    Admin = Annotated[Identity, Depends(admin)]

    @app.get("/api/v1/setup")
    def setup_state():
        return {
            "required": not bool(store.rows("SELECT id FROM person WHERE role='admin'")),
            "audio_location": "navegador",
            "physical_audio_location": "servidor",
            "pi_verified": False,
        }

    @app.post("/api/v1/setup/admin", status_code=201)
    async def setup_admin(body: AdminSetup):
        if not secrets.compare_digest(body.setup_token.encode(), (bootstrap_token or "").encode()):
            raise HTTPException(403, "Clave de primer arranque incorrecta")
        if body.username == "voice_local":
            raise HTTPException(422, "Ese nombre está reservado para la voz ambiental.")
        if len(body.password) < 12:
            raise HTTPException(422, "Usa al menos 12 caracteres")
        encoded = await asyncio.to_thread(password_hash, body.password)
        with store.lock, store.db:
            if store.rows("SELECT id FROM person WHERE role='admin'"):
                raise HTTPException(409, "El primer arranque ya se completó")
            store.db.execute(
                "INSERT INTO person VALUES(?,?,?,?,?,?)",
                (body.username, body.display_name or body.username, "admin", encoded, None, now()),
            )
        store.audit(body.username, "web", "setup.completed", {})
        return {"created": True}

    @app.post("/api/v1/auth/login")
    async def login(body: Credentials, request: Request):
        key = request.client.host if request.client else "local"
        if sessions.rate_limited(key):
            raise HTTPException(429, "Demasiados intentos. Espera un minuto.")
        rows = store.rows("SELECT id,pw_hash FROM person WHERE id=?", (body.username,))
        valid = bool(
            rows
            and rows[0]["pw_hash"]
            and await asyncio.to_thread(password_matches, body.password, rows[0]["pw_hash"])
        )
        if not valid:
            sessions.failed_login(key)
            raise HTTPException(401, "Usuario o contraseña incorrectos")
        with store.lock:
            if not store.rows(
                "SELECT id FROM person WHERE id=? AND pw_hash=?",
                (body.username, rows[0]["pw_hash"]),
            ):
                raise HTTPException(401, "La contraseña ha cambiado. Vuelve a entrar.")
            return start_session(body.username, request)

    def start_session(username: str, request: Request, status: int = 200):
        token, csrf = sessions.create(username)
        response = JSONResponse({"csrf": csrf}, status_code=status)
        response.set_cookie(
            session_cookie,
            token,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
            max_age=28800,
        )
        return response

    @app.post("/api/v1/people/invitations", status_code=201)
    def invite(body: Invitation, person: Admin):
        code = secrets.token_hex(8).upper()
        expires = time.time() + 86400
        with store.lock, store.db:
            store.db.execute("DELETE FROM account_invitation WHERE expires_at<=?", (time.time(),))
            store.db.execute(
                "INSERT INTO account_invitation VALUES(?,?,?)",
                (token_hash(code), body.role, expires),
            )
        store.audit(person.person_id, "web", "invitation.created", {"role": body.role})
        return {
            "code": "-".join(code[i : i + 4] for i in range(0, len(code), 4)),
            "expires_at": expires,
        }

    @app.post("/api/v1/auth/register", status_code=201)
    async def register_account(body: Registration, request: Request):
        if body.username == "voice_local" or len(body.password) < 12:
            raise HTTPException(
                422, "Elige un usuario disponible y una contraseña de al menos 12 caracteres."
            )
        fingerprint = token_hash(body.code.replace("-", "").replace(" ", "").upper())
        key = "invite:" + (request.client.host if request.client else "local")
        if sessions.rate_limited(key):
            raise HTTPException(429, "Demasiados intentos. Espera un minuto.")
        invitation = store.rows(
            "SELECT role FROM account_invitation WHERE token_hash=? AND expires_at>?",
            (fingerprint, time.time()),
        )
        if not invitation:
            sessions.failed_login(key)
            raise HTTPException(
                403, "El código ha caducado o ya se ha usado. Pide una invitación nueva."
            )
        encoded = await asyncio.to_thread(password_hash, body.password)
        with store.lock, store.db:
            consumed = store.db.execute(
                "DELETE FROM account_invitation WHERE token_hash=? AND expires_at>?",
                (fingerprint, time.time()),
            )
            if consumed.rowcount != 1:
                raise HTTPException(
                    403, "El código ha caducado o ya se ha usado. Pide una invitación nueva."
                )
            created = store.db.execute(
                "INSERT OR IGNORE INTO person VALUES(?,?,?,?,?,?)",
                (body.username, body.display_name, invitation[0]["role"], encoded, None, now()),
            )
            if created.rowcount != 1:
                raise HTTPException(409, "Ese usuario ya existe. Elige otro.")
        store.audit(body.username, "web", "account.registered", {"role": invitation[0]["role"]})
        return start_session(body.username, request, 201)

    @app.get("/api/v1/me")
    def me(request: Request, person: User):
        current = sessions.get(request.cookies.get(session_cookie, ""))
        if current is None:
            raise HTTPException(401)
        profile = store.rows("SELECT display_name FROM person WHERE id=?", (person.person_id,))[0]
        return {
            "username": person.person_id,
            "display_name": profile["display_name"],
            "role": person.role,
            "csrf": current[1],
        }

    @app.patch("/api/v1/me")
    def edit_profile(body: ProfileUpdate, person: User):
        store.execute(
            "UPDATE person SET display_name=? WHERE id=?", (body.display_name, person.person_id)
        )
        return {"display_name": body.display_name}

    @app.put("/api/v1/me/password")
    async def change_password(body: PasswordChange, request: Request, person: User):
        key = "password:" + person.person_id
        if sessions.rate_limited(key):
            raise HTTPException(429, "Demasiados intentos. Espera un minuto.")
        previous = store.rows("SELECT pw_hash FROM person WHERE id=?", (person.person_id,))[0][
            "pw_hash"
        ]
        if not await asyncio.to_thread(password_matches, body.current_password, previous):
            sessions.failed_login(key)
            raise HTTPException(403, "La contraseña actual es incorrecta.")
        if body.current_password == body.new_password:
            raise HTTPException(422, "Elige una contraseña diferente de la actual.")
        encoded = await asyncio.to_thread(password_hash, body.new_password)
        with store.lock, store.db:
            changed = store.db.execute(
                "UPDATE person SET pw_hash=? WHERE id=? AND pw_hash=?",
                (encoded, person.person_id, previous),
            )
            if changed.rowcount != 1:
                raise HTTPException(409, "La contraseña ha cambiado. Vuelve a entrar.")
            store.db.execute(
                "DELETE FROM session WHERE person_id=? AND id<>?",
                (person.person_id, token_hash(request.cookies[session_cookie])),
            )
        store.audit(person.person_id, "web", "account.password_changed", {})
        return {"ok": True}

    @app.post("/api/v1/auth/logout")
    def logout(request: Request, person: User):
        store.execute(
            "DELETE FROM session WHERE id=?",
            (token_hash(request.cookies.get(session_cookie, "")),),
        )
        response = JSONResponse({"ok": True})
        response.delete_cookie(
            session_cookie, secure=request.url.scheme == "https", httponly=True, samesite="lax"
        )
        return response

    @app.get("/api/v1/people")
    def household_accounts(person: Admin):
        return store.rows(
            "SELECT id AS username,display_name,role FROM person ORDER BY display_name,id"
        )

    @app.post("/api/v1/people", status_code=201)
    async def add_person(body: Person, person: Admin):
        if body.username == "voice_local":
            raise HTTPException(422, "Ese nombre está reservado para la voz ambiental.")
        if len(body.password) < 12:
            raise HTTPException(422, "Usa al menos 12 caracteres")
        created = store.execute(
            "INSERT OR IGNORE INTO person VALUES(?,?,?,?,?,?)",
            (
                body.username,
                body.username,
                body.role,
                await asyncio.to_thread(password_hash, body.password),
                None,
                now(),
            ),
        )
        if not created.rowcount:
            raise HTTPException(409, "La persona ya existe")
        store.audit(
            person.person_id, "web", "person.created", {"id": body.username, "role": body.role}
        )
        return {"created": True}

    @app.get("/api/v1/entities")
    async def entities(person: User):
        if endpoint:
            return await engine.client.call("entities", {"identity": engine.actor(person)})
        from heyraspi.core.catalog import sync_rooms

        sync_rooms(engine)
        return list(gateway.entities.values())

    @app.post("/api/v1/chat")
    async def chat(body: Chat, person: User):
        try:
            return await engine.handle(person, body.text, request_id=body.request_id)
        except PolicyError:
            raise
        except Exception as exc:
            import traceback

            reference = body.request_id or secrets.token_hex(12)
            frames = [
                (frame.name, frame.lineno) for frame in traceback.extract_tb(exc.__traceback__)
            ]
            logger.error("Chat %s: %s %s", reference, type(exc).__name__, frames)
            return JSONResponse(
                {
                    "type": "internal",
                    "title": "Error interno",
                    "request_id": reference,
                    "detail": "No he podido completar la petición. Comprueba el estado antes de repetirla.",
                },
                status_code=500,
            )

    @app.post("/api/v1/commands/{cmd_id}/confirm")
    async def confirm(cmd_id: str, body: Confirmation, person: User):
        return await engine.confirm(person, cmd_id, body.accept)

    @app.post("/api/v1/me/agenda")
    async def my_agenda(body: dict, person: User):
        return await engine.execute(person, Proposal("calendar.agenda", body))

    @app.post("/api/v1/lights/batch")
    async def batch(body: dict, person: User):
        return await engine.execute(person, Proposal("lights.set", body))

    @app.post("/api/v1/entities/{entity_id}/actions")
    async def action(entity_id: str, body: Chat, person: User):
        if body.text not in {"on", "off"}:
            raise HTTPException(422, "Acción no admitida")
        return await engine.execute(
            person, Proposal("device.set_state", {"entity_id": entity_id, "action": body.text})
        )

    @app.get("/api/v1/memory")
    def memory(person: User):
        return store.memories(person.person_id)

    @app.post("/api/v1/memory")
    async def remember_note(body: MemoryNote, person: User):
        if person.role == "guest":
            raise HTTPException(403, "La memoria personal requiere una cuenta de miembro.")
        return await engine.execute(person, Proposal("memory.remember", {"text": body.text}))

    @app.delete("/api/v1/memory/{memory_id}")
    async def forget(memory_id: int, person: User):
        return await engine.execute(person, Proposal("memory.forget", {"id": memory_id}))

    @app.get("/api/v1/audit")
    def audit(person: Admin):
        return store.rows(
            "SELECT seq,ts,actor,channel,event,detail FROM audit ORDER BY seq DESC LIMIT 100"
        )

    @app.get("/api/v1/audit/verify")
    def verify_audit(person: Admin):
        return {"valid": store.verify_audit()}

    @app.get("/api/v1/bench/results")
    def bench_results(person: Admin):
        report = Path(__file__).resolve().parents[3] / "reports/bench/summary.json"
        if not report.exists():
            return {"target": "sin datos", "items": []}
        if report.stat().st_size > 1_000_000:
            raise HTTPException(413, "Informe demasiado grande")
        return {
            "target": "PC de desarrollo; no Raspberry Pi",
            "items": json.loads(report.read_text(encoding="utf-8")),
        }

    @app.put("/api/v1/tools/temporizador")
    def timer_plugin(body: PluginControl, person: Admin):
        from heyraspi.plugins.host import PluginHost

        if body.enabled:
            PluginHost().manifest()
        store.execute(
            "INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("plugin.temporizador.enabled", "true" if body.enabled else "false"),
        )
        store.audit(
            person.person_id,
            "web",
            "plugin.state",
            {"name": "temporizador", "enabled": body.enabled},
        )
        return {"enabled": body.enabled}

    @app.put("/api/v1/tools/temporizador/installation")
    async def plugin_installation(body: PluginInstallation, person: Admin):
        if endpoint:
            result = await engine.client.call(
                "plugin.installation",
                {"identity": engine.actor(person), "installed": body.installed},
            )
            if result.get("error"):
                raise HTTPException(403, "No se pudo cambiar la instalación del plugin")
            return result
        return engine.install_timer(person, body.installed)

    @app.get("/api/v1/tools")
    def tools(person: User):
        disabled = store.rows("SELECT value FROM setting WHERE key='plugin.temporizador.enabled'")
        installed = TimerRegistry(directory).installed
        active = installed and (not disabled or disabled[0]["value"] != "false")
        return [
            {
                "name": name,
                "version": "1.0.0",
                "description": spec.get("description", ""),
                "risk": spec["risk"],
                "enabled": active if name.startswith("timer.") else True,
                "installed": installed if name.startswith("timer.") else True,
            }
            for name, spec in TOOLS.items()
            if name not in {"system.greeting", "system.capabilities", "device.set_state"}
        ]

    @app.get("/api/v1/home/scenes")
    def scenes(person: User):
        if person.role == "guest":
            raise HTTPException(403, "Se necesita una cuenta de la casa.")
        return [
            {"id": r["id"], "name": r["name"], "changes": json.loads(r["changes"])}
            for r in store.rows("SELECT id,name,changes FROM light_scene ORDER BY id")
        ]

    @app.post("/api/v1/home/scenes", status_code=201)
    async def capture_scene(body: SceneCapture, person: Admin):
        from heyraspi.core.ambience import scene_key

        name = " ".join(body.name.split())
        if not name:
            raise HTTPException(422, "Escribe un nombre para el ambiente.")
        devices = {e["entity_id"]: e for e in await entities(person)}
        changes = []
        for key in dict.fromkeys(body.lights):
            light = devices.get(key)
            if (
                not light
                or light["class_"] != "light"
                or light["availability"] != "online"
                or type((light.get("state") or {}).get("on")) is not bool
            ):
                raise HTTPException(
                    409, "Hay una luz sin estado disponible. El ambiente no se ha guardado."
                )
            state = light["state"]
            change = {"entity_id": key, "action": "on" if state["on"] else "off"}
            if (
                state["on"]
                and type(state.get("brightness")) is int
                and 1 <= state["brightness"] <= 100
                and "brightness" in light.get("capabilities", [])
            ):
                change.update(action="set_brightness", value=state["brightness"])
            changes.append(change)
        with store.lock, store.db:
            store.db.execute("BEGIN IMMEDIATE")
            if store.rows("SELECT 1 FROM light_scene WHERE key=?", (scene_key(name),)):
                raise HTTPException(409, "Ya hay un ambiente con ese nombre.")
            if store.rows("SELECT count(*) AS n FROM light_scene")[0]["n"] >= 24:
                raise HTTPException(409, "La casa admite hasta 24 ambientes.")
            cursor = store.db.execute(
                "INSERT INTO light_scene(key,name,changes) VALUES(?,?,?)",
                (scene_key(name), name, json.dumps(changes)),
            )
        return {"id": cursor.lastrowid, "name": name, "changes": changes}

    @app.post("/api/v1/home/scenes/{scene_id}/apply")
    async def apply_scene(scene_id: int, person: User):
        if person.role == "guest":
            raise HTTPException(403, "Se necesita una cuenta de la casa.")
        rows = store.rows("SELECT changes FROM light_scene WHERE id=?", (scene_id,))
        if not rows:
            raise HTTPException(404, "El ambiente ya no está disponible.")
        return await engine.execute(
            person, Proposal("lights.set", {"changes": json.loads(rows[0]["changes"])})
        )

    @app.delete("/api/v1/home/scenes/{scene_id}", status_code=204)
    def remove_scene(scene_id: int, person: Admin):
        store.execute("DELETE FROM light_scene WHERE id=?", (scene_id,))
        return Response(status_code=204)

    @app.get("/api/v1/shopping")
    async def shopping_list(person: User):
        return await engine.execute(person, Proposal("shopping.list", {}))

    @app.post("/api/v1/shopping")
    async def shopping_add(body: ShoppingChange, person: User):
        return await engine.execute(person, Proposal("shopping.add", {"items": body.items}))

    @app.post("/api/v1/shopping/check")
    async def shopping_check(body: ShoppingChange, person: User):
        return await engine.execute(person, Proposal("shopping.check", {"items": body.items}))

    @app.get("/api/v1/timers")
    def timers(person: User):
        return engine.local_tool(person, Proposal("timer.list", {}))["items"]

    @app.post("/api/v1/timers")
    async def create_timer(body: TimerCreate, person: User):
        return await engine.execute(person, Proposal("timer.set", {"seconds": body.seconds}))

    @app.delete("/api/v1/timers/{timer_id}")
    async def cancel_timer(timer_id: str, person: User):
        return await engine.execute(person, Proposal("timer.cancel", {"id": timer_id}))

    @app.post("/api/v1/assistant/preparation")
    async def prepare_now(person: Admin):
        if voice.busy:
            raise HTTPException(409, "Espera a que termine la petición de voz.")
        if endpoint:
            await engine.client.call("assistant.prepare", {"identity": engine.actor(person)})
        else:
            engine.preparation.start([person])
        if os.getenv("HEYRASPI_STT_MODEL"):
            voice.start_preparation()
        return {"started": True}

    @app.get("/api/v1/assistant/preparation")
    async def preparation_state(person: User):
        if endpoint:
            try:
                model_state = await engine.client.call(
                    "assistant.preparation", {"identity": engine.actor(person)}
                )
            except (ValueError, OSError, TimeoutError):
                model_state = {"state": "error", "label": "Preparación sin comprobar"}
        else:
            model_state = engine.preparation.status()
        audio_state = voice.preparation_status()
        states = [model_state["state"], audio_state["state"]]
        ready = all(value == "ready" for value in states)
        preparing = "preparing" in states
        label = (
            "Raspi preparado"
            if ready
            else audio_state["label"]
            if audio_state["state"] == "preparing"
            else model_state["label"]
        )
        return {
            "state": "ready" if ready else "preparing" if preparing else "partial",
            "label": label,
            "conversation": model_state,
            "voice": audio_state,
        }

    @app.get("/api/v1/system/metrics")
    async def metrics(person: Admin):
        if endpoint:
            try:
                health = await engine.client.call(
                    "system.health", {"identity": engine.actor(person)}
                )
            except (ValueError, OSError, TimeoutError):
                health = {"model": "unavailable", "pending": 0}
        else:
            health = {
                "model": engine.model_status(),
                "selector": engine.decision_status(),
                "pending": engine.busy,
            }
        model_label = {
            "ready": "Modelo local listo",
            "warming": "Cargando el modelo local",
            "configured": "Modelo local configurado",
            "unavailable": "Modelo local no disponible",
            "disabled": "Router de reglas; LLM sin configurar",
        }.get(health.get("model"), "Modelo local no disponible")
        return {
            **monitor.snapshot(),
            "machine": monitor.machine,
            "platform": os.name,
            "cpu_count": os.cpu_count(),
            "pi_verified": False,
            "simulated_nodes": store.rows(
                "SELECT COUNT(*) AS n FROM device WHERE revoked_at IS NULL AND adapter='simulated'"
            )[0]["n"],
            "voice_state": voice.state,
            "voice_label": "Micrófono de la Raspberry silenciado"
            if (voice.privacy_muted if voice.privacy_enabled else voice.muted)
            else voice.state,
            "telegram": "Configurado" if vault.get("telegram.token") else "Sin configurar",
            "model": model_label,
            "selector": health.get("selector", "Estado no disponible"),
            "model_status": health.get("model"),
            "pending": health.get("pending", 0),
        }

    @app.get("/api/v1/system/monitor")
    def system_monitor(person: Admin):
        return monitor.report()

    @app.get("/api/v1/system/voice-timings")
    def voice_timings(person: Admin):
        rows = store.rows(
            """SELECT ts, json_extract(detail, '$.duration_s') AS seconds FROM audit
               WHERE event='voice.completed' AND json_valid(detail)
               AND json_extract(detail,'$.mode')='manual'
               AND json_type(detail,'$.duration_s') IN ('real','integer')
               AND json_extract(detail,'$.duration_s')>=0 ORDER BY seq DESC LIMIT 24"""
        )
        return {"turns": rows[::-1]}

    @app.get("/api/v1/system/commands")
    def system_commands(person: Admin, hours: int = 24):
        if hours not in (6, 24):
            raise HTTPException(422, "Elige las últimas 6 o 24 horas.")
        return {"hours": command_history(store, hours)}

    @app.get("/api/v1/voice/mute")
    def mute_status(person: User):
        return voice.privacy_status()

    @app.post("/api/v1/voice/mute")
    async def mute(body: Mute, person: User):
        if voice.privacy_enabled:
            if person.role == "guest":
                raise HTTPException(403, "El invitado no puede cambiar el silencio.")
            if body.muted:
                voice.set_privacy_mute(True)
            else:
                try:
                    await voice.enable_physical_listening()
                except VoiceUnavailable as exc:
                    raise HTTPException(503, str(exc)) from exc
            return voice.privacy_status()
        store.execute(
            "INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("voice.muted", "true" if body.muted else "false"),
        )
        voice.mute(body.muted)
        engine.emit(person.person_id, "voice.state", {"state": voice.state})
        return {"muted": voice.muted, "scope": "software"}

    @app.get("/api/v1/channels/telegram")
    def telegram_status(person: Admin):
        return {
            "configured": bool(vault.get("telegram.token")),
            "restart_required": True,
            "external": True,
            "e2e": False,
        }

    @app.put("/api/v1/channels/telegram")
    def telegram_config(body: TelegramConfig, person: Admin):
        if body.chat_id == 0:
            raise HTTPException(422, "El chat debe tener un identificador válido")
        vault.set("telegram.token", body.token)
        store.execute(
            "INSERT INTO channel_binding(person_id,channel,external_id,dm_enabled,notify_prefs) VALUES(?,?,?,?,?) ON CONFLICT(channel,external_id) DO UPDATE SET person_id=excluded.person_id",
            (person.person_id, "telegram", str(body.user_id), 1, "{}"),
        )
        store.execute(
            "INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("telegram.chats", canonical([body.chat_id])),
        )
        store.audit(person.person_id, "web", "telegram.configured", {})
        return {
            "saved": True,
            "text": "Configuración guardada. Reinicia Raspi para activar el bot.",
        }

    @app.get("/api/v1/voice/devices")
    def audio_devices(person: User):
        return {
            "devices": voice.devices(),
            "capture": "servidor",
            "mode": "continuous" if voice.continuous else "manual",
        }

    @app.post("/api/v1/voice/browser/transcribe")
    async def browser_transcribe(request: Request, person: User):
        """Use the authenticated browser's recording, without opening server audio."""
        if person.role == "guest":
            raise HTTPException(403, "El invitado no puede usar la voz.")
        formats = {
            "audio/webm": "webm",
            "audio/ogg": "ogg",
            "audio/mp4": "mov",
            "audio/wav": "wav",
        }
        container = formats.get(
            request.headers.get("content-type", "").split(";")[0].strip().lower()
        )
        if container is None:
            raise HTTPException(415, "Formato de grabación no admitido.")
        audio = await request.body()
        if not audio:
            raise HTTPException(422, "Grabación vacía.")
        try:
            transcript = (
                await voice.transcribe_note(audio, container=container, max_seconds=60)
            ).strip()
        except (ValueError, RuntimeError, OSError, ImportError) as exc:
            raise HTTPException(
                422, "No se pudo transcribir la grabación. Revisa el modelo local y FFmpeg."
            ) from exc
        except Exception as exc:
            logger.warning(
                "No se pudo decodificar una grabación del navegador: %s", type(exc).__name__
            )
            raise HTTPException(503, "No se pudo procesar la grabación.") from exc
        if not transcript:
            raise HTTPException(422, "No se ha entendido ninguna frase.")
        store.audit(
            person.person_id, "web", "voice.completed", {"mode": "browser", "audio_saved": False}
        )
        return {"transcript": transcript}

    @app.post("/api/v1/voice/browser/speak")
    async def browser_speak(body: Chat, person: User):
        if person.role == "guest":
            raise HTTPException(403, "El invitado no puede usar la voz.")
        try:
            audio = await voice.browser_speech(body.text)
        except Exception as exc:
            logger.warning("No se pudo sintetizar voz para el navegador: %s", type(exc).__name__)
            raise HTTPException(503, "No se pudo generar la voz local.") from exc
        return Response(content=audio, media_type="audio/wav")

    @app.post("/api/v1/voice/listen")
    async def listen(person: User):
        if person.role == "guest":
            raise HTTPException(403, "El invitado no puede iniciar la captura")
        resume = voice.continuous
        if resume and voice.state == "WAKE_LISTENING":
            await voice.close()
        try:
            return await voice.listen(identity=Identity(person.person_id, person.role, "voice"))
        except VoiceUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except (ValueError, RuntimeError, OSError) as exc:
            raise HTTPException(
                503, "No se pudo completar la voz. Revisa el modelo y el audio local."
            ) from exc

        finally:
            saved = store.rows("SELECT value FROM setting WHERE key='voice.continuous'")
            if resume and saved and saved[0]["value"] == "true":
                await voice.set_continuous(True)

    @app.get("/api/v1/guide/{name}")
    def guide(name: str, person: User):
        files = {"telegram": "TELEGRAM.md", "web": "GETTING_STARTED.md"}
        if name not in files:
            raise HTTPException(404)
        return FileResponse(
            Path(__file__).resolve().parents[3] / "docs" / files[name],
            media_type="text/plain; charset=utf-8",
        )

    def enrollment(enrollment_id: str) -> dict[str, Any]:
        rows = store.rows("SELECT * FROM enrollment WHERE id=?", (enrollment_id,))
        if not rows:
            raise HTTPException(404, "Alta no encontrada")
        if rows[0]["used"]:
            raise HTTPException(409, "Alta ya completada")
        if rows[0]["expires_at"] < time.time():
            raise HTTPException(410, "El alta ha caducado")
        return rows[0]

    @app.delete("/api/v1/devices/{device_id}", status_code=204)
    async def retire_device(device_id: str, person: Admin):
        with store.lock, store.db:
            store.db.execute("BEGIN IMMEDIATE")
            device = store.rows("SELECT revoked_at FROM device WHERE id=?", (device_id,))
            if not device:
                raise HTTPException(404, "El módulo no existe.")
            ids = {
                r["id"] for r in store.rows("SELECT id FROM entity WHERE device_id=?", (device_id,))
            }
            if device[0]["revoked_at"] is None:
                store.db.execute("UPDATE device SET revoked_at=? WHERE id=?", (now(), device_id))
                plan = load_plan(store)
                plan.placements = [p for p in plan.placements if p.entity_id not in ids]
                for fixture in plan.fixtures:
                    if fixture.linked_id in ids:
                        fixture.linked_id = None
                store.db.execute(
                    "UPDATE setting SET value=? WHERE key='home.plan'", (plan.model_dump_json(),)
                )
                for row in store.rows("SELECT pins FROM house_scan WHERE id=1"):
                    pins = {k: v for k, v in json.loads(row["pins"]).items() if k not in ids}
                    store.db.execute("UPDATE house_scan SET pins=? WHERE id=1", (json.dumps(pins),))
                remove_scene_entities(store, ids)
                store.audit(person.person_id, "web", "node.retired", {"node_id": device_id})
        for entity_id in ids:
            gateway.entities.pop(entity_id, None)
        if endpoint:
            await engine.client.call("entities", {"identity": engine.actor(person)})
        return Response(status_code=204)

    @app.post("/api/v1/devices/physical")
    async def enroll_physical(body: PhysicalNode, person: Admin):
        if not endpoint or os.getenv("HEYRASPI_TRANSPORT") != "mqtt-physical":
            raise HTTPException(409, "Arranca la vivienda con la opción --hardware")
        try:
            result = await engine.client.call(
                "device.physical.enroll",
                {"identity": engine.actor(person), "node": body.model_dump()},
            )
        except (ValueError, PolicyError) as exc:
            raise HTTPException(409, str(exc)) from exc
        if result.get("error"):
            raise HTTPException(403 if result["error"] == "DENIED" else 409, result["text"])
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/enrollments", status_code=201)
    def begin_enrollment(person: Admin):
        eid, token = secrets.token_hex(12), secrets.token_urlsafe(32)
        store.execute(
            "INSERT INTO enrollment VALUES(?,?,?,?,?,?)",
            (eid, token_hash(token), time.time() + 600, 0, 1, "{}"),
        )
        return {"id": eid, "token": token, "step": 1, "simulated": True}

    @app.post("/api/v1/enrollments/{eid}/identify")
    def identify(eid: str, person: Admin):
        row = enrollment(eid)
        if row["step"] != 1:
            raise HTTPException(409, "Completa los pasos en orden")
        store.execute("UPDATE enrollment SET step=2 WHERE id=?", (eid,))
        return {"step": 2, "text": "Nodo simulado identificado; no hay parpadeo físico."}

    @app.patch("/api/v1/enrollments/{eid}")
    def name_node(eid: str, body: Naming, person: Admin):
        if enrollment(eid)["step"] != 2:
            raise HTTPException(409, "Primero identifica el módulo")
        if store.rows("SELECT id FROM device WHERE name=? AND revoked_at IS NULL", (body.name,)):
            raise HTTPException(409, "Ese nombre ya existe")
        store.execute(
            "UPDATE enrollment SET step=3,payload=? WHERE id=?", (canonical(body.model_dump()), eid)
        )
        return {"step": 3}

    @app.put("/api/v1/enrollments/{eid}/policy")
    def set_policy(eid: str, body: RiskPolicy, person: Admin):
        row = enrollment(eid)
        if row["step"] != 3:
            raise HTTPException(409, "Primero nombra el módulo")
        payload = {**json.loads(row["payload"]), "risk": body.risk}
        store.execute(
            "UPDATE enrollment SET step=4,payload=? WHERE id=?", (canonical(payload), eid)
        )
        return {"step": 4}

    @app.post("/api/v1/enrollments/{eid}/test")
    async def test_node(eid: str, body: EnrollmentTest, person: Admin):
        row = enrollment(eid)
        if row["step"] != 4 or not secrets.compare_digest(
            token_hash(body.token), row["token_hash"]
        ):
            raise HTTPException(403, "Permisos o token de alta incorrectos")
        payload = json.loads(row["payload"])
        node_id = "node_" + eid[:8]
        nodes = SimulatedGateway.node_entities(node_id, payload["name"], payload["area"])
        with store.lock, store.db:
            if (
                store.db.execute(
                    "UPDATE enrollment SET used=1,step=5 WHERE id=? AND used=0", (eid,)
                ).rowcount
                != 1
            ):
                raise HTTPException(409, "El token ya se ha utilizado")
            if store.rows(
                "SELECT 1 FROM device WHERE name=? AND revoked_at IS NULL", (payload["name"],)
            ):
                raise HTTPException(409, "Ese nombre ya existe")
            store.db.execute(
                "INSERT INTO device VALUES(?,?,?,?,?,?)",
                (node_id, "simulated", payload["name"], payload["area"], now(), None),
            )
            for entity in nodes.values():
                entity["risk"] = payload["risk"] if entity["class_"] == "light" else 0
                store.db.execute(
                    "INSERT INTO entity VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        entity["entity_id"],
                        node_id,
                        entity["class_"],
                        entity["name"],
                        entity["area"],
                        canonical(entity["capabilities"]),
                        canonical({"risk": entity["risk"]}),
                        None,
                        None,
                    ),
                )
            plan = load_plan(store)
            rooms = [
                room for room in plan.rooms if room.name.casefold() == payload["area"].casefold()
            ]
            if len(rooms) == 1 and len(plan.placements) <= 98:
                used = {(p.x, p.y) for p in plan.placements if p.room_id == rooms[0].id}
                slots = [
                    (x, y)
                    for y in (60, 80, 40, 70, 50)
                    for x in range(18, 90, 14)
                    if (x, y) not in used
                ]
                if len(slots) >= 2:
                    for kind, (x, y) in zip(("light", "sensor"), slots[:2], strict=True):
                        plan.placements.append(
                            Placement(entity_id=kind + "." + node_id, room_id=rooms[0].id, x=x, y=y)
                        )
                    store.db.execute(
                        "UPDATE setting SET value=? WHERE key='home.plan'",
                        (plan.model_dump_json(),),
                    )
        gateway.add_node(node_id, payload["name"], payload["area"])
        for entity_id, node in nodes.items():
            gateway.entities[entity_id]["risk"] = node["risk"]
        if endpoint:
            await engine.client.call("entities", {"identity": engine.actor(person)})
            result = await engine.execute(
                person, Proposal("sensor.read", {"entity_id": "sensor." + node_id})
            )
            result = {"state": result.get("device_state", {})}
        else:
            result = await asyncio.wait_for(
                gateway.command("light." + node_id, "get", None, secrets.token_hex(12)), 3
            )
        store.audit(
            person.person_id, "web", "node.enrolled", {"node_id": node_id, "simulated": True}
        )
        return {
            "step": 5,
            "entity_id": "light." + node_id,
            "state": result["state"],
            "simulated": True,
        }

    @app.websocket("/api/v1/ws")
    async def events(ws: WebSocket):
        if tls_required and ws.url.scheme != "wss":
            await ws.close(code=1008)
            return
        expected_origin = str(
            ws.url.replace(scheme="https" if ws.url.scheme == "wss" else "http", path="/api/v1/ws")
        ).rsplit("/api/v1/ws", 1)[0]
        if ws.headers.get("origin") != expected_origin:
            await ws.close(code=1008)
            return
        session = sessions.get(ws.cookies.get(session_cookie, ""))
        if session is None:
            await ws.close(code=1008)
            return
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        engine.listeners.add(queue)
        await ws.accept()
        if voice.privacy_enabled:
            await ws.send_json({"type": "voice.privacy", "data": voice.privacy_status()})
        cursor = 0
        try:
            while True:
                if endpoint:
                    batch = await engine.client.call(
                        "events", {"identity": engine.actor(session[0]), "since": cursor}
                    )
                    cursor = batch["cursor"]
                    for item in batch["events"]:
                        await ws.send_json({"type": item["type"], "data": item["data"]})
                try:
                    event = await asyncio.wait_for(queue.get(), 0.5 if endpoint else 15)
                except TimeoutError:
                    event = {"type": "heartbeat", "data": {}, "owner": session[0].person_id}
                if sessions.get(ws.cookies.get(session_cookie, "")) is None:
                    await ws.close(code=1008)
                    break
                if (
                    event["owner"] == session[0].person_id
                    or event["type"]
                    in {
                        "voice.state",
                        "voice.privacy",
                        "entity.state",
                        "media.state",
                    }
                    or (
                        event["type"] == "voice.result"
                        and event["owner"] == "voice_local"
                        and session[0].role == "admin"
                    )
                ):
                    await ws.send_json({"type": event["type"], "data": event["data"]})
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            engine.listeners.discard(queue)

    from heyraspi.web.companion import register

    register(app, store, engine, voice, vault, identity, admin)

    static = Path(__file__).parent / "static"
    static.mkdir(exist_ok=True)
    app.mount("/static", StaticFiles(directory=static), name="static")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse(static / "logo.svg", media_type="image/svg+xml")

    @app.get("/")
    def index():
        return FileResponse(static / "index.html")

    return app
