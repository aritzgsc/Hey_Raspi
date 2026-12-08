import asyncio
import hashlib
import secrets
import time
from collections import defaultdict, deque

from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from heyraspi.core.models import Identity
from heyraspi.memory.store import Store


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password: str) -> str:
    return Argon2id(
        salt=secrets.token_bytes(16), length=32, iterations=2, lanes=1, memory_cost=19456
    ).derive_phc_encoded(password.encode())


def password_matches(password: str, encoded: str) -> bool:
    # El formulario antiguo quitaba los espacios exteriores antes de guardar el hash.
    candidates = (password, password.strip()) if password != password.strip() else (password,)
    for candidate in candidates:
        try:
            Argon2id.verify_phc_encoded(candidate.encode(), encoded)
            return True
        except (InvalidKey, ValueError):
            continue
    return False


class Sessions:
    def __init__(self, store: Store):
        self.store = store
        self.attempts: dict[str, deque[float]] = defaultdict(deque)

    def rate_limited(self, key: str, limit: int = 5) -> bool:
        times = self.attempts[key]
        cutoff = time.time() - 60
        while times and times[0] < cutoff:
            times.popleft()
        return len(times) >= limit

    def failed_login(self, key: str) -> None:
        if len(self.attempts) > 1000:
            self.attempts.clear()
        self.attempts[key].append(time.time())

    def create(self, person_id: str) -> tuple[str, str]:
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.store.execute("DELETE FROM session WHERE expires_at<?", (time.time(),))
        self.store.execute(
            "INSERT INTO session(id,person_id,created_at,expires_at,last_seen,csrf) VALUES(?,?,?,?,?,?)",
            (token_hash(token), person_id, time.time(), time.time() + 28800, time.time(), csrf),
        )
        return token, csrf

    def get(self, token: str) -> tuple[Identity, str] | None:
        rows = self.store.rows(
            "SELECT p.id,p.role,s.csrf,s.expires_at,s.last_seen FROM session s JOIN person p ON p.id=s.person_id WHERE s.id=?",
            (token_hash(token),),
        )
        if (
            not rows
            or rows[0]["expires_at"] < time.time()
            or rows[0]["last_seen"] < time.time() - 3600
        ):
            return None
        row = rows[0]
        self.store.execute(
            "UPDATE session SET last_seen=? WHERE id=?", (time.time(), token_hash(token))
        )
        return Identity(row["id"], row["role"], "web"), row["csrf"]


class RequestBodyLimit:
    """Limita el cuerpo real, también cuando el cliente usa transferencia por fragmentos."""

    def __init__(self, app: ASGIApp, limit: int = 16384):
        self.app, self.limit = app, limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        try:
            length = int(headers.get(b"content-length", b"0"))
            if length < 0:
                raise ValueError
        except ValueError:
            await JSONResponse({"detail": "Longitud no válida"}, status_code=400)(
                scope, receive, send
            )
            return
        limit = 24_000_000 if scope.get("path") == "/api/v1/media/upload" else self.limit
        if scope.get("path") in ("/api/v1/home/plan", "/api/v1/home/plan/preview") and scope[
            "method"
        ] in ("PUT", "POST"):
            limit = 2_000_000
        if scope.get("path") == "/api/v1/voice/browser/transcribe" and scope["method"] == "POST":
            limit = 1_000_000
        if length > limit:
            await JSONResponse({"detail": "Petición demasiado grande"}, status_code=413)(
                scope, receive, send
            )
            return
        body = bytearray()
        while True:
            try:
                message = await asyncio.wait_for(receive(), 5)
            except TimeoutError:
                await JSONResponse({"detail": "Petición caducada"}, status_code=408)(
                    scope, receive, send
                )
                return
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > limit:
                await JSONResponse({"detail": "Petición demasiado grande"}, status_code=413)(
                    scope, receive, send
                )
                return
            if not message.get("more_body", False):
                break
        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)
