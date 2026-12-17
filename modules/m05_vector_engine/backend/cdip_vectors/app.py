"""M05 HTTP API v1 + background workers. Internal service (no host port).

Every read requires an identity from M14. A user only ever searches their own documents (owner = their subject);
the RAG engine (M07) forwards the end user's token, so the user's scope applies end to end. Service identities see all
documents (statistics, administration). Only the active version of each non-deleted document is served unless a
version is requested explicitly.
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
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from . import MODULE_ID, __version__
from .clients import EmbeddingUnavailable, Embedder, SourceClient, SourceUnavailable
from .config import VectorSettings
from .core_client import CoreClient, CoreUnavailable
from .db import Database, DatabaseUnavailable, MigrationError
from .iam_client import IdentityUnavailable, Introspector, Principal, Unauthenticated
from .registration import Registrar
from .service import VectorService

log = logging.getLogger("cdip.vectors")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
MESSAGES = {"unauthenticated": "Se requiere iniciar sesión.", "forbidden": "No tienes permisos para esta operación.",
            "identity_unavailable": "El servicio de identidad no está disponible; la operación se ha denegado por seguridad.",
            "not_found": "Ese documento no está indexado o no te pertenece.",
            "not_cancellable": "La indexación ya había terminado: no se puede cancelar.",
            "embedding_unavailable": "El motor de búsqueda semántica no está disponible en este momento.",
            "database_unavailable": "El motor vectorial no está disponible.",
            "invalid_request": "La solicitud no es válida.", "internal_error": "Error interno del motor vectorial."}


class ApiError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=2000)
    mode: Literal["semantic", "text", "hybrid"] = "hybrid"
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)
    version: int | None = Field(default=None, ge=1)
    limit: int = Field(default=8, ge=1, le=200)
    owner: str | None = Field(default=None, max_length=80)  # services only (statistics / administration)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({"ts": self.formatTime(record), "level": record.levelname, "logger": record.name,
                           "msg": record.getMessage(), "module": MODULE_ID})


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def create_app(settings: VectorSettings | None = None, *, client: CoreClient | None = None,
               introspector: Introspector | None = None, docintel: SourceClient | None = None,
               repository: SourceClient | None = None, embedder: Embedder | None = None) -> FastAPI:
    settings = settings or VectorSettings.from_env()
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
    if docintel is None and settings.docintel_url:
        docintel = SourceClient(settings.docintel_url, svc_token, settings.http_timeout_s)
    if repository is None and settings.repository_url:
        repository = SourceClient(settings.repository_url, svc_token, settings.http_timeout_s)
    if embedder is None and settings.ollama_url:
        embedder = Embedder(settings.ollama_url, settings.embed_model, settings.embed_dim, settings.embed_threads,
                            settings.embed_timeout_s)
    registrar = Registrar(settings, client)
    db = Database(settings)
    svc = VectorService(settings, db, docintel, repository, embedder)
    state: dict[str, Any] = {"core_reachable": False, "docintel_reachable": None, "repository_reachable": None,
                             "embedder_ready": None, "migration_error": None, "startup_done": False}
    requests: dict[tuple[str, str], int] = {}
    started = time.time()

    async def db_forever():
        try:
            await db.run_forever()
        except MigrationError as exc:
            state["migration_error"] = str(exc)

    async def events_forever():
        while True:
            if db.pool is not None:
                for name, src, fn in (("docintel_reachable", docintel, svc.consume_docintel),
                                      ("repository_reachable", repository, svc.consume_repository)):
                    if src is None:
                        continue
                    try:
                        while await fn():
                            pass
                        state[name] = True
                    except SourceUnavailable:
                        state[name] = False
                    except DatabaseUnavailable:
                        pass
                    except Exception:
                        log.exception("event consumption error (%s)", name)
            await asyncio.sleep(settings.event_poll_interval_s)

    async def jobs_forever():
        await asyncio.sleep(1)
        while True:
            busy = False
            if db.pool is not None and docintel is not None and embedder is not None:
                try:
                    if not state["startup_done"]:
                        await svc.requeue_interrupted()
                        n = await svc.reindex_stale_model()
                        if n:
                            log.info("embedding model changed: %d version(s) queued for reindexing", n)
                        state["startup_done"] = True
                    busy = await svc.run_one()
                except DatabaseUnavailable:
                    pass
                except Exception:
                    log.exception("index runner error")
            if not busy:
                await asyncio.sleep(settings.job_poll_interval_s)

    async def embedder_poll():
        while True:
            state["embedder_ready"] = await embedder.available() if embedder else False
            await asyncio.sleep(15)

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
        log.info("cdip-m05 %s started (model=%s)", __version__, settings.embed_model)
        tasks = [asyncio.create_task(db_forever())]
        if settings.event_poll_interval_s > 0:
            tasks += [asyncio.create_task(events_forever()), asyncio.create_task(jobs_forever()),
                      asyncio.create_task(embedder_poll())]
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
        for c in (introspector, docintel, repository, embedder):
            if c is not None:
                await c.aclose()

    app = FastAPI(title="CDIP M05 Vector Engine", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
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

    @app.exception_handler(EmbeddingUnavailable)
    async def _emb(request: Request, e: EmbeddingUnavailable):
        return err(request, 503, "embedding_unavailable")

    @app.exception_handler(RequestValidationError)
    async def _val(request: Request, e):
        return err(request, 422, "invalid_request")

    async def principal(request: Request) -> Principal:
        if introspector is None:
            raise ApiError(503, "identity_unavailable")  # fail-closed
        h = request.headers.get("authorization", "")
        try:
            return await introspector.principal(h[7:].strip() if h.lower().startswith("bearer ") else None)
        except Unauthenticated:
            raise ApiError(401, "unauthenticated")
        except IdentityUnavailable:
            raise ApiError(503, "identity_unavailable")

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

        def chk(name, ok, yes, no):
            return {"name": name, "status": "ok" if ok else ("down" if name == "database" else "degraded"),
                    "detail": yes if ok else no}
        checks = [chk("database", db_ok, "base de datos accesible", f"base de datos no accesible ({db.last_error})"),
                  chk("embeddings", state["embedder_ready"], f"modelo {settings.embed_model} disponible",
                      f"modelo {settings.embed_model} no disponible o aún no comprobado"),
                  chk("docintel", state["docintel_reachable"], "inteligencia documental accesible",
                      "inteligencia documental no accesible o aún no consultada"),
                  chk("repository", state["repository_reachable"], "repositorio documental accesible",
                      "repositorio documental no accesible o aún no consultado"),
                  chk("identity", introspector is not None, "identidad configurada", "sin servicio de identidad")]
        if settings.self_register:
            checks.append(chk("core", state["core_reachable"], "núcleo (M00) accesible", "núcleo (M00) no accesible"))
        status = "ok" if all(c["status"] == "ok" for c in checks) else "degraded"
        return {"module_id": MODULE_ID, "version": __version__, "status": status, "checked_at": now_iso(), "checks": checks}

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics():
        lines = ["# TYPE cdip_m05_http_requests_total counter"]
        lines += [f'cdip_m05_http_requests_total{{path="{p}",status="{s}"}} {n}' for (p, s), n in sorted(requests.items())]
        for k, v in svc.counters.items():
            lines += [f"# TYPE cdip_m05_{k}_total counter", f"cdip_m05_{k}_total {v}"]
        if svc.search_latencies:
            lat = sorted(svc.search_latencies)
            lines += ["# TYPE cdip_m05_search_latency_ms_p50 gauge", f"cdip_m05_search_latency_ms_p50 {lat[len(lat) // 2]}"]
        lines += ["# TYPE cdip_m05_uptime_seconds gauge", f"cdip_m05_uptime_seconds {int(time.time() - started)}"]
        lines += ["# TYPE cdip_m05_process_max_rss_bytes gauge",
                  f"cdip_m05_process_max_rss_bytes {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024}"]  # CR-0007 H
        return "\n".join(lines) + "\n"

    # ---------------------------------------------------------------- API
    @app.post("/api/v1/search")
    async def search(request: Request, body: SearchRequest):
        p = await principal(request)
        owner = body.owner if p.is_service else p.subject  # a user can never widen their scope
        return await svc.search(body.query, body.mode, owner, body.document_ids, body.version, body.limit,
                                "service" if p.is_service else "user")

    @app.get("/api/v1/jobs")
    async def jobs(request: Request, document_id: str | None = None, limit: int = Query(50, ge=1, le=500)):
        p = await principal(request)
        return {"items": await svc.jobs(None if p.is_service else p.subject, uid(document_id) if document_id else None, limit)}

    @app.post("/api/v1/jobs/{document_id}/{version}/cancel")
    async def cancel(request: Request, document_id: str, version: int):
        p = await principal(request)
        if p.is_service:
            raise ApiError(403, "forbidden")
        job = await svc.cancel(uid(document_id), version, None if p.role == "ADMINISTRADOR" else p.subject)
        if job is None:
            raise ApiError(409, "not_cancellable")
        return job

    @app.get("/api/v1/documents/{document_id}")
    async def document(request: Request, document_id: str):
        p = await principal(request)
        d = await svc.document(None if p.is_service else p.subject, uid(document_id))
        if d is None:
            raise ApiError(404, "not_found")
        return d

    @app.post("/api/v1/documents/{document_id}/reindex")
    async def reindex_one(request: Request, document_id: str):
        p = await principal(request)
        if p.is_service:
            raise ApiError(403, "forbidden")
        n = await svc.reindex(uid(document_id), None if p.role == "ADMINISTRADOR" else p.subject)
        if n == 0:
            raise ApiError(404, "not_found")
        return {"queued": n}

    @app.post("/api/v1/reindex")
    async def reindex_all(request: Request):
        p = await principal(request)
        if p.is_service or p.role != "ADMINISTRADOR":
            raise ApiError(403, "forbidden")
        return {"queued": await svc.reindex(None, None)}

    @app.get("/api/v1/stats")
    async def stats(request: Request):
        p = await principal(request)
        if not (p.is_service or p.role == "ADMINISTRADOR"):
            raise ApiError(403, "forbidden")
        return await svc.stats()

    return app
