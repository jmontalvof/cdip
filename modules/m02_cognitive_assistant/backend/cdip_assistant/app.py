"""M02 end-user portal: HTTP API + static frontend (es-ES).

Read-only in this phase (GET/HEAD only): no uploads, no queries and no agent execution exist until their services
do. The browser talks only to M02 (same origin) and never sees module IDs, the catalogue or internal components.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from . import MODULE_ID, PLATFORM_ACRONYM, PLATFORM_NAME, __version__
from .availability import AvailabilityService, now_iso
from .config import AssistantSettings
from .core_client import CoreClient
from .registration import Registrar

log = logging.getLogger("cdip.assistant")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({"ts": self.formatTime(record), "level": record.levelname, "logger": record.name,
                           "msg": record.getMessage(), "module": MODULE_ID})


def create_app(settings: AssistantSettings | None = None, client: CoreClient | None = None) -> FastAPI:
    settings = settings or AssistantSettings.from_env()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger("cdip")
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level)
    root.propagate = False

    token = settings.registration_token.get_secret_value() if settings.registration_token else None
    client = client or CoreClient(settings.core_url, settings.core_timeout_s, token)
    registrar = Registrar(settings, client)
    availability = AvailabilityService(settings, client)
    requests: dict[tuple[str, str], int] = {}

    async def poll_core_forever() -> None:
        # Readiness follows M00 without depending on end-user traffic (lesson from M01).
        while True:
            try:
                await availability.status(f"poll-{uuid.uuid4()}")
            except Exception:  # never let the background loop die
                log.exception("availability poll error")
            await asyncio.sleep(settings.core_poll_interval_s)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        log.info("cdip-m02 %s started", __version__)
        tasks = []
        if settings.self_register:
            tasks.append(asyncio.create_task(registrar.run_forever()))
        if settings.core_poll_interval_s > 0:
            tasks.append(asyncio.create_task(poll_core_forever()))
        yield
        for task in tasks:
            task.cancel()
        await client.aclose()

    app = FastAPI(title="CDIP M02 Cognitive Assistant", version=__version__, lifespan=lifespan,
                  docs_url="/docs" if settings.environment != "prod" else None, redoc_url=None)
    app.state.availability, app.state.registrar = availability, registrar

    @app.middleware("http")
    async def guard(request: Request, call_next):
        incoming = request.headers.get("x-correlation-id")
        cid = incoming if incoming and _ID_RE.match(incoming) else f"req-{uuid.uuid4()}"  # neutral prefix: no module ID reaches the user
        request.state.cid = cid
        if request.method not in ("GET", "HEAD"):
            response = JSONResponse({"error": "method not allowed: M02 is read-only in this phase",
                                     "correlation_id": cid}, 405)
        else:
            try:
                response = await call_next(request)
            except Exception:
                log.exception("unhandled error on %s", request.url.path)
                response = JSONResponse({"error": "internal error", "correlation_id": cid}, 500)
        route = request.scope.get("route")
        key = (getattr(route, "path", "static"), str(response.status_code))
        requests[key] = requests.get(key, 0) + 1
        response.headers.update({
            "X-Correlation-ID": cid, "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer", "Content-Security-Policy": CSP,
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        })
        if request.url.path.startswith(("/api/", "/health")):
            response.headers["Cache-Control"] = "no-store"
        return response

    # ------------------------------------------------------------------ health / metrics (operators only)
    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"module_id": MODULE_ID, "status": "ok"}

    @app.get("/health/ready")
    def ready() -> JSONResponse:
        ui = (settings.static_dir / "index.html").is_file()
        core_ok = availability.core_reachable
        status = "ok" if ui and core_ok else ("degraded" if ui else "down")
        body = {"module_id": MODULE_ID, "version": __version__, "status": status, "checked_at": now_iso(),
                "checks": [{"name": "frontend", "status": "ok" if ui else "down"},
                           {"name": "core", "status": "ok" if core_ok else "degraded",
                            "detail": "núcleo (M00) accesible" if core_ok else "núcleo (M00) no accesible o aún no consultado"}]}
        return JSONResponse(body, 200 if status != "down" else 503)

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics() -> str:
        lines = ["# HELP cdip_m02_http_requests_total HTTP requests handled by M02",
                 "# TYPE cdip_m02_http_requests_total counter"]
        lines += [f'cdip_m02_http_requests_total{{path="{p}",status="{s}"}} {n}' for (p, s), n in sorted(requests.items())]
        lines += ["# HELP cdip_m02_core_reachable M00 reachable at last availability check",
                  "# TYPE cdip_m02_core_reachable gauge", f"cdip_m02_core_reachable {int(availability.core_reachable)}",
                  "# HELP cdip_m02_registered M02 registered in M00", "# TYPE cdip_m02_registered gauge",
                  f"cdip_m02_registered {int(registrar.state['status'] == 'registered')}"]
        return "\n".join(lines) + "\n"

    # ------------------------------------------------------------------ end-user API (no internal details)
    @app.get("/api/v1/config")
    def config() -> dict[str, Any]:
        return {"platform": {"name": PLATFORM_NAME, "acronym": PLATFORM_ACRONYM}, "locale": "es-ES",
                "version": __version__, "refresh_s": 15}

    @app.get("/api/v1/portal")
    async def portal(request: Request) -> dict[str, Any]:
        return await availability.status(request.state.cid)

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
