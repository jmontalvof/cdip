"""M04 HTTP API v1 + background workers. Internal service (no host port).

Reads require an identity from M14: users see only their own documents' derived data; service identities (M05,
M07, M02 backend) see all. Nothing here writes to M03 or modifies an original.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import resource
import shutil
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse

from . import MODULE_ID, __version__
from .config import DocintelSettings
from .core_client import CoreClient, CoreUnavailable
from .db import Database, DatabaseUnavailable, MigrationError
from .iam_client import IdentityUnavailable, Introspector, Principal, Unauthenticated
from .m03_client import RepositoryClient, RepositoryUnavailable
from .query import QueryError, TableQuery
from .registration import Registrar
from .service import DocintelService

log = logging.getLogger("cdip.docintel")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
MESSAGES = {"unauthenticated": "Se requiere iniciar sesión.", "forbidden": "No tienes permisos para esta operación.",
            "identity_unavailable": "El servicio de identidad no está disponible; la operación se ha denegado por seguridad.",
            "not_found": "No hay datos de procesamiento para ese documento y versión.",
            "not_retryable": "Solo se pueden reintentar los procesamientos que terminaron con error o se cancelaron.",
            "not_cancellable": "El procesamiento ya había terminado: no se puede cancelar.",
            "invalid_query": "La consulta no es válida para estos datos.",
            "database_unavailable": "El servicio de inteligencia documental no está disponible.",
            "invalid_request": "La solicitud no es válida.", "internal_error": "Error interno de inteligencia documental."}


class ApiError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {"ts": self.formatTime(record), "level": record.levelname, "logger": record.name,
                 "msg": record.getMessage(), "module": MODULE_ID}
        if record.exc_info:  # the cause of an unhandled error must be in the log
            entry["error"] = f"{record.exc_info[0].__name__}: {str(record.exc_info[1])[:500]}"
        return json.dumps(entry)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def create_app(settings: DocintelSettings | None = None, *, client: CoreClient | None = None,
               introspector: Introspector | None = None, repository: RepositoryClient | None = None) -> FastAPI:
    settings = settings or DocintelSettings.from_env()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger("cdip")
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level)
    root.propagate = False
    token = settings.registration_token.get_secret_value() if settings.registration_token else None
    client = client or CoreClient(settings.core_url, settings.core_timeout_s, token)
    svc_token = settings.service_token.get_secret_value() if settings.service_token else ""
    if introspector is None and settings.iam_url:
        introspector = Introspector(settings.iam_url, svc_token, cache_ttl_s=settings.iam_cache_ttl_s)
    if repository is None and settings.repository_url:
        repository = RepositoryClient(settings.repository_url, svc_token, settings.http_timeout_s)
    registrar = Registrar(settings, client)
    db = Database(settings)
    svc = DocintelService(settings, db, repository)
    state: dict[str, Any] = {"core_reachable": False, "repository_reachable": None, "migration_error": None,
                             "requeued": 0, "last_event_poll": None}
    requests: dict[tuple[str, str], int] = {}
    started = time.time()

    async def db_forever():
        try:
            await db.run_forever()
        except MigrationError as exc:
            state["migration_error"] = str(exc)

    async def events_forever():
        while True:
            if db.pool is not None and repository is not None:
                try:
                    while await svc.consume_events():
                        pass
                    state["repository_reachable"] = True
                    state["last_event_poll"] = now_iso()
                except RepositoryUnavailable:
                    state["repository_reachable"] = False
                except DatabaseUnavailable:
                    pass
                except Exception:
                    log.exception("event consumption error")
            await asyncio.sleep(settings.event_poll_interval_s)

    async def jobs_forever(n: int):
        await asyncio.sleep(1 + n)
        while True:
            busy = False
            if db.pool is not None and repository is not None:
                try:
                    if n == 0 and state["requeued"] == 0:
                        state["requeued"] = await svc.requeue_interrupted() or -1
                    busy = await svc.run_one()
                except DatabaseUnavailable:
                    pass
                except Exception:
                    log.exception("job runner error")
            if not busy:
                await asyncio.sleep(settings.job_poll_interval_s)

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
        log.info("cdip-m04 %s started (ocr=%s, tesseract=%s)", __version__, settings.ocr_enabled, bool(shutil.which("tesseract")))
        tasks = [asyncio.create_task(db_forever())]
        if settings.event_poll_interval_s > 0:
            tasks.append(asyncio.create_task(events_forever()))
            tasks += [asyncio.create_task(jobs_forever(i)) for i in range(settings.job_concurrency)]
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
        for c in (introspector, repository):
            if c is not None:
                await c.aclose()

    app = FastAPI(title="CDIP M04 Document Intelligence", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.svc, app.state.db, app.state.registrar, app.state.status = svc, db, registrar, state

    def err(request: Request, status: int, code: str) -> JSONResponse:
        return JSONResponse({"error": {"code": code, "message": MESSAGES.get(code, MESSAGES["internal_error"]),
                                       "correlation_id": request.state.cid}}, status)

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
                                 "Cache-Control": "no-store", "X-Frame-Options": "DENY"})
        return response

    @app.exception_handler(ApiError)
    async def _api(request: Request, e: ApiError):
        return err(request, e.status, e.code)

    @app.exception_handler(DatabaseUnavailable)
    async def _db(request: Request, e: DatabaseUnavailable):
        return err(request, 503, "database_unavailable")

    @app.exception_handler(RequestValidationError)
    async def _val(request: Request, e):
        return err(request, 422, "invalid_request")

    async def principal(request: Request) -> Principal:
        if introspector is None:
            raise ApiError(503, "identity_unavailable")  # fail-closed: no identity provider, no data
        h = request.headers.get("authorization", "")
        try:
            return await introspector.principal(h[7:].strip() if h.lower().startswith("bearer ") else None)
        except Unauthenticated:
            raise ApiError(401, "unauthenticated")
        except IdentityUnavailable:
            raise ApiError(503, "identity_unavailable")

    async def scope(request: Request) -> str | None:
        p = await principal(request)
        return None if p.is_service else p.subject

    async def service_or_admin(request: Request) -> None:
        p = await principal(request)
        if not (p.is_service or p.role == "ADMINISTRADOR"):
            raise ApiError(403, "forbidden")

    def uid(value: str) -> uuid.UUID:
        try:
            return uuid.UUID(value)
        except ValueError as exc:
            raise ApiError(404, "not_found") from exc

    # ---------------------------------------------------------------- health / metrics
    @app.get("/health/live")
    def live():
        return {"module_id": MODULE_ID, "status": "ok"}

    @app.get("/health/ready")
    async def ready():
        db_ok = await db.ping() if db.pool is not None else False
        checks = [{"name": "database", "status": "ok" if db_ok else "down",
                   "detail": "base de datos accesible" if db_ok else f"base de datos no accesible ({db.last_error})"},
                  {"name": "repository", "status": "ok" if state["repository_reachable"] else "degraded",
                   "detail": "repositorio documental accesible" if state["repository_reachable"] else "repositorio documental no accesible o aún no consultado"},
                  {"name": "identity", "status": "ok" if introspector else "degraded",
                   "detail": "identidad configurada" if introspector else "sin servicio de identidad"},
                  {"name": "ocr", "status": "ok" if (shutil.which("tesseract") or not settings.ocr_enabled) else "degraded",
                   "detail": "Tesseract disponible" if shutil.which("tesseract") else "Tesseract no disponible"}]
        if settings.self_register:
            checks.append({"name": "core", "status": "ok" if state["core_reachable"] else "degraded",
                           "detail": "núcleo (M00) accesible" if state["core_reachable"] else "núcleo (M00) no accesible"})
        status = "ok" if all(c["status"] == "ok" for c in checks) else "degraded"
        return {"module_id": MODULE_ID, "version": __version__, "status": status, "checked_at": now_iso(), "checks": checks}

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics():
        lines = ["# TYPE cdip_m04_http_requests_total counter"]
        lines += [f'cdip_m04_http_requests_total{{path="{p}",status="{s}"}} {n}' for (p, s), n in sorted(requests.items())]
        for k, v in svc.counters.items():
            lines += [f"# TYPE cdip_m04_{k}_total counter", f"cdip_m04_{k}_total {v}"]
        if svc.last_durations:
            lines += ["# TYPE cdip_m04_last_job_seconds gauge", f"cdip_m04_last_job_seconds {svc.last_durations[-1]}"]
        lines += ["# TYPE cdip_m04_process_max_rss_bytes gauge",
                  f"cdip_m04_process_max_rss_bytes {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024}",
                  "# TYPE cdip_m04_uptime_seconds gauge", f"cdip_m04_uptime_seconds {int(time.time() - started)}"]
        return "\n".join(lines) + "\n"

    # ---------------------------------------------------------------- API
    @app.get("/api/v1/jobs")
    async def jobs(request: Request, document_id: str | None = None, limit: int = Query(50, ge=1, le=500)):
        return {"items": await svc.jobs(await scope(request), uid(document_id) if document_id else None, limit)}

    @app.post("/api/v1/jobs/{document_id}/{version}/retry")
    async def retry(request: Request, document_id: str, version: int):
        p = await principal(request)
        if p.is_service:
            raise ApiError(403, "forbidden")
        owner = None if p.role == "ADMINISTRADOR" else p.subject
        job = await svc.retry(uid(document_id), version, owner)
        if job is None:
            raise ApiError(409, "not_retryable")
        return job

    @app.post("/api/v1/jobs/{document_id}/{version}/cancel")
    async def cancel(request: Request, document_id: str, version: int):
        p = await principal(request)
        if p.is_service:
            raise ApiError(403, "forbidden")
        owner = None if p.role == "ADMINISTRADOR" else p.subject
        job = await svc.cancel(uid(document_id), version, owner)
        if job is None:
            raise ApiError(409, "not_cancellable")
        return job

    @app.get("/api/v1/documents/{document_id}/versions/{version}/datasets")
    async def datasets(request: Request, document_id: str, version: int):
        items = await svc.datasets(await scope(request), uid(document_id), version)
        if items is None:
            raise ApiError(404, "not_found")
        return {"items": items}

    @app.get("/api/v1/documents/{document_id}/versions/{version}/datasets/{idx}/rows")
    async def dataset_rows(request: Request, document_id: str, version: int, idx: int, start: int = Query(1, ge=0),
                           limit: int = Query(50, ge=1, le=200)):
        try:
            out = await svc.rows(await scope(request), uid(document_id), version, idx, start, limit)
        except QueryError as exc:
            raise ApiError(404, "not_found") from exc
        if out is None:
            raise ApiError(404, "not_found")
        return out

    @app.post("/api/v1/documents/{document_id}/versions/{version}/query")
    async def table_query(request: Request, document_id: str, version: int):
        owner = await scope(request)
        raw = await request.body()
        if len(raw) > 32768:
            raise ApiError(413, "invalid_request")
        try:
            query = TableQuery.model_validate_json(raw or b"{}")
        except ValueError as exc:
            raise ApiError(422, "invalid_query") from exc
        try:
            out = await svc.query(owner, uid(document_id), version, query)
        except QueryError as exc:
            return JSONResponse({"error": {"code": exc.code, "message": MESSAGES["invalid_query"], "detail": exc.detail,
                                           "correlation_id": request.state.cid}}, 422)
        if out is None:
            raise ApiError(404, "not_found")
        return out

    @app.get("/api/v1/documents/{document_id}/versions/{version}")
    async def document(request: Request, document_id: str, version: int):
        d = await svc.document(await scope(request), uid(document_id), version)
        if d is None:
            raise ApiError(404, "not_found")
        return d

    @app.get("/api/v1/documents/{document_id}/versions/{version}/pages")
    async def pages(request: Request, document_id: str, version: int, page: int | None = Query(None, ge=1)):
        items = await svc.pages(await scope(request), uid(document_id), version, page)
        if items is None:
            raise ApiError(404, "not_found")
        return {"items": items}

    @app.get("/api/v1/documents/{document_id}/versions/{version}/chunks")
    async def chunks(request: Request, document_id: str, version: int, offset: int = Query(0, ge=0),
                     limit: int | None = Query(None, ge=1, le=2000)):
        """All fragments, or one block of them (offset/limit, CR-0009: large documents are read block by block)."""
        owner, doc = await scope(request), uid(document_id)
        items = await svc.chunks(owner, doc, version, offset, limit)
        if items is None:
            raise ApiError(404, "not_found")
        if limit is None:
            return {"items": items}
        return {"items": items, "total": await svc.chunk_count(owner, doc, version)}

    @app.get("/api/v1/documents/{document_id}/versions/{version}/tables")
    async def tables(request: Request, document_id: str, version: int):
        items = await svc.tables(await scope(request), uid(document_id), version)
        if items is None:
            raise ApiError(404, "not_found")
        return {"items": items}

    @app.get("/api/v1/events")
    async def events(request: Request, after: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=1000)):
        p = await principal(request)
        if not p.is_service:
            raise ApiError(403, "forbidden")
        return await svc.events(after, limit)

    @app.get("/api/v1/stats")
    async def stats(request: Request):
        await service_or_admin(request)
        return await svc.stats()

    return app
