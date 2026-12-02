"""M00 Core HTTP API (FastAPI)."""

from __future__ import annotations

import hmac
import json
import logging
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import ValidationError

from . import MODULE_ID, __version__
from .config import CoreSettings
from .contracts import ContractError, ContractRegistry
from .discovery import DiscoveryReport, bootstrap_core_contracts, discover
from .health import HealthAggregator, HttpProbe, Probe
from .ids import HEADER_CORRELATION, HEADER_EXECUTION, bind, context_from_headers, current, unbind
from .integration import safety_status
from .lifecycle import InvalidTransition, ModuleState
from .manifest import ModuleCatalog, ModuleManifest
from .metrics import Metrics
from .registry import CORE_ID, ModuleRegistry, RegistrationError

log = logging.getLogger("cdip.core")
MAX_BODY_BYTES = 262144


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ctx = current()
        payload = {"ts": self.formatTime(record), "level": record.levelname, "logger": record.name,
                   "msg": record.getMessage(), "module": MODULE_ID}
        if ctx:
            payload.update(correlation_id=ctx.correlation_id, execution_id=ctx.execution_id)
        return json.dumps(payload)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger("cdip")
    root.handlers[:] = [handler]
    root.setLevel(level)
    root.propagate = False


class CoreState:
    def __init__(self, settings: CoreSettings, probe: Probe | None):
        self.settings = settings
        self.metrics = Metrics()
        self.contracts = ContractRegistry()
        self.bootstrap_errors = bootstrap_core_contracts(settings.core_dir, self.contracts)
        self.catalog = ModuleCatalog.load(settings.catalog_file)
        self.registry = ModuleRegistry(self.catalog, self.contracts)
        self._http_probe = None if probe else HttpProbe(settings, self.contracts)
        self.health = HealthAggregator(self.registry, settings, probe or self._http_probe)
        self.discovery = DiscoveryReport()
        self.ready = False

    def start(self) -> None:
        self.discovery = discover(self.settings.modules_dir, self.registry, self.settings.max_manifest_bytes)
        core = self.registry.get(CORE_ID)
        if core is None:
            log.error("core manifest was not registered; core stays not-ready")
            return
        for target in (ModuleState.STARTING, ModuleState.RUNNING):
            self.registry.transition(CORE_ID, target, "core bootstrap")
        self.ready = not self.bootstrap_errors
        log.info("core started: %d module(s) registered, %d quarantined, %d contract(s)",
                 len(self.registry.list()), len(self.discovery.quarantined), len(self.contracts))

    async def stop(self) -> None:
        core = self.registry.get(CORE_ID)
        if core and core.state in (ModuleState.RUNNING, ModuleState.DEGRADED):
            self.registry.transition(CORE_ID, ModuleState.STOPPING, "shutdown")
            self.registry.transition(CORE_ID, ModuleState.STOPPED, "shutdown")
        if self._http_probe:
            await self._http_probe.aclose()


def create_app(settings: CoreSettings | None = None, probe: Probe | None = None) -> FastAPI:
    settings = settings or CoreSettings.from_env()
    configure_logging(settings.log_level)
    state = CoreState(settings, probe)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        state.start()
        yield
        await state.stop()

    app = FastAPI(title="CDIP M00 Core", version=__version__, lifespan=lifespan,
                  docs_url="/docs" if settings.environment != "prod" else None, redoc_url=None)
    app.state.core = state

    # ------------------------------------------------------------------ middleware
    @app.middleware("http")
    async def correlation(request: Request, call_next):
        ctx = context_from_headers(request.headers, MODULE_ID)
        token = bind(ctx)
        start = time.perf_counter()
        try:
            length = int(request.headers.get("content-length") or 0)
            if length > MAX_BODY_BYTES:
                response = JSONResponse({"error": "payload too large", "correlation_id": ctx.correlation_id}, 413)
            else:
                response = await call_next(request)
        except Exception:  # never leak internals; the error is logged with correlation ids
            log.exception("unhandled error on %s %s", request.method, request.url.path)
            response = JSONResponse({"error": "internal error", "correlation_id": ctx.correlation_id}, 500)
        finally:
            unbind(token)
        route = request.scope.get("route")
        path = getattr(route, "path", "unmatched")
        state.metrics.inc("cdip_core_http_requests_total", "HTTP requests handled by the Core",
                          method=request.method, path=path, status=str(response.status_code))
        state.metrics.inc("cdip_core_http_request_seconds_sum", "Cumulative request latency",
                          time.perf_counter() - start, path=path)
        response.headers[HEADER_CORRELATION] = ctx.correlation_id
        response.headers[HEADER_EXECUTION] = ctx.execution_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    def require_token(request: Request) -> None:
        if not settings.registration_enabled:
            raise HTTPException(403, "write operations are disabled: no registration token configured")
        header = request.headers.get("authorization", "")
        supplied = header[7:] if header.lower().startswith("bearer ") else ""
        expected = settings.registration_token.get_secret_value()  # type: ignore[union-attr]
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            raise HTTPException(401, "invalid or missing bearer token")

    def corr() -> str:
        ctx = current()
        return ctx.correlation_id if ctx else ""

    # ------------------------------------------------------------------ health / metrics
    @app.get("/health/live", tags=["health"])
    def live() -> dict[str, Any]:
        return {"module_id": MODULE_ID, "status": "ok"}

    @app.get("/health/ready", tags=["health"])
    def ready():
        core = state.registry.get(CORE_ID)
        ok = state.ready and core is not None and core.state is ModuleState.RUNNING
        body = {"module_id": MODULE_ID, "version": __version__, "status": "ok" if ok else "down",
                "checked_at": core.updated_at if core else "1970-01-01T00:00:00Z",
                "checks": [{"name": "contracts", "status": "ok" if not state.bootstrap_errors else "down"},
                           {"name": "catalog", "status": "ok"},
                           {"name": "lifecycle", "status": "ok" if ok else "down", "detail": core.state.value if core else "absent"}]}
        return JSONResponse(body, 200 if ok else 503)

    @app.get("/metrics", tags=["health"], response_class=PlainTextResponse)
    def metrics() -> str:
        m = state.metrics
        m.clear_gauge("cdip_core_module_state")
        for record in state.registry.list():
            m.set("cdip_core_module_state", "Lifecycle state per registered module (1 = current)", 1,
                  module=record.manifest.id, state=record.state.value)
        m.set("cdip_core_modules_registered", "Registered modules", len(state.registry.list()))
        m.set("cdip_core_modules_quarantined", "Modules quarantined by discovery", len(state.discovery.quarantined))
        m.set("cdip_core_contracts_registered", "Registered contracts", len(state.contracts))
        m.set("cdip_core_ready", "Core readiness", 1 if state.ready else 0)
        return m.render()

    @app.get("/api/v1/health/aggregate", tags=["health"])
    async def aggregate(force: bool = False) -> dict[str, Any]:
        report = await state.health.aggregate(current(), force=force)
        for mod in report["modules"]:
            state.metrics.set("cdip_core_module_health", "Last aggregated health per module (1 = current)", 1,
                              module=mod["module_id"], status=mod["status"])
        return report

    # ------------------------------------------------------------------ catalog / registry
    @app.get("/api/v1/catalog", tags=["registry"])
    def catalog() -> dict[str, Any]:
        registered = {r.manifest.id for r in state.registry.list()}
        return {"catalog_version": state.catalog.catalog_version,
                "modules": [{**e.model_dump(), "registered": e.id in registered} for e in state.catalog.modules]}

    @app.get("/api/v1/modules", tags=["registry"])
    def modules() -> dict[str, Any]:
        return {"modules": [r.summary() for r in state.registry.list()]}

    @app.get("/api/v1/modules/{module_id}", tags=["registry"])
    def module(module_id: str) -> dict[str, Any]:
        record = state.registry.get(module_id)
        if record is None:
            raise HTTPException(404, f"module {module_id} is not registered")
        return {**record.summary(), "manifest": record.manifest.model_dump(), "history": record.history}

    @app.get("/api/v1/discovery", tags=["registry"])
    def discovery_report() -> dict[str, Any]:
        return {**state.discovery.as_dict(), "contract_bootstrap_errors": state.bootstrap_errors}

    @app.post("/api/v1/modules/register", tags=["registry"], status_code=201)
    def register(request: Request, manifest: dict[str, Any] = Body(...)) -> dict[str, Any]:
        require_token(request)
        errors = state.contracts.validate("core.module-manifest", "^1.0", manifest)
        if errors:
            raise HTTPException(422, {"contract": "core.module-manifest@1.0.0", "errors": errors})
        try:
            record = state.registry.register(ModuleManifest.model_validate(manifest), source="self-registration")
        except (RegistrationError, ValidationError) as exc:
            raise HTTPException(409, str(exc)[:1000]) from exc
        log.info("module %s self-registered", record.manifest.id)
        return record.summary()

    @app.post("/api/v1/modules/{module_id}/lifecycle", tags=["registry"])
    def lifecycle(module_id: str, request: Request, command: dict[str, Any] = Body(...)) -> dict[str, Any]:
        require_token(request)
        errors = state.contracts.validate("core.lifecycle-command", "^1.0", {**command, "module_id": module_id})
        if errors:
            raise HTTPException(422, {"contract": "core.lifecycle-command@1.0.0", "errors": errors})
        if module_id == CORE_ID:
            raise HTTPException(409, "the Core lifecycle is managed by the process itself")
        if state.registry.get(module_id) is None:
            raise HTTPException(404, f"module {module_id} is not registered")
        try:
            record = state.registry.transition(module_id, ModuleState(command["target_state"]), command["reason"])
        except InvalidTransition as exc:
            raise HTTPException(409, str(exc)) from exc
        return record.summary()

    @app.delete("/api/v1/modules/{module_id}", tags=["registry"], status_code=204)
    def unregister(module_id: str, request: Request) -> None:
        require_token(request)
        try:
            state.registry.unregister(module_id)
        except RegistrationError as exc:
            raise HTTPException(409, str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(404, f"module {module_id} is not registered") from exc

    # ------------------------------------------------------------------ contracts
    @app.get("/api/v1/contracts", tags=["contracts"])
    def contracts() -> dict[str, Any]:
        return {"contracts": [c.summary() for c in state.contracts.list()]}

    @app.get("/api/v1/contracts/{name}/{version}", tags=["contracts"])
    def contract(name: str, version: str) -> dict[str, Any]:
        found = state.contracts.get(name, version)
        if found is None:
            raise HTTPException(404, f"contract {name}@{version} not found")
        return found.schema

    @app.post("/api/v1/contracts/{name}/{version}/validate", tags=["contracts"])
    def validate(name: str, version: str, payload: Any = Body(...)) -> dict[str, Any]:
        try:
            errors = state.contracts.validate(name, version, payload)
        except ContractError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"contract": f"{name}@{version}", "valid": not errors, "errors": errors, "correlation_id": corr()}

    @app.post("/api/v1/contracts", tags=["contracts"], status_code=201)
    def publish_contract(request: Request, schema: dict[str, Any] = Body(...)) -> dict[str, Any]:
        require_token(request)
        owner = (schema.get("x-cdip-contract") or {}).get("owner")
        record = state.registry.get(owner) if isinstance(owner, str) else None
        if record is None or owner == CORE_ID:
            raise HTTPException(403, "contracts can only be published by a registered non-core module")
        try:
            published = state.contracts.register(schema, owner=owner)
        except ContractError as exc:
            raise HTTPException(409, str(exc)) from exc
        state.registry.refresh_issues()
        return published.summary()

    # ------------------------------------------------------------------ integration
    @app.get("/api/v1/integration/safety", tags=["integration"])
    def safety() -> dict[str, Any]:
        return safety_status(state.registry, state.contracts)

    @app.get("/api/v1/config", tags=["integration"])
    def config() -> dict[str, Any]:
        return {k: v for k, v in settings.safe_dump().items() if k not in ("modules_dir", "catalog_file", "core_dir")}

    return app
