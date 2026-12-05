"""Real availability of the end-user portal functions (contract assistant.portal-status@1.0.0).

Computed only from M00 data. Provider module IDs come from config/features.yaml and NEVER leave this module:
the response carries feature keys, a status and a generic reason only. Nothing is simulated: a function is
AVAILABLE only when its providers run, security allows it and M02 implements the integration.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from . import PLATFORM_ACRONYM, PLATFORM_NAME
from .config import AssistantSettings
from .core_client import CoreClient, CoreUnavailable

log = logging.getLogger("cdip.assistant")

FEATURE_KEYS = ("new_conversation", "conversation_history", "query", "attach_pdf", "my_documents", "document_library",
                "document_viewer", "processing_progress", "search", "compare_documents", "research", "references",
                "my_reports")
# Document uploads are allowed only to authenticated users (M14 session, enforced by M02 and by the repository).
# Every upload feature also lists M14 as a provider, so without identity they are never available. CR-0007 phase G.
UPLOADS_ALLOWED = True


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def load_features(module_dir: Path) -> list[dict[str, Any]]:
    data = yaml.safe_load((module_dir / "config" / "features.yaml").read_text(encoding="utf-8"))
    features = list(data["features"])
    if tuple(f["key"] for f in features) != FEATURE_KEYS:
        raise ValueError("config/features.yaml must declare exactly the 13 portal features, in order")
    return features


def feature_status(feature: dict[str, Any], operational: set[str], agents_allowed: bool,
                   uploads_allowed: bool = UPLOADS_ALLOWED) -> tuple[str, str | None]:
    """(status, reason) for one feature, given the set of operational module IDs reported by M00."""
    if not set(feature["providers"]) <= operational:
        return "NOT_AVAILABLE", "service_pending"
    if (feature.get("agentic") and not agents_allowed) or (feature.get("uploads") and not uploads_allowed):
        return "NOT_AVAILABLE", "security_restricted"
    if not feature.get("integrated"):
        return "NOT_AVAILABLE", "integration_pending"
    return "AVAILABLE", None


class AvailabilityService:
    def __init__(self, settings: AssistantSettings, client: CoreClient):
        self.settings = settings
        self.client = client
        self.features = load_features(settings.module_dir)
        self.core_reachable = False
        self._fail_streak = 0
        self._last_ok: dict[str, Any] | None = None
        self._cache: tuple[float, dict[str, Any]] | None = None
        self._lock = asyncio.Lock()

    async def status(self, correlation_id: str) -> dict[str, Any]:
        async with self._lock:
            if self._cache and time.monotonic() - self._cache[0] < self.settings.cache_ttl_s:
                return {**self._cache[1], "correlation_id": correlation_id}
            result = await self._compute(correlation_id)
            self._cache = (time.monotonic(), result)
            return result

    async def _compute(self, cid: str) -> dict[str, Any]:
        try:
            modules, aggregate, safety = await asyncio.gather(
                self.client.get("/api/v1/modules", cid), self.client.get("/api/v1/health/aggregate", cid),
                self.client.get("/api/v1/integration/safety", cid))
            health = {m["module_id"]: m["status"] for m in aggregate["modules"]}
            health["M00"] = aggregate["core"]["status"]
            operational = {m["id"] for m in modules["modules"]
                           if m.get("state") == "running" and health.get(m["id"]) == "ok"}
            agents_allowed = bool(safety["agent_execution_allowed"])
            checked = True
        except (CoreUnavailable, KeyError, TypeError) as exc:
            log.warning("availability check failed: %s", type(exc).__name__)
            self._fail_streak += 1
            # CR-0005 (hysteresis): one isolated failure keeps the last real result; two in a row mean unreachable.
            if self._fail_streak < 2 and self._last_ok is not None:
                return {**self._last_ok, "correlation_id": cid}
            operational, agents_allowed, checked = set(), False, False
        self.core_reachable = checked
        if checked:
            self._fail_streak = 0
        features = []
        for f in self.features:
            status, reason = feature_status(f, operational, agents_allowed) if checked \
                else ("UNKNOWN", "platform_unreachable")
            features.append({"key": f["key"], "status": status, "available": status == "AVAILABLE", "reason": reason})
        result = {
            "platform": {"name": PLATFORM_NAME, "acronym": PLATFORM_ACRONYM},
            "generated_at": now_iso(),
            "correlation_id": cid,
            "availability_checked": checked,
            "features": features,
            "summary": {"available": sum(f["available"] for f in features), "total": len(features)},
            "security": {"uploads_allowed": UPLOADS_ALLOWED, "agent_execution_allowed": agents_allowed},
        }
        if checked:
            self._last_ok = result
        return result
