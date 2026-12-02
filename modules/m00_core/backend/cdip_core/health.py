"""Health Aggregation with fault isolation.

* every probe runs concurrently with its own timeout;
* exceptions and timeouts are contained per module and mapped to ``down``;
* a circuit breaker per module stops probing a failing module until its reset timeout;
* probe targets are restricted to CDIP-owned hosts (SSRF guard);
* catalog modules that are not registered are reported as ``not_deployed`` — never as healthy.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

import httpx

from .config import CoreSettings
from .contracts import ContractRegistry
from .ids import ExecutionContext
from .isolation import BreakerState, CircuitBreaker
from .lifecycle import PROBED_STATES, ModuleState
from .registry import CORE_ID, ModuleRecord, ModuleRegistry

ProbeResult = tuple[str, str]  # (status in ok|degraded|down|unknown, detail)
Probe = Callable[[ModuleRecord, "ExecutionContext | None"], Awaitable[ProbeResult]]
MAX_HEALTH_BYTES = 65536


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class ProbeTargetError(ValueError):
    pass


def probe_url(record: ModuleRecord, allowed_hosts: tuple[str, ...]) -> str:
    rt = record.manifest.runtime
    if not rt.base_url:
        raise ProbeTargetError("no base_url declared")
    parts = urlsplit(rt.base_url)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or parts.username or parts.password:
        raise ProbeTargetError("unsupported probe URL")
    if host != rt.service and host not in allowed_hosts:
        raise ProbeTargetError(f"probe host {host!r} is not the module's own CDIP service")
    return rt.base_url.rstrip("/") + rt.readiness_path


class HttpProbe:
    def __init__(self, settings: CoreSettings, contracts: ContractRegistry):
        self._settings = settings
        self._contracts = contracts
        self._client = httpx.AsyncClient(follow_redirects=False, trust_env=False)

    async def __call__(self, record: ModuleRecord, ctx: ExecutionContext | None) -> ProbeResult:
        url = probe_url(record, self._settings.probe_allowed_hosts)
        headers = ctx.outgoing_headers() if ctx else {}
        async with self._client.stream("GET", url, headers=headers, timeout=self._settings.probe_timeout_s) as resp:
            body = b""
            async for chunk in resp.aiter_bytes():
                body += chunk
                if len(body) > MAX_HEALTH_BYTES:
                    return "degraded", "health report too large"
        if resp.status_code not in (200, 503):
            return "down", f"http {resp.status_code}"
        try:
            report = json.loads(body)
        except ValueError:
            return "degraded", "health report is not JSON"
        if self._contracts.validate("core.health-report", "^1.0", report):
            return "degraded", "health report violates core.health-report contract"
        if report.get("module_id") != record.manifest.id:
            return "degraded", "health report module_id mismatch"
        return report["status"], f"http {resp.status_code}"

    async def aclose(self) -> None:
        await self._client.aclose()


class HealthAggregator:
    def __init__(self, registry: ModuleRegistry, settings: CoreSettings, probe: Probe,
                 clock: Callable[[], float] = time.monotonic):
        self.registry = registry
        self.settings = settings
        self.probe = probe
        self._clock = clock
        self._breakers: dict[str, CircuitBreaker] = {}
        self._cache: tuple[float, dict[str, Any]] | None = None
        self._lock = asyncio.Lock()

    def breaker(self, module_id: str) -> CircuitBreaker:
        if module_id not in self._breakers:
            self._breakers[module_id] = CircuitBreaker(self.settings.breaker_failure_threshold,
                                                       self.settings.breaker_reset_s, self._clock)
        return self._breakers[module_id]

    async def check(self, record: ModuleRecord, ctx: ExecutionContext | None = None) -> dict[str, Any]:
        mid = record.manifest.id
        breaker = self.breaker(mid)
        result: dict[str, Any] = {"module_id": mid, "name": record.manifest.name, "state": record.state.value,
                                  "criticality": record.manifest.criticality, "checked_at": _now()}
        if record.state not in PROBED_STATES:
            result.update(status="inactive", detail=f"module state is {record.state.value}", latency_ms=0)
        elif not breaker.allow():
            result.update(status="down", detail="circuit open: probing suspended", latency_ms=0)
        else:
            start = time.perf_counter()
            try:
                status, detail = await asyncio.wait_for(self.probe(record, ctx), timeout=self.settings.probe_timeout_s)
                if status not in ("ok", "degraded", "down"):
                    status, detail = "degraded", "unknown status reported"
            except asyncio.TimeoutError:
                status, detail = "down", f"timeout after {self.settings.probe_timeout_s}s"
            except ProbeTargetError as exc:
                status, detail = "unknown", str(exc)
            except Exception as exc:  # isolation boundary: any probe failure is contained
                status, detail = "down", f"probe error: {type(exc).__name__}"
            result.update(status=status, detail=detail, latency_ms=round((time.perf_counter() - start) * 1000, 2))
            if status == "ok":
                breaker.record_success()
            elif status in ("down", "degraded"):
                breaker.record_failure()
            self.registry.observe_health(mid, status, {k: result[k] for k in ("status", "detail", "checked_at")})
        result["breaker"] = breaker.state.value
        result["consecutive_failures"] = breaker.consecutive_failures
        return result

    def _core_entry(self) -> dict[str, Any]:
        core = self.registry.get(CORE_ID)
        ok = core is not None and core.state in (ModuleState.RUNNING, ModuleState.DEGRADED)
        return {"module_id": CORE_ID, "status": "ok" if ok else "down",
                "state": core.state.value if core else "absent", "checked_at": _now()}

    async def aggregate(self, ctx: ExecutionContext | None = None, force: bool = False) -> dict[str, Any]:
        async with self._lock:
            now = self._clock()
            if not force and self._cache and now - self._cache[0] < self.settings.health_cache_ttl_s:
                return self._cache[1]
            records = [r for r in self.registry.list() if r.manifest.id != CORE_ID]
            gathered = await asyncio.gather(*(self.check(r, ctx) for r in records), return_exceptions=True)
            modules = []
            for record, item in zip(records, gathered):
                if isinstance(item, BaseException):  # defensive: check() already contains failures
                    item = {"module_id": record.manifest.id, "status": "down", "detail": "aggregation error",
                            "state": record.state.value, "breaker": BreakerState.CLOSED.value}
                modules.append(item)
            registered = {r.manifest.id for r in self.registry.list()}
            not_deployed = [{"module_id": e.id, "name": e.name, "catalog_status": e.status, "status": "not_deployed"}
                            for e in self.registry.catalog.modules if e.id not in registered]
            core = self._core_entry()
            active = [m for m in modules if m["status"] != "inactive"]
            if core["status"] != "ok":
                overall = "down"
            elif all(m["status"] == "ok" for m in active):
                overall = "ok"
            else:
                overall = "degraded"
            counts: dict[str, int] = {}
            for m in modules:
                counts[m["status"]] = counts.get(m["status"], 0) + 1
            report = {"status": overall, "checked_at": _now(), "core": core, "modules": modules,
                      "not_deployed": not_deployed,
                      "summary": {"registered": len(registered), "probed": len(active),
                                  "not_deployed": len(not_deployed), "by_status": counts}}
            self._cache = (now, report)
            return report
