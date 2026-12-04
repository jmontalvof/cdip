"""M14 HTTP API v1. Internal service (no host port): reached only by CDIP modules over cdip-net.

- Service endpoints (login, introspection, audit append) require a module service token (Docker secret).
- User endpoints require the user's session token (forwarded by the portal backends M01/M02).
- Administration endpoints require a session of role ADMINISTRADOR.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from . import MODULE_ID, __version__
from .config import IdentitySettings
from .core_client import CoreClient, CoreUnavailable
from .db import Database, DatabaseUnavailable, MigrationError
from .registration import Registrar
from .service import AuthError, IdentityService

log = logging.getLogger("cdip.identity")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
MESSAGES = {
    "unauthenticated": "Se requiere iniciar sesión.",
    "invalid_service_credentials": "Credenciales de servicio no válidas.",
    "invalid_credentials": "Usuario o contraseña incorrectos.",
    "account_locked": "La cuenta está bloqueada temporalmente por intentos fallidos.",
    "forbidden": "No tienes permisos para esta operación.",
    "weak_password": "La contraseña no cumple la política de seguridad.",
    "invalid_username": "El nombre de usuario no es válido.",
    "invalid_role": "El rol no es válido.",
    "username_taken": "El nombre de usuario ya existe.",
    "last_administrator": "No se puede retirar al último administrador activo.",
    "not_found": "El usuario no existe.",
    "no_changes": "No se ha indicado ningún cambio.",
    "invalid_request": "La solicitud no es válida.",
    "database_unavailable": "El servicio de identidad no está disponible. Inténtalo de nuevo más tarde.",
    "internal_error": "Error interno del servicio de identidad.",
}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({"ts": self.formatTime(record), "level": record.levelname, "logger": record.name,
                           "msg": record.getMessage(), "module": MODULE_ID})


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    client: str = Field(default="", max_length=64)


class TokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=512)


class PasswordIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class UserIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=64)
    display_name: str = Field(default="", max_length=80)
    role: str
    password: str = Field(min_length=1, max_length=256)


class UserPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str | None = None
    active: bool | None = None
    display_name: str | None = Field(default=None, max_length=80)
    password: str | None = Field(default=None, max_length=256)
    unlock: bool | None = None


class AuditIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actor: str = Field(min_length=1, max_length=128)
    action: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_.-]*$")
    target: str = Field(default="", max_length=256)
    outcome: str = Field(pattern=r"^(ok|denied|error)$")
    detail: dict[str, Any] = Field(default_factory=dict)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def bearer(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    return h[7:].strip() if h.lower().startswith("bearer ") else None


def create_app(settings: IdentitySettings | None = None, client: CoreClient | None = None) -> FastAPI:
    settings = settings or IdentitySettings.from_env()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger("cdip")
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level)
    root.propagate = False
    token = settings.registration_token.get_secret_value() if settings.registration_token else None
    client = client or CoreClient(settings.core_url, settings.core_timeout_s, token)
    registrar = Registrar(settings, client)
    db = Database(settings)
    svc = IdentityService(settings, db)
    state: dict[str, Any] = {"core_reachable": False, "admin": "unknown", "migration_error": None}
    requests: dict[tuple[str, str], int] = {}
    started = time.time()

    async def db_forever():
        try:
            await db.run_forever()
        except MigrationError as exc:
            state["migration_error"] = str(exc)

    async def bootstrap():
        while True:
            if db.pool is not None:
                try:
                    state["admin"] = await svc.ensure_admin()
                    log.info("administrator bootstrap: %s", state["admin"])
                    return
                except Exception:
                    log.exception("bootstrap failed; retrying")
            await asyncio.sleep(2)

    async def core_poll():
        while True:
            try:
                await client.get(f"/api/v1/modules/{MODULE_ID}")
                state["core_reachable"] = True
            except CoreUnavailable:
                state["core_reachable"] = False
            except Exception:
                log.exception("core poll error")
            await asyncio.sleep(settings.core_poll_interval_s)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        n = svc.load_service_tokens()
        log.info("cdip-m14 %s started (%d service identities)", __version__, n)
        tasks = [asyncio.create_task(db_forever()), asyncio.create_task(bootstrap())]
        if settings.self_register:
            tasks.append(asyncio.create_task(registrar.run_forever()))
        if settings.core_poll_interval_s > 0:
            tasks.append(asyncio.create_task(core_poll()))
        yield
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await db.close()
        await client.aclose()

    app = FastAPI(title="CDIP M14 Security & Identity", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None)
    app.state.svc, app.state.db, app.state.registrar = svc, db, registrar

    def err(request: Request, status: int, code: str, detail: str | None = None) -> JSONResponse:
        body = {"code": code, "message": MESSAGES.get(code, MESSAGES["internal_error"]),
                "correlation_id": request.state.cid}
        if detail:
            body["detail"] = detail
        return JSONResponse({"error": body}, status)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        incoming = request.headers.get("x-correlation-id")
        request.state.cid = incoming if incoming and _ID_RE.match(incoming) else f"req-{uuid.uuid4()}"
        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled error on %s", request.url.path)
            response = err(request, 500, "internal_error")
        route = request.scope.get("route")
        key = (getattr(route, "path", "unmatched"), str(response.status_code))
        requests[key] = requests.get(key, 0) + 1
        response.headers.update({"X-Correlation-ID": request.state.cid, "X-Content-Type-Options": "nosniff",
                                 "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"})
        return response

    @app.exception_handler(AuthError)
    async def _auth(request: Request, e: AuthError):
        return err(request, e.status, e.code, e.detail)

    @app.exception_handler(DatabaseUnavailable)
    async def _db(request: Request, e: DatabaseUnavailable):
        return err(request, 503, "database_unavailable")

    @app.exception_handler(RequestValidationError)
    async def _val(request: Request, e: RequestValidationError):
        return err(request, 422, "invalid_request")

    # ---------------------------------------------------------------- health / metrics
    @app.get("/health/live")
    def live():
        return {"module_id": MODULE_ID, "status": "ok"}

    @app.get("/health/ready")
    async def ready():
        db_ok = await db.ping() if db.pool is not None else False
        checks = [{"name": "database", "status": "ok" if db_ok else "down",
                   "detail": "base de datos accesible" if db_ok else f"base de datos no accesible ({db.last_error})"},
                  {"name": "service_identities", "status": "ok" if svc.services else "degraded",
                   "detail": f"{len(svc.services)} identidades de servicio"},
                  {"name": "administrator", "status": "ok" if state["admin"] in ("present", "created") else "degraded",
                   "detail": "administrador disponible" if state["admin"] in ("present", "created") else "sin administrador"}]
        if settings.self_register:
            checks.append({"name": "core", "status": "ok" if state["core_reachable"] else "degraded",
                           "detail": "núcleo (M00) accesible" if state["core_reachable"] else "núcleo (M00) no accesible"})
        status = "ok" if all(c["status"] == "ok" for c in checks) else "degraded"
        return {"module_id": MODULE_ID, "version": __version__, "status": status, "checked_at": now_iso(), "checks": checks}

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics():
        import resource
        lines = ["# TYPE cdip_m14_http_requests_total counter"]
        lines += [f'cdip_m14_http_requests_total{{path="{p}",status="{s}"}} {n}' for (p, s), n in sorted(requests.items())]
        for k, v in svc.counters.items():
            lines += [f"# TYPE cdip_m14_{k}_total counter", f"cdip_m14_{k}_total {v}"]
        lines += ["# TYPE cdip_m14_process_max_rss_bytes gauge",
                  f"cdip_m14_process_max_rss_bytes {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024}",
                  "# TYPE cdip_m14_uptime_seconds gauge", f"cdip_m14_uptime_seconds {int(time.time() - started)}"]
        return "\n".join(lines) + "\n"

    # ---------------------------------------------------------------- service endpoints
    @app.post("/api/v1/auth/login")
    async def login(request: Request, body: LoginIn):
        caller = svc.service_of(bearer(request))
        return await svc.login(body.username, body.password, body.client or caller, request.state.cid)

    @app.post("/api/v1/auth/introspect")
    async def introspect(request: Request, body: TokenIn):
        svc.service_of(bearer(request))
        return await svc.introspect(body.token)

    @app.post("/api/v1/audit", status_code=201)
    async def audit_append(request: Request, body: AuditIn):
        caller = svc.service_of(bearer(request))
        await svc.audit(body.actor, body.action, body.outcome, body.target, request.state.cid,
                        source=caller.split(":")[1].upper(), detail=body.detail)
        return {"recorded": True}

    # ---------------------------------------------------------------- user endpoints
    @app.post("/api/v1/auth/logout")
    async def logout(request: Request):
        tok = bearer(request)
        await svc.require_user(tok)
        await svc.logout(tok, request.state.cid)
        return {"logged_out": True}

    @app.get("/api/v1/users/me")
    async def me(request: Request):
        info = await svc.require_user(bearer(request))
        return {k: info[k] for k in ("user_id", "username", "display_name", "role", "expires_at")}

    @app.post("/api/v1/users/me/password")
    async def change_password(request: Request, body: PasswordIn):
        tok = bearer(request)
        info = await svc.require_user(tok)
        await svc.change_own_password(info, body.current_password, body.new_password, tok, request.state.cid)
        return {"changed": True}

    # ---------------------------------------------------------------- administration
    @app.get("/api/v1/users")
    async def users(request: Request):
        await svc.require_user(bearer(request), admin=True)
        return {"items": await svc.list_users()}

    @app.post("/api/v1/users", status_code=201)
    async def create_user(request: Request, body: UserIn):
        admin = await svc.require_user(bearer(request), admin=True)
        return await svc.create_user(admin, body.username, body.display_name, body.role, body.password, request.state.cid)

    @app.patch("/api/v1/users/{user_id}")
    async def update_user(request: Request, user_id: str, body: UserPatch):
        admin = await svc.require_user(bearer(request), admin=True)
        return await svc.update_user(admin, user_id, body.model_dump(exclude_none=True), request.state.cid)

    @app.get("/api/v1/audit")
    async def audit(request: Request, limit: int = Query(100, ge=1, le=500), before: int | None = Query(None, ge=1)):
        tok = bearer(request)
        try:
            svc.service_of(tok)  # M01 reads the audit trail with its service identity
        except AuthError:
            await svc.require_user(tok, admin=True)
        return {"items": await svc.audit_events(limit, before)}

    @app.get("/api/v1/stats")
    async def stats(request: Request):
        tok = bearer(request)
        try:
            svc.service_of(tok)
        except AuthError:
            await svc.require_user(tok, admin=True)
        return await svc.stats()

    return app
