"""M02 end-user portal: HTTP API + static frontend (es-ES).

- /api/v1: public, read-only portal information (configuration and real availability, contract
  assistant.portal-status@1.0.0).
- /api/v2: authenticated backend-for-frontend (CR-0007, phase G): session, documents, processing, assistant,
  comparison and the PDF editor. Every call to a module carries the user's own session token.
The browser talks only to M02 (same origin) and never sees module IDs, the catalogue or internal components.
"""

from __future__ import annotations

import asyncio
import json
import resource
import time
import logging
import re
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response

from . import MODULE_ID, PLATFORM_ACRONYM, PLATFORM_NAME, __version__
from .availability import AvailabilityService, now_iso
from .bff import Gateway, NoSession, UpstreamDown, UpstreamStatus, error
from .config import AssistantSettings
from .core_client import CoreClient
from .editor import EditorFailure, EditorService
from .iam_client import IdentityUnavailable, Introspector, Principal, Unauthenticated
from .registration import Registrar

log = logging.getLogger("cdip.assistant")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
# PDF.js runs its worker from 'self', compiles its image decoders from /pdfjs/wasm ('wasm-unsafe-eval' allows WebAssembly
# only, never JavaScript eval) and creates fonts/images from blob:/data: URLs. Nothing is loaded from elsewhere.
CSP = ("default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "connect-src 'self'; font-src 'self' data: blob:; worker-src 'self' blob:; object-src 'none'; base-uri 'none'; "
       "form-action 'none'; frame-ancestors 'none'")
MAX_EDITOR_BODY = 8 * 1024 * 1024


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({"ts": self.formatTime(record), "level": record.levelname, "logger": record.name,
                           "msg": record.getMessage(), "module": MODULE_ID})


def create_app(settings: AssistantSettings | None = None, client: CoreClient | None = None,
               transport=None, introspector: Introspector | None = None) -> FastAPI:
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
    started_at = time.time()
    gateway = Gateway(settings, transport=transport)
    editor = EditorService(settings, gateway)
    if introspector is None and settings.iam_url and settings.service_token:
        introspector = Introspector(settings.iam_url, settings.service_token.get_secret_value(), transport=transport)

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
        tasks.append(asyncio.create_task(editor.sweep_forever()))
        yield
        for task in tasks:
            task.cancel()
        for sess in list(editor.sessions.values()):
            editor.close(sess)
        await client.aclose()
        await gateway.aclose()
        if introspector is not None:
            await introspector.aclose()

    app = FastAPI(title="CDIP M02 Cognitive Assistant", version=__version__, lifespan=lifespan,
                  docs_url="/docs" if settings.environment != "prod" else None, redoc_url=None)
    app.state.availability, app.state.registrar, app.state.gateway, app.state.editor = availability, registrar, gateway, editor

    @app.middleware("http")
    async def guard(request: Request, call_next):
        incoming = request.headers.get("x-correlation-id")
        cid = incoming if incoming and _ID_RE.match(incoming) else f"req-{uuid.uuid4()}"  # neutral prefix: no module ID reaches the user
        request.state.cid = cid
        v2 = request.url.path.startswith("/api/v2/")
        if request.method not in ("GET", "HEAD") and not v2:
            response = JSONResponse({"error": "method not allowed", "correlation_id": cid}, 405)
        elif v2 and not gateway.csrf_ok(request):
            response = error(request, 403, "csrf")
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
        for k, v in {**gateway.counters, **{f"editor_{k}": v for k, v in editor.counters.items()}}.items():
            lines += [f"# TYPE cdip_m02_{k}_total counter", f"cdip_m02_{k}_total {v}"]
        lines += ["# TYPE cdip_m02_editor_open_sessions gauge", f"cdip_m02_editor_open_sessions {len(editor.sessions)}"]
        lines += ["# TYPE cdip_m02_process_max_rss_bytes gauge",
                  f"cdip_m02_process_max_rss_bytes {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024}",
                  "# TYPE cdip_m02_uptime_seconds gauge", f"cdip_m02_uptime_seconds {int(time.time() - started_at)}"]
        lines += ["# HELP cdip_m02_core_reachable M00 reachable at last availability check",
                  "# TYPE cdip_m02_core_reachable gauge", f"cdip_m02_core_reachable {int(availability.core_reachable)}",
                  "# HELP cdip_m02_registered M02 registered in M00", "# TYPE cdip_m02_registered gauge",
                  f"cdip_m02_registered {int(registrar.state['status'] == 'registered')}"]
        return "\n".join(lines) + "\n"

    # ------------------------------------------------------------------ end-user API (no internal details)
    @app.get("/api/v1/config")
    def config() -> dict[str, Any]:
        return {"platform": {"name": PLATFORM_NAME, "acronym": PLATFORM_ACRONYM}, "locale": "es-ES",
                "version": __version__, "refresh_s": 15,
                "editor": {"max_bytes": settings.editor_max_bytes, "max_pages": settings.editor_max_pages,
                           "session_ttl_s": int(settings.editor_ttl_s)}}

    @app.get("/api/v1/portal")
    async def portal(request: Request) -> dict[str, Any]:
        return await availability.status(request.state.cid)

    # ------------------------------------------------------------------ /api/v2: authenticated portal (BFF)
    async def user(request: Request) -> Principal:
        tok = gateway.token(request)
        if not tok:
            raise EditorFailure(401, "unauthenticated", "Tu sesión no es válida o ha caducado. Inicia sesión de nuevo.")
        if introspector is None:
            raise EditorFailure(503, "identity_unavailable", "El servicio de identidad no está disponible.")
        try:
            p = await introspector.principal(tok)
        except Unauthenticated as exc:
            raise EditorFailure(401, "unauthenticated", "Tu sesión no es válida o ha caducado. Inicia sesión de nuevo.") from exc
        except IdentityUnavailable as exc:
            raise EditorFailure(503, "identity_unavailable", "El servicio de identidad no está disponible.") from exc
        if p.is_service:
            raise EditorFailure(403, "forbidden", "No tienes permiso para realizar esta operación.")
        return p

    @app.exception_handler(EditorFailure)
    async def _editor_failure(request: Request, e: EditorFailure):
        return error(request, e.status, e.code, e.message)

    @app.exception_handler(UpstreamDown)
    async def _down(request: Request, e: UpstreamDown):
        return error(request, 503, "service_unavailable")

    @app.exception_handler(NoSession)
    async def _nosession(request: Request, e: NoSession):
        return error(request, 401, "unauthenticated")

    @app.exception_handler(UpstreamStatus)
    async def _upstatus(request: Request, e: UpstreamStatus):
        return gateway._relay_error(request, e.response)

    async def json_body(request: Request, limit: int = 65536) -> dict[str, Any]:
        raw = await request.body()
        if len(raw) > limit:
            raise EditorFailure(413, "too_large", "La petición es demasiado grande.")
        try:
            data = json.loads(raw or b"{}")
        except ValueError as exc:
            raise EditorFailure(422, "invalid_request", "La petición no es válida.") from exc
        if not isinstance(data, dict):
            raise EditorFailure(422, "invalid_request", "La petición no es válida.")
        return data

    @app.post("/api/v2/session/login")
    async def login(request: Request) -> Response:
        body = await json_body(request, 4096)
        u, pw = body.get("username"), body.get("password")
        if not isinstance(u, str) or not isinstance(pw, str) or not (0 < len(u) <= 64) or not (0 < len(pw) <= 256):
            return error(request, 422, "invalid_request", "Indica usuario y contraseña.")
        return await gateway.login(request, u, pw)

    @app.post("/api/v2/session/logout")
    async def logout(request: Request) -> Response:
        return await gateway.logout(request)

    @app.get("/api/v2/session")
    async def session(request: Request) -> Response:
        return await gateway.me(request)

    @app.post("/api/v2/session/password")
    async def password(request: Request) -> Response:
        body = await json_body(request, 4096)
        if set(body) != {"current_password", "new_password"} or not all(isinstance(v, str) for v in body.values()):
            return error(request, 422, "invalid_request")
        return await gateway.change_password(request, body)

    @app.get("/api/v2/documents/{doc_id}/processing")
    async def processing(request: Request, doc_id: str):
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", doc_id):
            return error(request, 404, "not_found")
        return await gateway.processing(request, doc_id)

    # -- PDF editor
    @app.post("/api/v2/editor/sessions", status_code=201)
    async def editor_open(request: Request):
        p = await user(request)
        body = await json_body(request)
        doc_id, version = str(body.get("document_id", "")), body.get("version")
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", doc_id) or (version is not None and (not isinstance(version, int) or version < 1)):
            return error(request, 422, "invalid_request")
        sess = await editor.create(request, p.subject, p.username or p.subject, doc_id, version)
        return JSONResponse(sess.view(), 201)

    @app.get("/api/v2/editor/sessions")
    async def editor_list(request: Request):
        p = await user(request)
        return {"items": [{"id": s.id, "document_id": s.document_id, "version": s.version, "title": s.title,
                           "modified": bool(s.history)} for s in editor.sessions.values() if s.owner == p.subject]}

    @app.get("/api/v2/editor/sessions/{sid}")
    async def editor_get(request: Request, sid: str):
        p = await user(request)
        return editor.get(sid, p.subject).view()

    @app.get("/api/v2/editor/sessions/{sid}/draft.pdf")
    async def editor_draft(request: Request, sid: str):
        p = await user(request)
        sess = editor.get(sid, p.subject)
        return FileResponse(sess.draft.path, media_type="application/pdf",
                            headers={"Content-Disposition": "inline; filename=\"borrador.pdf\""})

    @app.get("/api/v2/editor/sessions/{sid}/original.pdf")
    async def editor_original(request: Request, sid: str):
        p = await user(request)
        sess = editor.get(sid, p.subject)
        return FileResponse(sess.original, media_type="application/pdf",
                            headers={"Content-Disposition": "inline; filename=\"original.pdf\""})

    @app.post("/api/v2/editor/sessions/{sid}/operations")
    async def editor_op(request: Request, sid: str):
        p = await user(request)
        sess = editor.get(sid, p.subject)
        body = await json_body(request, MAX_EDITOR_BODY)
        body.pop("image_bytes", None)  # only the server sets raw bytes
        return (await editor.apply(request, sess, body)).view()

    @app.post("/api/v2/editor/sessions/{sid}/undo")
    async def editor_undo(request: Request, sid: str):
        p = await user(request)
        return (await editor.undo(editor.get(sid, p.subject))).view()

    @app.post("/api/v2/editor/sessions/{sid}/validate")
    async def editor_validate(request: Request, sid: str):
        p = await user(request)
        return await editor.validate(editor.get(sid, p.subject))

    @app.post("/api/v2/editor/sessions/{sid}/commit", status_code=201)
    async def editor_commit(request: Request, sid: str):
        p = await user(request)
        body = await json_body(request)
        if body.get("confirm") is not True:
            return error(request, 422, "confirmation_required", "Confirma los cambios antes de guardar.")
        desc = body.get("description", "")
        if not isinstance(desc, str) or len(desc) > 500:
            return error(request, 422, "invalid_request", "La descripción admite como máximo 500 caracteres.")
        doc = await editor.commit(request, editor.get(sid, p.subject), desc)
        return JSONResponse({"document": doc}, 201)

    @app.post("/api/v2/editor/sessions/{sid}/split", status_code=201)
    async def editor_split(request: Request, sid: str):
        p = await user(request)
        body = await json_body(request)
        try:
            ranges = [(int(a), int(b)) for a, b in body.get("ranges", [])]
        except (TypeError, ValueError):
            return error(request, 422, "invalid_range", "Rangos de páginas no válidos.")
        created = await editor.split(request, editor.get(sid, p.subject), ranges)
        return JSONResponse({"documents": created}, 201)

    @app.delete("/api/v2/editor/sessions/{sid}")
    async def editor_close(request: Request, sid: str):
        p = await user(request)
        editor.close(editor.get(sid, p.subject))
        return {"closed": True}

    # -- proxy (allow-list in bff.ROUTES); must stay the LAST /api/v2 route
    @app.api_route("/api/v2/{alias}/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def proxy(request: Request, alias: str, path: str):
        return await gateway.proxy(request, alias, path)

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
