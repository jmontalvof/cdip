"""Module Discovery.

Scans ``<modules_dir>/m??_*/module.yaml``. Each candidate is processed in isolation:
an invalid manifest or contract quarantines only that module and never aborts discovery.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from .contracts import ContractError, ContractRegistry
from .manifest import ModuleManifest
from .registry import ModuleRegistry, RegistrationError

MODULE_DIR_RE = re.compile(r"^m[0-9]{2}_[a-z0-9_]+$")
MANIFEST_CONTRACT = ("core.module-manifest", "^1.0")


@dataclass
class DiscoveryReport:
    registered: list[str] = field(default_factory=list)
    quarantined: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"registered": self.registered, "quarantined": self.quarantined}


def bootstrap_core_contracts(core_dir: Path, contracts: ContractRegistry) -> list[dict[str, str]]:
    """Load the Core's own contracts (needed before any manifest can be validated)."""
    _, errors = contracts.load_files(core_dir.glob("contracts/*/v*/*.schema.json"), owner="M00")
    return errors


def load_manifest(path: Path, contracts: ContractRegistry, max_bytes: int) -> ModuleManifest:
    if path.stat().st_size > max_bytes:
        raise ValueError("manifest too large")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    errors = contracts.validate(*MANIFEST_CONTRACT, data)
    if errors:
        raise ValueError("manifest does not satisfy core.module-manifest: " + "; ".join(errors[:5]))
    return ModuleManifest.model_validate(data)


def _contract_path(module_dir: Path, rel: str) -> Path:
    path = (module_dir / rel).resolve()
    if not path.is_relative_to(module_dir.resolve()):
        raise ContractError(f"contract path escapes module directory: {rel}")
    return path


def discover(modules_dir: Path, registry: ModuleRegistry, max_manifest_bytes: int = 65536) -> DiscoveryReport:
    report = DiscoveryReport()
    if not modules_dir.is_dir():
        report.quarantined.append({"path": str(modules_dir), "reason": "modules directory not found"})
        return report
    for module_dir in sorted(p for p in modules_dir.iterdir() if p.is_dir() and MODULE_DIR_RE.match(p.name)):
        manifest_path = module_dir / "module.yaml"
        try:
            if not manifest_path.is_file():
                raise ValueError("missing module.yaml")
            manifest = load_manifest(manifest_path, registry.contracts, max_manifest_bytes)
            if manifest.directory_name != module_dir.name:
                raise ValueError(f"directory must be named {manifest.directory_name!r}")
            for provided in manifest.contracts.provides:
                path = _contract_path(module_dir, provided.path)
                loaded, errors = registry.contracts.load_files([path], owner=manifest.id)
                if errors:
                    raise ContractError(errors[0]["error"])
                if (loaded[0].name, loaded[0].version) != (provided.name, provided.version):
                    raise ContractError(f"{provided.path} does not contain {provided.name}@{provided.version}")
            registry.register(manifest, source="discovery")
            report.registered.append(manifest.id)
        except (OSError, ValueError, yaml.YAMLError, ValidationError, ContractError, RegistrationError) as exc:
            report.quarantined.append({"path": module_dir.name, "reason": f"{type(exc).__name__}: {exc}"[:500]})
    registry.refresh_issues()
    return report
