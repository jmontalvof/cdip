"""Builds the dashboard.overview@2.0.0 snapshot from M00 data only (CR-0007: one node per catalog module).

Honesty rules (enforced here and by the contract):
  * modules that are 'planned' in M00's catalog are NOT_IMPLEMENTED, never healthy;
  * indicators without an authorised source have value=None (NOT_IMPLEMENTED / UNAVAILABLE);
  * when M00 is unreachable nothing is guessed: M00 is ERROR and every other module UNKNOWN.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from . import MODULE_ID, PLATFORM_ACRONYM, PLATFORM_NAME
from .config import REFRESH_MAX_S, REFRESH_MIN_S, DashboardSettings
from .core_client import CoreClient, CoreUnavailable
from .events import EventLog
from .i18n_es import label, m00_text, module_ref
from .resources import CgroupReader

# CR-0007: the catalog has 8 modules; used only until the first catalog from M00 is received.
CATALOG_FALLBACK = ["M00", "M01", "M02", "M03", "M04", "M05", "M07", "M14"]
PROCESSING_STATES = {"discovered", "registered", "starting", "stopping"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def visual_status(catalog_status: str, registered: bool, state: str | None, health: str | None,
                  core_reachable: bool, is_core: bool = False) -> tuple[str, str]:
    """Map M00 facts to the 5 visual states (+UNKNOWN when M00 is unreachable). Returns (status, detail)."""
    if not core_reachable:
        return ("ERROR", "el núcleo no responde") if is_core else ("UNKNOWN", "sin datos: el núcleo no está disponible")
    if catalog_status == "planned":
        return "NOT_IMPLEMENTED", "pendiente de implementación"
    if not registered:
        return "DEGRADED", "implementado en el catálogo pero no registrado en el núcleo"
    if state == "failed" or health == "down":
        return "ERROR", _state_detail(state, health)
    if state in ("degraded", "stopped") or health in ("degraded", "unknown"):
        return "DEGRADED", _state_detail(state, health)
    if state in PROCESSING_STATES or health == "inactive":
        return "PROCESSING", f"ciclo de vida: {label('lifecycle', state)}"
    if state == "running" and (health == "ok" or (is_core and health is None)):
        return "HEALTHY", "operativo"
    return "DEGRADED", _state_detail(state, health)


def _state_detail(state: str | None, health: str | None) -> str:
    return f"ciclo de vida: {label('lifecycle', state)} · salud: {label('health', health)}"


def load_indicator_catalog(module_dir: Path) -> list[dict[str, str]]:
    data = yaml.safe_load((module_dir / "config" / "indicators.yaml").read_text(encoding="utf-8"))
    return list(data["indicators"])


class OverviewBuilder:
    def __init__(self, settings: DashboardSettings, client: CoreClient, events: EventLog,
                 registration_status: "callable", cgroup: CgroupReader | None = None, metrics=None):
        self.settings = settings
        self.client = client
        self.events = events
        self.registration_status = registration_status
        self.cgroup = cgroup
        self.indicator_catalog = load_indicator_catalog(settings.module_dir)
        self._cache: tuple[float, dict[str, Any]] | None = None
        self._lock = asyncio.Lock()
        self._last_visual: dict[str, str] = {}
        self._last_reachable: bool | None = None
        self._seen_history: set[tuple[str, str, str]] = set()
        self.core_reachable = False
        self.metrics = metrics  # MetricsCollector (phase H): real module stats and host figures
        self._fail_streak = 0
        self._last_data: dict[str, Any] | None = None

    async def build(self, correlation_id: str) -> dict[str, Any]:
        async with self._lock:
            if self._cache and time.monotonic() - self._cache[0] < self.settings.cache_ttl_s:
                return {**self._cache[1], "correlation_id": correlation_id}
            overview = await self._build(correlation_id)
            self._cache = (time.monotonic(), overview)
            return overview

    async def _fetch(self, cid: str) -> dict[str, Any]:
        catalog, modules, aggregate, safety, contracts = await asyncio.gather(
            self.client.get("/api/v1/catalog", cid), self.client.get("/api/v1/modules", cid),
            self.client.get("/api/v1/health/aggregate", cid), self.client.get("/api/v1/integration/safety", cid),
            self.client.get("/api/v1/contracts", cid))
        histories = {}
        for m in modules["modules"]:
            detail = await self.client.get(f"/api/v1/modules/{m['id']}", cid)
            histories[m["id"]] = (detail or {}).get("history", [])
        return {"catalog": catalog["modules"], "modules": {m["id"]: m for m in modules["modules"]},
                "aggregate": aggregate, "safety": safety, "contracts": contracts["contracts"], "histories": histories}

    async def _build(self, cid: str) -> dict[str, Any]:
        error = None
        try:
            data = await self._fetch(cid)
            reachable = True
            self._fail_streak = 0
            self._last_data = data
        except (CoreUnavailable, KeyError, TypeError) as exc:
            data, reachable = None, False
            error = f"{type(exc).__name__}: {exc}"[:300]
            self._fail_streak += 1
            # CR-0005 (hysteresis): one isolated failure is a warning, not an outage. The core is declared unreachable
            # only after 2 consecutive failures; meanwhile the last real snapshot is kept (and flagged in the events).
            if self._fail_streak < 2 and self._last_data is not None:
                logging.getLogger("cdip.m01").warning("isolated core query failure (1/2, CR-0005): %s", error)
                data, reachable = self._last_data, True
        self._record_reachability(reachable, error)
        self.core_reachable = reachable

        modules = self._modules(data, reachable)
        self._record_transitions(modules)
        if data:
            self._record_history(data["histories"])
        aggregate = data["aggregate"] if data else None
        return {
            "platform": {"name": PLATFORM_NAME, "acronym": PLATFORM_ACRONYM},
            "generated_at": now_iso(),
            "correlation_id": cid,
            "core": {"reachable": reachable,
                     "status": (aggregate["core"]["status"] if aggregate else "unreachable"),
                     "latency_ms": self.client.last_latency_ms if reachable else None, "error": error},
            "registration": self.registration_status(),
            "modules": modules,
            "indicators": self._indicators(data, modules),
            "safety": self._safety(data["safety"]) if data else None,
            "services": ({"overall": aggregate["status"], **aggregate["summary"]} if aggregate else None),
            "resources": self._resources(),
            "refresh": {"min_s": REFRESH_MIN_S, "max_s": REFRESH_MAX_S, "default_s": self.settings.refresh_default_s},
        }

    # ------------------------------------------------------------------ modules
    def _modules(self, data: dict[str, Any] | None, reachable: bool) -> list[dict[str, Any]]:
        if data is None:
            catalog = self._last_catalog or []
        else:
            catalog = data["catalog"]
            self._last_catalog = catalog
        health_by_id = {}
        if data:
            health_by_id = {m["module_id"]: m for m in data["aggregate"]["modules"]}
            health_by_id["M00"] = {"status": data["aggregate"]["core"]["status"], "detail": "core"}
        out = []
        ids = [e["id"] for e in catalog] or list(CATALOG_FALLBACK)
        names = {e["id"]: e for e in catalog}
        for mid in ids:
            entry = names.get(mid, {"id": mid, "name": mid, "slug": "", "status": "unknown"})
            reg = data["modules"].get(mid) if data else None
            health = health_by_id.get(mid, {}).get("status") if reg else None
            state = reg["state"] if reg else None
            vs, detail = visual_status(entry.get("status", "unknown"), reg is not None, state, health,
                                       reachable, is_core=(mid == "M00"))
            out.append({"id": mid, "name": entry["name"], "slug": entry.get("slug", ""),
                        "catalog_status": entry.get("status", "unknown"),
                        "registered": reg is not None, "state": state, "health": health,
                        "visual_status": vs, "detail": detail})
        return out

    _last_catalog: list[dict[str, Any]] | None = None

    # ------------------------------------------------------------------ indicators
    def _indicators(self, data: dict[str, Any] | None, modules: list[dict[str, Any]]) -> list[dict[str, Any]]:
        by_id = {m["id"]: m for m in modules}
        out = []
        for ind in self.indicator_catalog:
            item = {"key": ind["key"], "label": ind["label"], "category": ind["category"],
                    "provider_module": ind["provider"], "value": None, "unit": None}
            value, unit, detail, status, source = self._resolve(ind, data, by_id)
            item.update(value=value if status == "AVAILABLE" else None, unit=unit, detail=detail, status=status,
                        source=source)
            out.append(item)
        return out

    def _resolve(self, ind: dict[str, str], data: dict[str, Any] | None, by_id: dict[str, Any]):
        provider = by_id.get(ind["provider"], {})
        src = ind["source"]
        if src in ("stats", "host"):
            return self._real(ind, provider)
        if src == "none":
            if provider.get("catalog_status") == "planned":
                return (None, None, f"{module_ref(ind['provider'])}: no implementado", "NOT_IMPLEMENTED",
                        f"{ind['provider']} (no implementado)")
            return (None, None, f"{module_ref(ind['provider'])}: no publica un contrato de métricas", "UNAVAILABLE",
                    "sin fuente autorizada")
        if src.startswith("self.cgroup"):
            usage = self.cgroup.snapshot() if self.cgroup else None
            if not usage:
                return None, None, "lectura de cgroup no habilitada", "UNAVAILABLE", "cgroup v2 (cdip-m01)"
            if src.endswith("memory"):
                limit = usage.get("memory_limit_bytes")
                detail = f"límite {limit / 1048576:.0f} MiB" if limit else "sin límite"
                return round(usage["memory_bytes"] / 1048576, 1), "MiB", detail, "AVAILABLE", "cgroup v2 (cdip-m01)"
            if usage.get("cpu_percent") is None:
                return None, None, "primera muestra: se necesitan dos lecturas", "UNAVAILABLE", "cgroup v2 (cdip-m01)"
            return usage["cpu_percent"], "%", "uso de CPU del contenedor", "AVAILABLE", "cgroup v2 (cdip-m01)"
        if data is None:
            return None, None, "núcleo no disponible", "UNAVAILABLE", src
        if src == "core.safety.guardrails":
            ns = src.rsplit(".", 1)[1]
            prov = data["safety"]["providers"][ns]
            return (data["safety"]["mode"].upper(), None,
                    f"{module_ref(prov['module_id'])}: {label('lifecycle', prov['state']).lower()} · decisión por defecto: "
                    f"{label('policy_decision', data['safety']['default_policy_decision']).lower()}",
                    "AVAILABLE", "M00 /api/v1/integration/safety")
        if src == "core.health.aggregate":
            agg = data["aggregate"]
            return (agg["status"].upper(), None,
                    f"{agg['summary']['registered']} registrados · {agg['summary']['not_deployed']} no desplegados",
                    "AVAILABLE", "M00 /api/v1/health/aggregate")
        if src == "core.contracts":
            return len(data["contracts"]), None, "contratos versionados en M00", "AVAILABLE", "M00 /api/v1/contracts"
        return None, None, "fuente desconocida", "UNAVAILABLE", src

    def _real(self, ind: dict[str, Any], provider: dict[str, Any]):
        if ind["source"] == "stats" and provider.get("catalog_status") == "planned":
            return (None, None, f"{module_ref(ind['provider'])}: no implementado", "NOT_IMPLEMENTED",
                    f"{ind['provider']} (no implementado)")
        snap = self.metrics.last if self.metrics else None
        if ind["source"] == "host":
            src = "servidor (/proc, statvfs)"
            data = (snap or {}).get("host")
        else:
            src = f"{ind['provider']} /api/v1/stats"
            st = ((snap or {}).get("stats") or {}).get(ind["provider"]) or {}
            if st.get("status") != "ok":
                reason = "sin datos todavía" if snap is None else ("origen no configurado" if st.get("status") == "not_configured"
                                                                   else f"{module_ref(ind['provider'])}: no responde")
                return None, None, reason, "UNAVAILABLE", src
            data = st["data"]
        value: Any = data
        for part in ind["path"].split("."):
            value = value.get(part) if isinstance(value, dict) else None
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return None, None, "dato no publicado por la fuente", "UNAVAILABLE", src
        if "scale" in ind:
            value = round(value * float(ind["scale"]), 2)
        detail = f"actualizado {snap['generated_at'][11:19]} UTC" if snap else ""
        return value, ind.get("unit"), detail, "AVAILABLE", src

    @staticmethod
    def _safety(s: dict[str, Any]) -> dict[str, Any]:
        return {"mode": s["mode"], "agent_execution_allowed": s["agent_execution_allowed"],
                "default_policy_decision": s["default_policy_decision"],
                "retrieved_content_trust": s["retrieved_content_trust"],
                "providers": s["providers"]}

    def _resources(self) -> dict[str, Any]:
        snap = self.cgroup.snapshot() if self.cgroup else None
        m = self.metrics.last if self.metrics else None
        if not m:
            return {"self": snap, "platform": {"status": "UNAVAILABLE", "detail": "métricas de la plataforma aún no recogidas"}}
        return {"self": snap, "platform": {"status": "AVAILABLE", "generated_at": m["generated_at"], "host": m["host"],
                                           "processes": m["processes"]}}

    # ------------------------------------------------------------------ events
    def _record_reachability(self, reachable: bool, error: str | None) -> None:
        if reachable != self._last_reachable:
            if reachable:
                self.events.add("core.reachable", "M00", "info", "El núcleo (M00) vuelve a estar accesible", "M01")
            else:
                self.events.add("core.unreachable", "M00", "error", f"El núcleo (M00) no está accesible: error de comunicación ({error})", "M01")
            self._last_reachable = reachable

    def _record_transitions(self, modules: list[dict[str, Any]]) -> None:
        for m in modules:
            previous = self._last_visual.get(m["id"])
            if previous is not None and previous != m["visual_status"]:
                severity = {"ERROR": "error", "DEGRADED": "warning", "UNKNOWN": "warning"}.get(m["visual_status"], "info")
                self.events.add("module.status_changed", m["id"], severity,
                                f"{module_ref(m['id'])}: {label('visual_status', previous)} → "
                                f"{label('visual_status', m['visual_status'])}", "M01")
            self._last_visual[m["id"]] = m["visual_status"]

    def _record_history(self, histories: dict[str, list[dict[str, str]]]) -> None:
        for mid, history in histories.items():
            for h in history:
                key = (mid, h.get("at", ""), h.get("to", ""))
                if key in self._seen_history:
                    continue
                self._seen_history.add(key)
                self.events.add("module.lifecycle", mid, "info",
                                f"{module_ref(mid)}: {label('lifecycle', h.get('from'))} → {label('lifecycle', h.get('to'))}"
                                f" ({m00_text(h.get('reason', '')[:120])})", "M00",
                                at=h.get("at"))


__all__ = ["OverviewBuilder", "visual_status", "MODULE_ID"]
