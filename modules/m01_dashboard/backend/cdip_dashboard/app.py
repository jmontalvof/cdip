"""M01 Dashboard HTTP API + static frontend. Read-only: only GET endpoints exist."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from . import MODULE_ID, PLATFORM_ACRONYM, PLATFORM_NAME, __version__
from .config import REFRESH_MAX_S, REFRESH_MIN_S, DashboardSettings
from .core_client import CoreClient, CoreUnavailable
from .events import EventLog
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


def create_app(settings: DashboardSettings | None = None, client: CoreClient | None = None) -> FastAPI:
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
    builder = OverviewBuilder(settings, client, events, registrar.status, cgroup)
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

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        events.add("dashboard.started", MODULE_ID, "info", f"cdip-m01 {__version__} iniciado", "M01")
        tasks = []
        if settings.self_register:
            tasks.append(asyncio.create_task(registrar.run_forever()))
        if settings.core_poll_interval_s > 0:
            tasks.append(asyncio.create_task(poll_core_forever()))
        yield
        for task in tasks:
            task.cancel()
        await client.aclose()

    app = FastAPI(title="CDIP M01 Dashboard", version=__version__, lifespan=lifespan,
                  docs_url="/docs" if settings.environment != "prod" else None, redoc_url=None)
    app.state.builder, app.state.registrar, app.state.events = builder, registrar, events

    @app.middleware("http")
    async def guard(request: Request, call_next):
        incoming = request.headers.get("x-correlation-id")
        cid = incoming if incoming and _ID_RE.match(incoming) else f"m01-{uuid.uuid4()}"
        request.state.cid = cid
        if request.method not in ("GET", "HEAD"):
            response = JSONResponse({"error": "method not allowed: M01 is read-only", "correlation_id": cid}, 405)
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
        return "\n".join(lines) + "\n"

    # ------------------------------------------------------------------ API
    @app.get("/api/v1/config")
    def config() -> dict[str, Any]:
        return {"platform": {"name": PLATFORM_NAME, "acronym": PLATFORM_ACRONYM}, "module_id": MODULE_ID,
                "version": __version__, "started_at": started["at"],
                "refresh": {"min_s": REFRESH_MIN_S, "max_s": REFRESH_MAX_S, "default_s": settings.refresh_default_s},
                "capabilities": {"document_upload": False, "agent_execution": False},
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
