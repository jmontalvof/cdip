"""Module Registry.

Deterministic admission rules (all must hold, otherwise registration is rejected):
  * the module id exists in the catalog with status ``implemented`` (planned modules can't appear operational);
  * slug matches the catalog; runtime service name is a CDIP-owned name;
  * every capability lives in the module's reserved namespace;
  * owned schemas/buckets are prefixed with the module id and not owned by another module;
  * every provided contract is registered in the Contract Registry with the module as owner.
Unresolved consumed contracts/events are recorded as issues and block the RUNNING state.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from .config import ConfigError, assert_owned_resource_name
from .contracts import ContractError, ContractRegistry
from .lifecycle import InvalidTransition, ModuleState, check_transition
from .manifest import ModuleCatalog, ModuleManifest

CORE_ID = "M00"
Source = Literal["discovery", "self-registration", "bootstrap"]


class RegistrationError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass
class ModuleRecord:
    manifest: ModuleManifest
    source: Source
    state: ModuleState = ModuleState.DISCOVERED
    registered_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    history: list[dict[str, str]] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    health: dict[str, Any] | None = None

    def summary(self) -> dict[str, Any]:
        m = self.manifest
        return {"id": m.id, "slug": m.slug, "name": m.name, "version": m.version, "criticality": m.criticality,
                "state": self.state.value, "source": self.source, "service": m.runtime.service,
                "capabilities": list(m.capabilities), "issues": list(self.issues),
                "registered_at": self.registered_at, "updated_at": self.updated_at, "health": self.health}


class ModuleRegistry:
    def __init__(self, catalog: ModuleCatalog, contracts: ContractRegistry):
        self.catalog = catalog
        self.contracts = contracts
        self._lock = threading.RLock()
        self._modules: dict[str, ModuleRecord] = {}

    # ------------------------------------------------------------------ admission
    def admission_errors(self, manifest: ModuleManifest) -> list[str]:
        errors: list[str] = []
        entry = self.catalog.get(manifest.id)
        if entry is None:
            return [f"{manifest.id} is not in the module catalog"]
        if entry.status != "implemented":
            errors.append(f"{manifest.id} is '{entry.status}' in the catalog and cannot register")
        if entry.slug != manifest.slug:
            errors.append(f"slug {manifest.slug!r} does not match catalog slug {entry.slug!r}")
        try:
            assert_owned_resource_name(manifest.runtime.service)
        except ConfigError as exc:
            errors.append(str(exc))
        for cap in manifest.capabilities:
            if cap.split(".", 1)[0] != entry.reserved_namespace:
                errors.append(f"capability {cap!r} is outside reserved namespace '{entry.reserved_namespace}'")
        sid, bid = f"cdip_{manifest.id.lower()}", f"cdip-{manifest.id.lower()}"
        for schema in manifest.data.owns_schemas:
            if schema != sid and not schema.startswith(sid + "_"):
                errors.append(f"schema {schema!r} must be prefixed with {sid!r}")
        for bucket in manifest.data.owns_buckets:
            if bucket != bid and not bucket.startswith(bid + "-"):
                errors.append(f"bucket {bucket!r} must be prefixed with {bid!r}")
        with self._lock:
            for other in self._modules.values():
                if other.manifest.id == manifest.id:
                    continue
                shared = (set(other.manifest.data.owns_schemas) & set(manifest.data.owns_schemas)) | (
                    set(other.manifest.data.owns_buckets) & set(manifest.data.owns_buckets))
                if shared:
                    errors.append(f"data already owned by {other.manifest.id}: {sorted(shared)}")
        for provided in manifest.contracts.provides:
            contract = self.contracts.get(provided.name, provided.version)
            if contract is None:
                errors.append(f"provided contract {provided.name}@{provided.version} is not registered")
            elif contract.owner != manifest.id:
                errors.append(f"provided contract {provided.name}@{provided.version} is owned by {contract.owner}")
        return errors

    def dependency_issues(self, manifest: ModuleManifest) -> list[str]:
        issues: list[str] = []
        refs = [*manifest.contracts.consumes, *manifest.events.publishes, *manifest.events.subscribes]
        for ref in refs:
            try:
                if self.contracts.resolve_ref(ref) is None:
                    issues.append(f"unresolved contract {ref}")
            except ContractError as exc:
                issues.append(str(exc))
        return issues

    # ------------------------------------------------------------------ mutation
    def register(self, manifest: ModuleManifest, source: Source) -> ModuleRecord:
        errors = self.admission_errors(manifest)
        if errors:
            raise RegistrationError("; ".join(errors))
        record = ModuleRecord(manifest=manifest, source=source)
        with self._lock:
            previous = self._modules.get(manifest.id)
            if previous is not None:
                record.history = previous.history[-50:]
            record.issues = self.dependency_issues(manifest)
            self._append(record, ModuleState.REGISTERED, f"registered via {source}")
            self._modules[manifest.id] = record
        return record

    def unregister(self, module_id: str) -> None:
        if module_id == CORE_ID:
            raise RegistrationError("the Core cannot be unregistered")
        with self._lock:
            if self._modules.pop(module_id, None) is None:
                raise KeyError(module_id)

    def transition(self, module_id: str, target: ModuleState, reason: str) -> ModuleRecord:
        with self._lock:
            record = self._modules[module_id]
            check_transition(record.state, target)
            if target is ModuleState.RUNNING and record.issues:
                raise InvalidTransition(f"{module_id} has unresolved issues: {record.issues}")
            self._append(record, target, reason)
            return record

    def observe_health(self, module_id: str, status: str, health: dict[str, Any]) -> None:
        """Automatic, health-driven transitions only between STARTING/RUNNING/DEGRADED."""
        with self._lock:
            record = self._modules.get(module_id)
            if record is None:
                return
            record.health = health
            s = record.state
            if status == "ok" and s in (ModuleState.STARTING, ModuleState.DEGRADED) and not record.issues:
                self._append(record, ModuleState.RUNNING, "health ok")
            elif status != "ok" and s in (ModuleState.RUNNING, ModuleState.STARTING):
                self._append(record, ModuleState.DEGRADED, f"health {status}")

    def refresh_issues(self) -> None:
        with self._lock:
            for record in self._modules.values():
                record.issues = self.dependency_issues(record.manifest)

    def _append(self, record: ModuleRecord, target: ModuleState, reason: str) -> None:
        ts = _now()
        record.history.append({"at": ts, "from": record.state.value, "to": target.value, "reason": reason[:300]})
        record.history = record.history[-100:]
        record.state = target
        record.updated_at = ts

    # ------------------------------------------------------------------ queries
    def get(self, module_id: str) -> ModuleRecord | None:
        return self._modules.get(module_id)

    def list(self) -> list[ModuleRecord]:
        with self._lock:
            return [self._modules[k] for k in sorted(self._modules)]
