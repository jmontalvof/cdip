"""M01 administration panel: HTTP API + static frontend.

- /api/v1: read-only platform status (contract dashboard.overview@2.0.0), events and module detail.
- /api/v2: administrators only (M14 session, role ADMINISTRADOR): real metrics of every module and of the host,
  user management and audit trail (CR-0007, phase H). State-changing calls exist only here, with CSRF protection.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import resource
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response

from . import MODULE_ID, PLATFORM_ACRONYM, PLATFORM_NAME, __version__
from .config import REFRESH_MAX_S, REFRESH_MIN_S, DashboardSettings
from .core_client import CoreClient, CoreUnavailable
from .admin import AdminFailure, AdminGateway, error
from .events import EventLog
from .iam_client import Introspector
from .metrics import MetricsCollector
from .overview import OverviewBuilder, now_iso
from .registration import Registrar
from .resources import CgroupReader

log = logging.getLogger("cdip.dashboard")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
_MODULE_RE = re.compile(r"^M[0-9]{2}$")
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({"ts": self.formatTime(record), "level": record.levelname, "logger": record.name,
                           "msg": record.getMessage(), "module": MODULE_ID})


class Counters:
    def __init__(self) -> None:
        self.requests: dict[tuple[str, str], int] = {}

    def inc(self, path: str, status: int) -> None:
        key = (path, str(status))
        self.requests[key] = self.requests.get(key, 0) + 1


def create_app(settings: DashboardSettings | None = None, client: CoreClient | None = None,
               transport=None, introspector: Introspector | None = None) -> FastAPI:
    settings = settings or DashboardSettings.from_env()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger("cdip")
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level)
    root.propagate = False

    token = settings.registration_token.get_secret_value() if settings.registration_token else None
    client = client or CoreClient(settings.core_url, settings.core_timeout_s, token)
    events = EventLog(settings.events_max)
    registrar = Registrar(settings, client, events)
    cgroup = CgroupReader(settings.cgroup_dir) if settings.resources_from_cgroup else None
    collector = MetricsCollector(settings, client, cgroup, transport=transport)
    gateway = AdminGateway(settings, transport=transport, introspector=introspector)
    builder = OverviewBuilder(settings, client, events, registrar.status, cgroup, metrics=collector)
    counters = Counters()
    started = {"at": now_iso()}

    async def poll_core_forever() -> None:
        # Readiness must not depend on browser traffic: without this loop, a reachability flag set during an M00
        # outage stayed stale (M01 'degraded' in M00) until someone opened the dashboard.
        while True:
            try:
                await builder.build(f"m01-poll-{uuid.uuid4()}")
            except Exception:  # never let the background loop die
                logging.getLogger("cdip.m01").exception("core poll error")
            await asyncio.sleep(settings.core_poll_interval_s)

    async def poll_metrics_forever() -> None:
        while True:
            try:
                await collector.collect(f"m01-metrics-{uuid.uuid4()}")
            except Exception:
                logging.getLogger("cdip.m01").exception("metrics poll error")
            await asyncio.sleep(settings.metrics_poll_interval_s)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        events.add("dashboard.started", MODULE_ID, "info", f"cdip-m01 {__version__} iniciado", "M01")
        tasks = []
        if settings.self_register:
            tasks.append(asyncio.create_task(registrar.run_forever()))
        if settings.core_poll_interval_s > 0:
            tasks.append(asyncio.create_task(poll_core_forever()))
        if settings.metrics_poll_interval_s > 0:
            tasks.append(asyncio.create_task(poll_metrics_forever()))
        yield
        for task in tasks:
            task.cancel()
        await client.aclose()
        await collector.aclose()
        await gateway.aclose()

    app = FastAPI(title="CDIP M01 Dashboard", version=__version__, lifespan=lifespan,
                  docs_url="/docs" if settings.environment != "prod" else None, redoc_url=None)
    app.state.builder, app.state.registrar, app.state.events = builder, registrar, events

    @app.middleware("http")
    async def guard(request: Request, call_next):
        incoming = request.headers.get("x-correlation-id")
        cid = incoming if incoming and _ID_RE.match(incoming) else f"m01-{uuid.uuid4()}"
        request.state.cid = cid
        v2 = request.url.path.startswith("/api/v2/")
        if request.method not in ("GET", "HEAD") and not v2:
            response = JSONResponse({"error": "method not allowed: the public API is read-only", "correlation_id": cid}, 405)
        elif v2 and not gateway.csrf_ok(request):
            response = error(request, 403, "csrf")
        else:
            try:
                response = await call_next(request)
            except Exception:
                log.exception("unhandled error on %s", request.url.path)
                response = JSONResponse({"error": "internal error", "correlation_id": cid}, 500)
        route = request.scope.get("route")
        counters.inc(getattr(route, "path", "static"), response.status_code)
        response.headers.update({
            "X-Correlation-ID": cid, "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer", "Content-Security-Policy": CSP,
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        })
        if request.url.path.startswith("/api/") or request.url.path.startswith("/health"):
            response.headers["Cache-Control"] = "no-store"
        return response

    # ------------------------------------------------------------------ health / metrics
    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"module_id": MODULE_ID, "status": "ok"}

    @app.get("/health/ready")
    def ready() -> JSONResponse:
        ui = (settings.static_dir / "index.html").is_file()
        core_ok = builder.core_reachable
        status = "ok" if ui and core_ok else ("degraded" if ui else "down")
        body = {"module_id": MODULE_ID, "version": __version__, "status": status, "checked_at": now_iso(),
                "checks": [{"name": "frontend", "status": "ok" if ui else "down"},
                           {"name": "core", "status": "ok" if core_ok else "degraded",
                            "detail": "núcleo (M00) accesible" if core_ok else "núcleo (M00) no accesible o aún no consultado"}]}
        return JSONResponse(body, 200 if status != "down" else 503)

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics() -> str:
        lines = ["# HELP cdip_m01_http_requests_total HTTP requests handled by M01",
                 "# TYPE cdip_m01_http_requests_total counter"]
        lines += [f'cdip_m01_http_requests_total{{path="{p}",status="{s}"}} {n}'
                  for (p, s), n in sorted(counters.requests.items())]
        lines += ["# HELP cdip_m01_core_reachable M00 reachable at last overview build",
                  "# TYPE cdip_m01_core_reachable gauge", f"cdip_m01_core_reachable {int(builder.core_reachable)}",
                  "# HELP cdip_m01_events_buffered Events in the in-memory activity buffer",
                  "# TYPE cdip_m01_events_buffered gauge", f"cdip_m01_events_buffered {len(events)}",
                  "# HELP cdip_m01_registered M01 registered in M00", "# TYPE cdip_m01_registered gauge",
                  f"cdip_m01_registered {int(registrar.state['status'] == 'registered')}"]
        for k, v in gateway.counters.items():
            lines += [f"# TYPE cdip_m01_{k}_total counter", f"cdip_m01_{k}_total {v}"]
        lines += ["# TYPE cdip_m01_process_max_rss_bytes gauge",
                  f"cdip_m01_process_max_rss_bytes {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024}"]
        return "\n".join(lines) + "\n"

    # ------------------------------------------------------------------ API
    @app.get("/api/v1/config")
    def config() -> dict[str, Any]:
        return {"platform": {"name": PLATFORM_NAME, "acronym": PLATFORM_ACRONYM}, "module_id": MODULE_ID,
                "version": __version__, "started_at": started["at"],
                "refresh": {"min_s": REFRESH_MIN_S, "max_s": REFRESH_MAX_S, "default_s": settings.refresh_default_s},
                "capabilities": {"document_upload": False, "agent_execution": False, "administration": bool(settings.iam_url)},
                "assistant_portal_url": settings.assistant_portal_url}

    @app.get("/api/v1/overview")
    async def overview(request: Request) -> dict[str, Any]:
        return await builder.build(request.state.cid)

    @app.get("/api/v1/events")
    def list_events(limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
        return {"events": events.latest(limit)}

    @app.get("/api/v1/modules/{module_id}")
    async def module(module_id: str, request: Request) -> dict[str, Any]:
        if not _MODULE_RE.match(module_id):
            raise HTTPException(404, "unknown module id")
        ov = await builder.build(request.state.cid)
        entry = next((m for m in ov["modules"] if m["id"] == module_id), None)
        if entry is None:
            raise HTTPException(404, "module not in catalog")
        detail: dict[str, Any] | None = None
        if entry["registered"]:
            try:
                raw = await client.get(f"/api/v1/modules/{module_id}", request.state.cid)
                if raw:
                    detail = {k: raw.get(k) for k in ("version", "criticality", "capabilities", "issues", "history",
                                                       "registered_at", "updated_at", "health")}
            except CoreUnavailable:
                detail = None
        return {"module": entry, "registry": detail}

    # ------------------------------------------------------------------ /api/v2: administrators only
    @app.exception_handler(AdminFailure)
    async def _admin_failure(request: Request, e: AdminFailure):
        resp = error(request, e.status, e.code, e.message)
        if e.status == 401:
            gateway.clear_cookie(resp)
        return resp

    async def body(request: Request, limit: int = 8192) -> dict[str, Any]:
        raw = await request.body()
        try:
            data = json.loads(raw or b"{}") if len(raw) <= limit else None
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise AdminFailure(422, "invalid_request")
        return data

    @app.post("/api/v2/session/login")
    async def login(request: Request) -> Response:
        b = await body(request, 4096)
        u, pw = b.get("username"), b.get("password")
        if not isinstance(u, str) or not isinstance(pw, str) or not (0 < len(u) <= 64) or not (0 < len(pw) <= 256):
            return error(request, 422, "invalid_request", "Indica usuario y contraseña.")
        return await gateway.login(request, u, pw)

    @app.post("/api/v2/session/logout")
    async def logout(request: Request) -> Response:
        return await gateway.logout(request)

    @app.get("/api/v2/session")
    async def session(request: Request):
        p, tok = await gateway.admin(request)
        return await gateway.call(request, "GET", "users/me", tok)

    @app.post("/api/v2/session/password")
    async def own_password(request: Request):
        _, tok = await gateway.admin(request)
        b = await body(request)
        if set(b) != {"current_password", "new_password"}:
            return error(request, 422, "invalid_request")
        return await gateway.call(request, "POST", "users/me/password", tok, json=b)

    @app.get("/api/v2/admin/metrics")
    async def admin_metrics(request: Request):
        await gateway.admin(request)
        return MetricsCollector.public(await collector.collect(request.state.cid))

    @app.get("/api/v2/admin/users")
    async def admin_users(request: Request):
        _, tok = await gateway.admin(request)
        return await gateway.call(request, "GET", "users", tok)

    @app.post("/api/v2/admin/users")
    async def admin_create_user(request: Request):
        _, tok = await gateway.admin(request)
        return await gateway.call(request, "POST", "users", tok, json=await body(request))

    @app.patch("/api/v2/admin/users/{user_id}")
    async def admin_update_user(request: Request, user_id: str):
        _, tok = await gateway.admin(request)
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", user_id):
            return error(request, 404, "not_found", "El usuario no existe.")
        return await gateway.call(request, "PATCH", f"users/{user_id}", tok, json=await body(request))

    @app.get("/api/v2/admin/audit")
    async def admin_audit(request: Request, limit: int = Query(100, ge=1, le=500), before: int | None = Query(None, ge=1)):
        _, tok = await gateway.admin(request)
        params = {"limit": limit, **({"before": before} if before else {})}
        return await gateway.call(request, "GET", "audit", tok, params=params)

    @app.get("/api/v2/admin/events")
    async def admin_events(request: Request, limit: int = Query(200, ge=1, le=500)):
        await gateway.admin(request)
        return {"events": events.latest(limit)}

    # -- «Motor de IA»: provider-independent LLM configuration (adapters and storage live in M07)
    @app.get("/api/v2/admin/ai/config")
    async def ai_config(request: Request):
        _, tok = await gateway.admin(request)
        return await gateway.call_rag(request, "GET", "llm/config", tok)

    @app.get("/api/v2/admin/ai/history")
    async def ai_history(request: Request, limit: int = Query(20, ge=1, le=100)):
        _, tok = await gateway.admin(request)
        return await gateway.call_rag(request, "GET", "llm/history", tok, params={"limit": limit})

    @app.post("/api/v2/admin/ai/{action}")
    async def ai_action(request: Request, action: str):
        if action not in ("models", "test", "activate", "rollback"):
            return error(request, 404, "not_found", "Operación no válida.")
        _, tok = await gateway.admin(request)
        payload = None if action == "rollback" else await body(request, 16384)
        timeout = 60 if action == "models" else 1200  # a real inference on CPU may take minutes
        return await gateway.call_rag(request, "POST", f"llm/{action}", tok, timeout=timeout,
                                      **({"json": payload} if payload is not None else {}))

    # -- «Archivos y cargas»: file formats, quotas and resumable uploads (stored and enforced by M03)
    @app.get("/api/v2/admin/storage")
    async def storage_settings(request: Request):
        _, tok = await gateway.admin(request)
        return await gateway.call_storage(request, "GET", tok)

    @app.put("/api/v2/admin/storage")
    async def storage_settings_update(request: Request):
        _, tok = await gateway.admin(request)
        return await gateway.call_storage(request, "PUT", tok, json=await body(request, 16384))

    @app.get("/api/v2/admin/settings")
    async def admin_settings(request: Request):
        await gateway.admin(request)
        return {"version": __version__, "environment": settings.environment,
                "refresh": {"min_s": REFRESH_MIN_S, "max_s": REFRESH_MAX_S, "default_s": settings.refresh_default_s},
                "metrics_poll_interval_s": settings.metrics_poll_interval_s, "core_poll_interval_s": settings.core_poll_interval_s,
                "sources": {mid: bool(url) for mid, url in settings.sources.items()},
                "assistant_portal_url": settings.assistant_portal_url, "cookie_secure": settings.cookie_secure}

    # ------------------------------------------------------------------ static frontend
    static_root = settings.static_dir.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith(("api/", "health/")):
            raise HTTPException(404, "not found")
        candidate = (static_root / path).resolve() if path else static_root / "index.html"
        if path and candidate.is_file() and candidate.is_relative_to(static_root):
            return FileResponse(candidate)
        index = static_root / "index.html"
        if not index.is_file():
            raise HTTPException(503, "frontend not built")
        return FileResponse(index)

    return app
