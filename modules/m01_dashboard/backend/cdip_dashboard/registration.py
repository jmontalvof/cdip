"""Self-registration of M01 in M00 using only M00's public API v1.

Sequence (M00 only accepts contracts from already-registered modules, so two steps are needed):
  1. POST /api/v1/modules/register with the manifest and provides=[]
  2. POST /api/v1/contracts for each dashboard.* contract (immutable, idempotent)
  3. POST /api/v1/modules/register with the full manifest
  4. POST /api/v1/modules/M01/lifecycle -> starting   (M00 promotes to running after a healthy probe)
If M00 restarts (in-memory registry), the loop detects M01 is missing and registers again.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
from typing import Any

import yaml

from . import MODULE_ID
from .config import DashboardSettings
from .core_client import CoreClient, CoreRejected, CoreUnavailable
from .events import EventLog
from .i18n_es import label, m00_text
from .overview import now_iso

log = logging.getLogger("cdip.dashboard")


def load_manifest(settings: DashboardSettings) -> dict[str, Any]:
    manifest = yaml.safe_load((settings.module_dir / "module.yaml").read_text(encoding="utf-8"))
    manifest["runtime"]["base_url"] = settings.public_base_url
    return manifest


class Registrar:
    def __init__(self, settings: DashboardSettings, client: CoreClient, events: EventLog):
        self.settings = settings
        self.client = client
        self.events = events
        self.state: dict[str, Any] = {"status": "pending" if settings.self_register else "disabled",
                                      "detail": "autorregistro pendiente" if settings.self_register
                                      else "autorregistro deshabilitado (sin token)", "checked_at": None}

    def status(self) -> dict[str, Any]:
        return dict(self.state)

    def _set(self, status: str, detail: str) -> None:
        changed = status != self.state["status"]
        self.state = {"status": status, "detail": detail[:500], "checked_at": now_iso()}
        if changed:
            severity = {"registered": "info", "rejected": "warning", "core_unreachable": "warning"}.get(status, "info")
            self.events.add("dashboard.registration", MODULE_ID, severity, f"Registro del panel en el núcleo: {label('registration', status).lower()} — {detail[:200]}", "M01")

    async def ensure_registered(self) -> None:
        if not self.settings.self_register:
            return
        try:
            existing = await self.client.get(f"/api/v1/modules/{MODULE_ID}")
            manifest = load_manifest(self.settings)
            # Re-register only when M00 holds another version of the manifest (upgrade of M01, CR-0007 phase H).
            if existing is not None and (existing.get("manifest") or {}).get("version") == manifest["version"]:
                self._set("registered", f"ciclo de vida en el núcleo: {label('lifecycle', existing['state']).lower()}")
                return
            minimal = copy.deepcopy(manifest)
            minimal["contracts"]["provides"] = []
            await self.client.post("/api/v1/modules/register", minimal)
            for provided in manifest["contracts"]["provides"]:
                schema = json.loads((self.settings.module_dir / provided["path"]).read_text(encoding="utf-8"))
                await self.client.post("/api/v1/contracts", schema)
            await self.client.post("/api/v1/modules/register", manifest)
            await self.client.post(f"/api/v1/modules/{MODULE_ID}/lifecycle",
                                   {"target_state": "starting", "reason": "cdip-m01 self-registration"})
            self._set("registered", "registrado en el núcleo; ciclo de vida: arrancando")
        except CoreRejected as exc:
            self._set("rejected", f"rechazado por el núcleo: {m00_text(exc.detail)}")
        except CoreUnavailable as exc:
            self._set("core_unreachable", f"error de comunicación ({exc})")

    async def run_forever(self) -> None:
        while True:
            try:
                await self.ensure_registered()
            except Exception:  # never let the background loop die
                log.exception("registration loop error")
            await asyncio.sleep(self.settings.registration_interval_s)
