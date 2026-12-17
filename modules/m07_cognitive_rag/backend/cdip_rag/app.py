"""M07 HTTP API v1. Internal service (no host port); the end-user portal (M02 backend) calls it with the user's token.

Only end users converse (conversations belong to their M14 subject). Retrieval forwards the same token to M05/M04/M03,
so every document access is checked by the module that owns it. Answers stream as NDJSON events:
accepted → status → sources → token* → done (the 'done' message is the authoritative, filtered text).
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

import httpx
from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from . import MODULE_ID, __version__
from . import providers as P
from .llmconfig import LlmConfigIn, LlmError, LlmManager
from .clients import LLM, ModuleClient, UpstreamUnavailable
from .config import RagSettings
from .core_client import CoreClient, CoreUnavailable
from .db import Database, DatabaseUnavailable, MigrationError
from .iam_client import IdentityUnavailable, Introspector, Principal, Unauthenticated
from .registration import Registrar
from .service import BadRequest, NotFound, RagService

log = logging.getLogger("cdip.rag")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
MODEL_LABELS = {"qwen2.5:7b": "Preciso (Qwen2.5 7B)", "qwen2.5:1.5b": "Rápido (Qwen2.5 1.5B)"}
MESSAGES = {"unauthenticated": "Se requiere iniciar sesión.", "forbidden": "No tienes permisos para esta operación.",
            "identity_unavailable": "El servicio de identidad no está disponible; la operación se ha denegado por seguridad.",
            "not_found": "La conversación no existe o no te pertenece.",
            "model_not_allowed": "Ese modelo no está permitido en esta instalación.",
            "documents_required": "Selecciona al menos un documento para esta tarea.",
            "two_documents_required": "Selecciona al menos dos documentos para compararlos.",
            "document_not_ready": "Algún documento seleccionado no existe, no te pertenece o aún se está procesando.",
            "document_too_large": "Los documentos son demasiado grandes para compararlos línea a línea.",
            "upstream_unavailable": "Un servicio necesario no está disponible en este momento. Inténtalo de nuevo en unos minutos.",
            "database_unavailable": "El motor de consultas no está disponible.",
            "invalid_request": "La solicitud no es válida.", "internal_error": "Error interno del motor de consultas."}


class ApiError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


class NewConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, max_length=120)


class Rename(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)


class Ask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=4000)
    task: Literal["answer", "summary", "extract", "compare", "report"] = "answer"
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    model: str | None = Field(default=None, max_length=64)
    stream: bool = True


class VersionRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: uuid.UUID
    version: int = Field(ge=1)


class DiffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    a: VersionRef
    b: VersionRef


class LlmActivateIn(LlmConfigIn):
    confirm_external: bool = False


class Rewrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=4000)
    instruction: str = Field(min_length=1, max_length=500)
    model: str | None = Field(default=None, max_length=64)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({"ts": self.formatTime(record), "level": record.levelname, "logger": record.name,
                           "msg": record.getMessage(), "module": MODULE_ID})


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def create_app(settings: RagSettings | None = None, *, client: CoreClient | None = None, introspector: Introspector | None = None,
               repository: ModuleClient | None = None, docintel: ModuleClient | None = None, vectors: ModuleClient | None = None,
               llm: LLM | None = None, probe_transport: httpx.AsyncBaseTransport | None = None,
               llm_transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or RagSettings.from_env()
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
        repository = ModuleClient("repository", settings.repository_url, settings.http_timeout_s)
    if docintel is None and settings.docintel_url:
        docintel = ModuleClient("docintel", settings.docintel_url, settings.http_timeout_s)
    if vectors is None and settings.vectors_url:
        vectors = ModuleClient("vectors", settings.vectors_url, settings.http_timeout_s)
    registrar = Registrar(settings, client)
    db = Database(settings)
    manager: LlmManager | None = None
    if llm is None and settings.ollama_url:
        # Provider-independent generation (admin «Motor de IA» in M01); local Ollama is the default and bootstrap.
        manager = LlmManager(settings, db, transport=llm_transport)
        llm = manager
    svc = RagService(settings, db, repository, docintel, vectors, llm)
    upstreams = {"vectors": settings.vectors_url, "docintel": settings.docintel_url, "repository": settings.repository_url}
    state: dict[str, Any] = {"core_reachable": False, "models": set(), "upstreams": {k: None for k in upstreams}}
    requests: dict[tuple[str, str], int] = {}
    started = time.time()
    prober = httpx.AsyncClient(timeout=3, trust_env=False, transport=probe_transport, limits=httpx.Limits(keepalive_expiry=2.0))

    async def load_llm_forever():
        while manager is not None and not manager.loaded:
            try:
                await manager.load()
            except Exception as exc:  # database not ready yet: the bootstrap (local Ollama) keeps serving
                log.info("LLM configuration not loaded yet: %s", type(exc).__name__)
            if not manager.loaded:
                await asyncio.sleep(max(1.0, settings.db_retry_interval_s))

    async def probe_forever():
        while True:
            gen = svc.gen
            if manager is not None and manager.cfg["provider"] != "ollama":
                # external providers are not probed periodically (cost, privacy): validated at activation
                state["models"] = set(svc.models) if (manager.cfg.get("test_result") or {}).get("status") == "ok" else set()
            else:
                state["models"] = set(await gen.models() or []) if gen else set()
            for name, url in upstreams.items():
                if url:
                    try:
                        state["upstreams"][name] = (await prober.get(url + "/health/live")).status_code == 200
                    except httpx.HTTPError:
                        state["upstreams"][name] = False
            await asyncio.sleep(settings.probe_interval_s)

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
        log.info("cdip-m07 %s started (default model %s)", __version__, settings.default_model)
        tasks = [asyncio.create_task(db.run_forever())]
        if manager is not None:
            tasks.append(asyncio.create_task(load_llm_forever()))
        if settings.probe_interval_s > 0:
            tasks.append(asyncio.create_task(probe_forever()))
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
        await prober.aclose()
        for c in (introspector, repository, docintel, vectors, svc.gen):
            if c is not None:
                await c.aclose()

    app = FastAPI(title="CDIP M07 RAG Engine", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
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

    @app.exception_handler(NotFound)
    async def _nf(request: Request, e: NotFound):
        return err(request, 404, "not_found")

    @app.exception_handler(BadRequest)
    async def _bad(request: Request, e: BadRequest):
        return err(request, 409 if e.code == "document_not_ready" else 400, e.code)

    @app.exception_handler(UpstreamUnavailable)
    async def _up(request: Request, e: UpstreamUnavailable):
        return err(request, 503, "upstream_unavailable")

    @app.exception_handler(DatabaseUnavailable)
    async def _db(request: Request, e: DatabaseUnavailable):
        return err(request, 503, "database_unavailable")

    @app.exception_handler(RequestValidationError)
    async def _val(request: Request, e):
        return err(request, 422, "invalid_request")

    async def principal(request: Request) -> tuple[Principal, str]:
        if introspector is None:
            raise ApiError(503, "identity_unavailable")
        h = request.headers.get("authorization", "")
        tok = h[7:].strip() if h.lower().startswith("bearer ") else None
        try:
            return await introspector.principal(tok), tok or ""
        except Unauthenticated:
            raise ApiError(401, "unauthenticated")
        except IdentityUnavailable:
            raise ApiError(503, "identity_unavailable")

    async def user(request: Request) -> tuple[Principal, str]:
        p, tok = await principal(request)
        if p.is_service:
            raise ApiError(403, "forbidden")  # conversations always belong to an end user
        return p, tok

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
        missing = [m for m in svc.models if m not in state["models"]]

        def chk(name, ok, yes, no):
            return {"name": name, "status": "ok" if ok else ("down" if name == "database" else "degraded"), "detail": yes if ok else no}
        checks = [chk("database", db_ok, "base de datos accesible", f"base de datos no accesible ({db.last_error})"),
                  chk("llm", not missing, f"modelos disponibles ({provider_label()})", f"modelos no disponibles: {', '.join(missing)}"),
                  chk("guardrails", True, "controles deterministas activos", ""),
                  chk("identity", introspector is not None, "identidad configurada", "sin servicio de identidad")]
        names = {"vectors": "motor vectorial", "docintel": "inteligencia documental", "repository": "repositorio documental"}
        for k, ok in state["upstreams"].items():
            if upstreams[k]:
                checks.append(chk(k, ok, f"{names[k]} accesible", f"{names[k]} no accesible o aún no comprobado"))
        if settings.self_register:
            checks.append(chk("core", state["core_reachable"], "núcleo (M00) accesible", "núcleo (M00) no accesible"))
        status = "ok" if all(c["status"] == "ok" for c in checks) else "degraded"
        return {"module_id": MODULE_ID, "version": __version__, "status": status, "checked_at": now_iso(), "checks": checks}

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics():
        lines = ["# TYPE cdip_m07_http_requests_total counter"]
        lines += [f'cdip_m07_http_requests_total{{path="{p}",status="{s}"}} {n}' for (p, s), n in sorted(requests.items())]
        for k, v in svc.counters.items():
            lines += [f"# TYPE cdip_m07_{k}_total counter", f"cdip_m07_{k}_total {v}"]
        lines += ["# TYPE cdip_m07_uptime_seconds gauge", f"cdip_m07_uptime_seconds {int(time.time() - started)}"]
        lines += ["# TYPE cdip_m07_process_max_rss_bytes gauge",
                  f"cdip_m07_process_max_rss_bytes {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024}"]  # CR-0007 H
        return "\n".join(lines) + "\n"

    # ---------------------------------------------------------------- API
    def provider_label() -> str:
        return P.PROVIDERS[manager.cfg["provider"]]["label"] if manager is not None else "Ollama (local)"

    @app.get("/api/v1/models")
    async def models(request: Request):
        await principal(request)
        if manager is None:
            return {"default": settings.default_model,
                    "items": [{"name": m, "label": MODEL_LABELS.get(m, m), "available": m in state["models"]} for m in settings.models]}
        items = []
        for m in manager.models:
            role = "Preciso" if m == manager.precise else "Rápido"
            if manager.fast == manager.precise:
                role = "Preciso y rápido"
            items.append({"name": m, "label": f"{role} ({m})", "available": m in state["models"]})
        return {"default": manager.precise, "items": items}

    # ---------------------------------------------------------------- LLM provider administration (M01 «Motor de IA»)
    async def admin(request: Request) -> str:
        p, _ = await principal(request)
        if p.is_service or p.role != "ADMINISTRADOR":
            raise ApiError(403, "forbidden")
        return f"{p.username} ({p.subject})" if p.username else p.subject  # readable author, unique subject kept

    def mgr() -> LlmManager:
        if manager is None:
            raise ApiError(503, "upstream_unavailable")
        return manager

    def llm_error(request: Request, e: LlmError) -> JSONResponse:
        return JSONResponse({"error": {"code": e.code, "message": e.message, "correlation_id": request.state.cid}}, e.status)

    @app.exception_handler(LlmError)
    async def _llm(request: Request, e: LlmError):
        return llm_error(request, e)

    @app.get("/api/v1/llm/config")
    async def llm_config(request: Request):
        await admin(request)
        m = mgr()
        return {"active": m.public(), "vault_available": m.vault.available, "embeddings": {
                    "managed_by": "M05", "note": "El modelo de embeddings no forma parte de esta configuración: cambiar el LLM no reindexa."},
                "providers": [{"id": k, "label": v["label"], "default_endpoint": v["endpoint"], "credentials": v["credentials"],
                               "extra": v["extra"], "can_list_models": v["list"], "external": k != "ollama"} for k, v in P.PROVIDERS.items()]}

    @app.get("/api/v1/llm/history")
    async def llm_history(request: Request, limit: int = Query(20, ge=1, le=100)):
        await admin(request)
        return await mgr().history(limit)

    @app.post("/api/v1/llm/models")
    async def llm_models(request: Request, body: LlmConfigIn):
        await admin(request)
        return await mgr().list_models(body)

    @app.post("/api/v1/llm/test")
    async def llm_test(request: Request, body: LlmConfigIn):
        actor = await admin(request)
        return await mgr().test(body, actor, request.state.cid)

    @app.post("/api/v1/llm/activate")
    async def llm_activate(request: Request, body: LlmActivateIn):
        actor = await admin(request)
        cfg = LlmConfigIn(**body.model_dump(exclude={"confirm_external"}))
        return await mgr().activate(cfg, actor, body.confirm_external, request.state.cid)

    @app.post("/api/v1/llm/rollback")
    async def llm_rollback(request: Request):
        actor = await admin(request)
        return await mgr().rollback(actor, request.state.cid)

    @app.post("/api/v1/conversations", status_code=201)
    async def create(request: Request, body: NewConversation):
        p, _ = await user(request)
        return await svc.create_conversation(p.subject, body.title)

    @app.get("/api/v1/conversations")
    async def listing(request: Request, limit: int = Query(50, ge=1, le=200)):
        p, _ = await user(request)
        return {"items": await svc.conversations(p.subject, limit)}

    @app.get("/api/v1/conversations/{cid}")
    async def get_conv(request: Request, cid: str):
        p, _ = await user(request)
        return await svc.conversation(p.subject, uid(cid))

    @app.patch("/api/v1/conversations/{cid}")
    async def rename(request: Request, cid: str, body: Rename):
        p, _ = await user(request)
        return await svc.rename(p.subject, uid(cid), body.title)

    @app.delete("/api/v1/conversations/{cid}", status_code=204)
    async def delete(request: Request, cid: str):
        p, _ = await user(request)
        await svc.delete(p.subject, uid(cid))

    @app.post("/api/v1/conversations/{cid}/messages")
    async def ask(request: Request, cid: str, body: Ask):
        p, tok = await user(request)
        conv_id = uid(cid)
        await svc.conversation(p.subject, conv_id)  # 404 before streaming starts
        gen = svc.ask(p.subject, tok, conv_id, body.content, body.task, [str(d) for d in body.document_ids], body.model)
        if not body.stream:
            last = None
            async for ev in gen:
                last = ev
            return last["message"]
        first = await gen.__anext__()  # BadRequest (model/documents) is raised here, before the 200 is sent

        async def ndjson():
            yield json.dumps(first, ensure_ascii=False) + "\n"
            try:
                async for ev in gen:
                    yield json.dumps(ev, ensure_ascii=False) + "\n"
            except Exception:
                log.exception("streaming error")
                yield json.dumps({"type": "error", "message": MESSAGES["internal_error"]}, ensure_ascii=False) + "\n"
        return StreamingResponse(ndjson(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})

    @app.post("/api/v1/compare/diff")
    async def diff(request: Request, body: DiffRequest):
        _, tok = await user(request)
        return await svc.diff(tok, {"document_id": str(body.a.document_id), "version": body.a.version},
                              {"document_id": str(body.b.document_id), "version": body.b.version})

    @app.post("/api/v1/assist/rewrite")
    async def rewrite(request: Request, body: Rewrite):
        p, _ = await user(request)
        return await svc.rewrite(p.subject, body.text, body.instruction, body.model)

    @app.get("/api/v1/stats")
    async def stats(request: Request):
        p, _ = await principal(request)
        if not (p.is_service or p.role == "ADMINISTRADOR"):
            raise ApiError(403, "forbidden")
        return await svc.stats()

    return app
