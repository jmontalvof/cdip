"""M03 Document Repository HTTP API v1 (no UI, no host port: consumed by CDIP modules over cdip-net).

CR-0007: writes are accepted only from users authenticated by M14 (session introspection); service identities may
read any document (M04 processing) but never write. Without an identity provider every write is blocked
(403 ingestion_disabled). The isolated test environment may build the app with ingestion_allowed=True, which
only the isolated test environment does (policy.INGESTION_ALLOWED stays False until M14). The write gate is the
first thing every write route evaluates: no byte of the body is read and the database is not touched.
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
from typing import Any, Callable
from urllib.parse import quote

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import ValidationError

from . import MODULE_ID, __version__
from .config import DocumentsSettings
from .core_client import CoreClient, CoreUnavailable
from .db import Database, DatabaseUnavailable, MigrationError
from .formats import FORMATS, FORMAT_BY_MEDIA
from .errors import ApiError
from .iam_client import IdentityUnavailable, Introspector, Principal, Unauthenticated
from .policy import DEFAULT_SUBJECT, INGESTION_ALLOWED
from .registration import Registrar
from .service import IntegrityFailure, MetadataPatch, Repository, parse_metadata_header, parse_version_header
from .storage import BlobStore, InsufficientStorage, StorageError
from .uploads import UploadCreate, UploadManager

log = logging.getLogger("cdip.documents")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
_SUBJECT_RE = re.compile(r"^[a-z]+:[A-Za-z0-9._@-]{1,64}$")  # test harness subjects only
CONTENT_CSP = "sandbox; default-src 'none'"  # content opened from the API can never run scripts in the browser
WRITE_ACTIONS = ("archive", "restore", "release")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({"ts": self.formatTime(record), "level": record.levelname, "logger": record.name,
                           "msg": record.getMessage(), "module": MODULE_ID})


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def create_app(settings: DocumentsSettings | None = None, *, ingestion_allowed: bool = INGESTION_ALLOWED,
               subject_header: str | None = None, client: CoreClient | None = None,
               introspector: Introspector | None = None) -> FastAPI:
    """Build the app. ``ingestion_allowed`` and ``subject_header`` exist ONLY for the isolated test environment;
    the operational entry point (__main__) never passes them."""
    settings = settings or DocumentsSettings.from_env()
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
    store = BlobStore(settings.blob_root)
    repo = Repository(settings, db, store)
    uploads = UploadManager(repo)
    db.on_connect = repo.load_limits
    state: dict[str, Any] = {"core_reachable": False, "core_checked": False, "migration_error": None,
                             "storage_error": None, "last_reconcile": None, "last_purge": None, "last_verify": None}
    requests: dict[tuple[str, str], int] = {}

    if introspector is None and settings.iam_url and not subject_header:
        introspector = Introspector(settings.iam_url, settings.service_token.get_secret_value(),
                                    settings.iam_timeout_s, settings.iam_cache_ttl_s)
    writes_enabled = bool(subject_header and ingestion_allowed) or (introspector is not None and not subject_header)

    async def principal(request: Request) -> Principal:
        if subject_header:  # isolated test environment only
            value = request.headers.get(subject_header, "")
            if not _SUBJECT_RE.match(value):
                raise ApiError(400, "invalid_request", f"cabecera {subject_header} no válida")
            return Principal("test", value, "USUARIO")
        if introspector is not None:
            h = request.headers.get("authorization", "")
            try:
                return await introspector.principal(h[7:].strip() if h.lower().startswith("bearer ") else None)
            except Unauthenticated:
                raise ApiError(401, "unauthenticated")
            except IdentityUnavailable:
                raise ApiError(503, "identity_unavailable")  # fail-closed
        return Principal("anonymous", DEFAULT_SUBJECT, "NONE")

    async def reader(request: Request) -> str | None:
        """Owner scope for reads: own documents for users, every document for service identities."""
        p = await principal(request)
        request.state.principal = p
        return None if p.is_service else p.subject

    async def admin(request: Request) -> str:
        """Storage settings: only a USER with the ADMINISTRADOR role (CR-0009); services and tests never."""
        p = await principal(request)
        if p.kind != "user" or p.role != "ADMINISTRADOR":
            raise ApiError(403, "forbidden")
        return p.subject

    async def writer(request: Request) -> str:
        if not writes_enabled:
            raise ApiError(403, "ingestion_disabled")
        p = await principal(request)
        request.state.principal = p
        if p.kind not in ("user", "test"):
            raise ApiError(403, "forbidden")  # services never write documents
        return p.subject

    async def loop(name: str, interval: float, fn: Callable, initial_delay: float = 0) -> None:
        await asyncio.sleep(initial_delay)
        while True:
            try:
                if db.pool is not None:
                    state[f"last_{name}"] = {"at": now_iso(), "result": await fn(f"sys-{name}-{uuid.uuid4()}")}
            except (DatabaseUnavailable, StorageError):
                pass
            except Exception:
                log.exception("%s loop error", name)
            await asyncio.sleep(interval)

    async def db_forever() -> None:
        try:
            await db.run_forever()
        except MigrationError as exc:
            state["migration_error"] = str(exc)

    started_at = time.time()

    async def startup_reconcile() -> None:
        # Files older than this process are leftovers of a previous run (crash, kill): removed immediately.
        # Files newer than the start belong to uploads of this process and are never touched here.
        while db.pool is None:
            await asyncio.sleep(1)
        try:
            state["last_reconcile"] = {"at": now_iso(), "result": await repo.reconcile("sys-startup", 0, not_after=started_at)}
            log.info("startup reconciliation: %s", state["last_reconcile"]["result"])
        except Exception:
            log.exception("startup reconciliation failed")

    async def core_poll_forever() -> None:
        while True:
            try:
                await client.get(f"/api/v1/modules/{MODULE_ID}")
                state["core_reachable"] = True
            except CoreUnavailable:
                state["core_reachable"] = False
            except Exception:
                log.exception("core poll error")
            state["core_checked"] = True
            await asyncio.sleep(settings.core_poll_interval_s)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        log.info("cdip-m03 %s started (ingestion_allowed=%s)", __version__, ingestion_allowed)
        try:
            store.ensure_layout()
            uploads.ensure_layout()
        except Exception as exc:
            state["storage_error"] = type(exc).__name__
            log.error("blob store unavailable: %s", exc)
        tasks = [asyncio.create_task(db_forever()), asyncio.create_task(startup_reconcile())]
        if settings.self_register:
            tasks.append(asyncio.create_task(registrar.run_forever()))
        if settings.core_poll_interval_s > 0:
            tasks.append(asyncio.create_task(core_poll_forever()))
        if settings.purge_interval_s > 0:
            tasks.append(asyncio.create_task(loop("purge", settings.purge_interval_s, repo.purge_due, 30)))
        if settings.verify_interval_s > 0:
            tasks.append(asyncio.create_task(loop("verify", min(settings.verify_interval_s, 3600), repo.verify_due, 60)))
        if settings.reconcile_interval_s > 0:
            tasks.append(asyncio.create_task(loop(
                "reconcile", settings.reconcile_interval_s,
                lambda cid: repo.reconcile(cid, settings.reconcile_grace_s), settings.reconcile_interval_s)))
            tasks.append(asyncio.create_task(loop(
                "uploads", min(settings.reconcile_interval_s, 600), lambda cid: uploads.expire(cid, settings.reconcile_grace_s), 120)))
        yield
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await db.close()
        await client.aclose()
        if introspector is not None:
            await introspector.aclose()

    app = FastAPI(title="CDIP M03 Document Repository", version=__version__, lifespan=lifespan,
                  docs_url="/docs" if settings.environment != "prod" else None, redoc_url=None)
    app.state.uploads = uploads
    app.state.repo, app.state.db, app.state.store, app.state.registrar, app.state.status = repo, db, store, registrar, state

    @app.middleware("http")
    async def guard(request: Request, call_next):
        incoming = request.headers.get("x-correlation-id")
        cid = incoming if incoming and _ID_RE.match(incoming) else f"req-{uuid.uuid4()}"
        request.state.cid = cid
        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled error on %s", request.url.path)
            response = JSONResponse(ApiError(500, "internal_error").body(cid), 500)
        route = request.scope.get("route")
        key = (getattr(route, "path", "unmatched"), str(response.status_code))
        requests[key] = requests.get(key, 0) + 1
        response.headers.update({"X-Correlation-ID": cid, "X-Content-Type-Options": "nosniff",
                                 "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                                 "Cache-Control": "no-store"})
        response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        return response

    def err(request: Request, e: ApiError) -> JSONResponse:
        return JSONResponse(e.body(request.state.cid), e.status)

    @app.exception_handler(ApiError)
    async def _api(request: Request, e: ApiError):
        return err(request, e)

    @app.exception_handler(DatabaseUnavailable)
    async def _db(request: Request, e: DatabaseUnavailable):
        return err(request, ApiError(503, "database_unavailable"))

    @app.exception_handler(InsufficientStorage)
    async def _full(request: Request, e: InsufficientStorage):
        return err(request, ApiError(507, "insufficient_storage"))

    @app.exception_handler(StorageError)
    async def _storage(request: Request, e: StorageError):
        return err(request, ApiError(500, "storage_error"))

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, e: Exception):
        return err(request, ApiError(422, "invalid_request"))

    # ------------------------------------------------------------------ health / metrics
    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"module_id": MODULE_ID, "status": "ok"}

    @app.get("/health/ready")
    async def ready() -> JSONResponse:
        db_ok = await db.ping() if db.pool is not None else False
        storage_ok, free = False, None
        try:
            free = store.free_bytes()
            storage_ok = store.writable() and free >= settings.min_free_bytes and not state["storage_error"]
        except OSError:
            pass
        checks = [
            {"name": "database", "status": "ok" if db_ok else "down",
             "detail": "base de datos accesible" if db_ok else
             (f"migración alterada: {state['migration_error']}" if state["migration_error"] else
              f"base de datos no accesible ({db.last_error})")},
            {"name": "storage", "status": "ok" if storage_ok else "degraded",
             "detail": "almacenamiento disponible" if storage_ok else "almacenamiento no disponible o sin espacio mínimo"},
        ]
        if settings.self_register:
            core_ok = state["core_reachable"]
            checks.append({"name": "core", "status": "ok" if core_ok else "degraded",
                           "detail": "núcleo (M00) accesible" if core_ok else "núcleo (M00) no accesible o aún no consultado"})
        status = "ok" if all(c["status"] == "ok" for c in checks) else "degraded"
        body = {"module_id": MODULE_ID, "version": __version__, "status": status, "checked_at": now_iso(),
                "checks": checks}
        return JSONResponse(body, 200)

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics() -> str:
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
        lines = ["# HELP cdip_m03_http_requests_total HTTP requests handled by M03",
                 "# TYPE cdip_m03_http_requests_total counter"]
        lines += [f'cdip_m03_http_requests_total{{path="{p}",status="{s}"}} {n}' for (p, s), n in sorted(requests.items())]
        gauges = {"ingestion_allowed": int(writes_enabled), "database_up": int(db.pool is not None),
                  "core_reachable": int(state["core_reachable"]), "process_max_rss_bytes": rss,
                  "registered": int(registrar.state["status"] == "registered")}
        try:
            gauges["storage_free_bytes"] = store.free_bytes()
        except OSError:
            pass
        for k, v in gauges.items():
            lines += [f"# TYPE cdip_m03_{k} gauge", f"cdip_m03_{k} {v}"]
        for k, v in {**repo.counters, **{f"uploads_{k}": v for k, v in uploads.counters.items()}}.items():
            lines += [f"# TYPE cdip_m03_{k}_total counter", f"cdip_m03_{k}_total {v}"]
        return "\n".join(lines) + "\n"

    # ------------------------------------------------------------------ read API
    def parse_id(doc_id: str) -> uuid.UUID:
        try:
            return uuid.UUID(doc_id)
        except ValueError as exc:
            raise ApiError(404, "not_found") from exc

    @app.get("/api/v1/config")
    def config() -> dict[str, Any]:
        return {"module_id": MODULE_ID, "version": __version__, "locale": "es-ES",
                "ingestion_allowed": writes_enabled, "writes_require": "usuario autenticado (M14)",
                # CR-0009: no fixed size limit (null); quotas, free space and resources bound every upload
                "max_document_bytes": repo.limits.max_file_bytes, "storage_quota_bytes": repo.limits.storage_quota_bytes,
                "user_quota_bytes": repo.limits.user_quota_bytes, "retention_days": settings.retention_days,
                "upload_chunk_bytes": repo.limits.upload_chunk_bytes, "max_parallel_uploads": repo.limits.max_parallel_uploads,
                "accepted_media_types": [FORMATS[f]["media_type"] for f in repo.limits.enabled_formats],
                "formats": [{"format": f, "media_type": FORMATS[f]["media_type"], "label": FORMATS[f]["label"]}
                            for f in repo.limits.enabled_formats]}

    @app.get("/api/v1/documents")
    async def list_documents(request: Request, limit: int = Query(20, ge=1, le=100), cursor: str | None = None,
                             state_: str | None = Query(None, alias="state", pattern="^(stored|archived|deleted|purged|quarantined)$"),
                             tag: str | None = Query(None, max_length=50)):
        return await repo.list_documents(await reader(request), limit, cursor, state_, tag)

    @app.get("/api/v1/documents/{doc_id}")
    async def get_document(request: Request, doc_id: str):
        return await repo.get_document(await reader(request), parse_id(doc_id))

    @app.get("/api/v1/documents/{doc_id}/versions")
    async def versions(request: Request, doc_id: str):
        return {"items": await repo.versions(await reader(request), parse_id(doc_id))}

    @app.get("/api/v1/documents/{doc_id}/versions/{version}/content")
    async def content(request: Request, doc_id: str, version: int):
        meta, body = await repo.open_content(await reader(request), parse_id(doc_id), version, request.state.cid)

        async def guarded():
            try:
                async for chunk in body:
                    yield chunk
            except IntegrityFailure:
                log.error("integrity failure while streaming %s v%s: transfer aborted", doc_id, version)
                raise
        name, mtype = meta["original_filename"], meta["media_type"]
        ext = FORMAT_BY_MEDIA.get(mtype, "pdf")
        headers = {"Content-Length": str(meta["size_bytes"]), "ETag": f'"sha256:{meta["sha256"]}"',
                   "Content-Disposition": f"attachment; filename=\"documento.{ext}\"; filename*=UTF-8''{quote(name)}",
                   "Content-Security-Policy": CONTENT_CSP, "X-CDIP-SHA256": meta["sha256"]}
        return StreamingResponse(guarded(), media_type=mtype, headers=headers)

    @app.get("/api/v1/documents/{doc_id}/integrity")
    async def integrity(request: Request, doc_id: str, version: int | None = Query(None, ge=1)):
        return await repo.integrity_report(await reader(request), parse_id(doc_id), version, request.state.cid)

    @app.get("/api/v1/events")
    async def events(request: Request, after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
        return await repo.events(await reader(request), after, limit)

    @app.get("/api/v1/stats")
    async def stats(request: Request):
        await reader(request)
        return await repo.stats(writes_enabled)

    @app.get("/api/v1/consistency")
    async def consistency(request: Request):
        await reader(request)
        return await repo.consistency()

    # ------------------------------------------------------------------ write API (gated, fail-closed)
    def sha_header(request: Request) -> str | None:
        v = request.headers.get("x-content-sha256")
        return v.lower() if v else None

    def length_header(request: Request) -> int | None:
        v = request.headers.get("content-length")
        try:
            return int(v) if v is not None else None
        except ValueError as exc:
            raise ApiError(400, "invalid_request") from exc

    @app.post("/api/v1/documents", status_code=201)
    async def upload(request: Request):
        subject = await writer(request)
        meta = parse_metadata_header(request.headers.get("x-cdip-metadata"))
        doc, reused = await repo.ingest(subject, meta, request.stream(), length_header(request), sha_header(request),
                                        request.state.cid)
        return JSONResponse(doc, 201, headers={"X-CDIP-Content-Reused": str(reused).lower()})

    @app.post("/api/v1/documents/{doc_id}/versions", status_code=201)
    async def new_version(request: Request, doc_id: str, filename: str | None = Query(None, max_length=255)):
        subject = await writer(request)
        vm = parse_version_header(request.headers.get("x-cdip-version-metadata"))
        doc, reused = await repo.ingest(subject, None, request.stream(), length_header(request), sha_header(request),
                                        request.state.cid, document_id=parse_id(doc_id), original_filename=filename,
                                        version_meta=vm)
        return JSONResponse(doc, 201, headers={"X-CDIP-Content-Reused": str(reused).lower()})

    # ------------------------------------------------------------------ resumable uploads (CR-0009)
    def parse_upload(upload_id: str) -> uuid.UUID:
        try:
            return uuid.UUID(upload_id)
        except ValueError as exc:
            raise ApiError(404, "not_found") from exc

    @app.post("/api/v1/uploads", status_code=201)
    async def upload_create(request: Request):
        subject = await writer(request)
        raw = await request.body()
        if len(raw) > 16384:
            raise ApiError(413, "invalid_request")
        try:
            body = UploadCreate.model_validate_json(raw or b"{}")
        except ValidationError as exc:
            raise ApiError(422, "invalid_metadata") from exc
        return JSONResponse(await uploads.create(subject, body, request.state.cid), 201)

    @app.get("/api/v1/uploads")
    async def upload_list(request: Request):
        return {"items": await uploads.list(await writer(request))}

    @app.get("/api/v1/uploads/{upload_id}")
    async def upload_get(request: Request, upload_id: str):
        return await uploads.get(await writer(request), parse_upload(upload_id))

    @app.put("/api/v1/uploads/{upload_id}")
    async def upload_append(request: Request, upload_id: str):
        subject = await writer(request)
        try:
            offset = int(request.headers.get("upload-offset", ""))
        except ValueError as exc:
            raise ApiError(400, "invalid_request", "cabecera Upload-Offset obligatoria") from exc
        if offset < 0:
            raise ApiError(400, "invalid_request")
        out = await uploads.append(subject, parse_upload(upload_id), offset, length_header(request), request.stream())
        return JSONResponse(out, 200, headers={"Upload-Offset": str(out["received_bytes"])})

    @app.post("/api/v1/uploads/{upload_id}/complete", status_code=201)
    async def upload_complete(request: Request, upload_id: str):
        subject = await writer(request)
        doc, reused = await uploads.complete(subject, parse_upload(upload_id), request.state.cid)
        return JSONResponse(doc, 201, headers={"X-CDIP-Content-Reused": str(reused).lower()})

    @app.delete("/api/v1/uploads/{upload_id}")
    async def upload_cancel(request: Request, upload_id: str):
        subject = await writer(request)
        return await uploads.cancel(subject, parse_upload(upload_id), request.state.cid)

    # ------------------------------------------------------------------ storage settings (ADMINISTRADOR, CR-0009)
    @app.get("/api/v1/admin/storage-settings")
    async def storage_settings(request: Request):
        await admin(request)
        return repo.settings_view()

    @app.put("/api/v1/admin/storage-settings")
    async def storage_settings_update(request: Request):
        actor = await admin(request)
        raw = await request.body()
        if len(raw) > 16384:
            raise ApiError(413, "invalid_request")
        try:
            data = json.loads(raw or b"{}")
        except ValueError as exc:
            raise ApiError(422, "invalid_settings") from exc
        if not isinstance(data, dict):
            raise ApiError(422, "invalid_settings")
        for k in ("revision", "updated_by", "updated_at", "formats"):  # read-only fields of the GET view
            data.pop(k, None)
        return await repo.update_limits(actor, data, request.state.cid)

    @app.post("/api/v1/documents/{doc_id}/versions/{version}/restore", status_code=201)
    async def restore(request: Request, doc_id: str, version: int):
        subject = await writer(request)
        doc, _ = await repo.restore_version(subject, parse_id(doc_id), version, request.state.cid)
        return JSONResponse(doc, 201)

    @app.patch("/api/v1/documents/{doc_id}")
    async def patch(request: Request, doc_id: str):
        subject = await writer(request)
        raw = await request.body()
        if len(raw) > 16384:
            raise ApiError(413, "invalid_request")
        try:
            change = MetadataPatch.model_validate_json(raw or b"{}")
        except ValidationError as exc:
            raise ApiError(422, "invalid_metadata") from exc
        return await repo.patch(subject, parse_id(doc_id), change, request.state.cid)

    @app.post("/api/v1/documents/{doc_id}/{action}")
    async def action(request: Request, doc_id: str, action: str):
        if action not in WRITE_ACTIONS:
            raise ApiError(404, "not_found")
        return await repo.transition(await writer(request), parse_id(doc_id), action, request.state.cid)

    @app.delete("/api/v1/documents/{doc_id}")
    async def delete(request: Request, doc_id: str):
        return await repo.transition(await writer(request), parse_id(doc_id), "delete", request.state.cid)

    return app
