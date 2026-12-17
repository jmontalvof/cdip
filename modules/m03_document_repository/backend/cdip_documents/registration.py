"""Self-registration of M03 in M00, using only M00's public API v1 (no change to M00).

Sequence: minimal manifest (no provides) -> publish documents.* contracts -> full manifest -> lifecycle 'starting'.
M00's health probe then promotes M03 to 'running'. Repeated periodically: M00 keeps its registry in memory.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
from datetime import datetime, timezone
from typing import Any

import yaml

from . import MODULE_ID
from .config import DocumentsSettings
from .core_client import CoreClient, CoreRejected, CoreUnavailable

log = logging.getLogger("cdip.documents")


def load_manifest(settings: DocumentsSettings) -> dict[str, Any]:
    manifest = yaml.safe_load((settings.module_dir / "module.yaml").read_text(encoding="utf-8"))
    manifest["runtime"]["base_url"] = settings.public_base_url
    return manifest


class Registrar:
    def __init__(self, settings: DocumentsSettings, client: CoreClient):
        self.settings = settings
        self.client = client
        self.state: dict[str, Any] = {"status": "pending" if settings.self_register else "disabled", "detail": "",
                                      "checked_at": None}

    def _set(self, status: str, detail: str) -> None:
        if status != self.state["status"]:
            log.info("registration in M00: %s (%s)", status, detail[:200])
        self.state = {"status": status, "detail": detail[:500],
                      "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    async def ensure_registered(self) -> None:
        if not self.settings.self_register:
            return
        try:
            existing = await self.client.get(f"/api/v1/modules/{MODULE_ID}")
            manifest = load_manifest(self.settings)
            # Re-register only when M00 holds another version of the manifest (upgrade of M03: new contracts).
            if existing is not None and (existing.get("manifest") or {}).get("version") == manifest["version"]:
                self._set("registered", f"state in M00: {existing['state']}")
                return
            minimal = copy.deepcopy(manifest)
            minimal["contracts"]["provides"] = []
            minimal["events"]["publishes"] = []  # its contract is published in the next step
            await self.client.post("/api/v1/modules/register", minimal)
            for provided in manifest["contracts"]["provides"]:
                schema = json.loads((self.settings.module_dir / provided["path"]).read_text(encoding="utf-8"))
                await self.client.post("/api/v1/contracts", schema)
            await self.client.post("/api/v1/modules/register", manifest)
            await self.client.post(f"/api/v1/modules/{MODULE_ID}/lifecycle",
                                   {"target_state": "starting", "reason": "cdip-m03 self-registration"})
            self._set("registered", "registered in M00, lifecycle starting")
        except CoreRejected as exc:
            self._set("rejected", exc.detail)
        except CoreUnavailable as exc:
            self._set("core_unreachable", str(exc))

    async def run_forever(self) -> None:
        while True:
            try:
                await self.ensure_registered()
            except Exception:  # never let the background loop die
                log.exception("registration loop error")
            await asyncio.sleep(self.settings.registration_interval_s)
