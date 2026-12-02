from __future__ import annotations

import secrets
import shutil
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from cdip_core.config import CoreSettings
from cdip_core.contracts import ContractRegistry
from cdip_core.discovery import bootstrap_core_contracts
from cdip_core.lifecycle import ModuleState
from cdip_core.manifest import ModuleCatalog, ModuleManifest
from cdip_core.registry import ModuleRegistry

CORE_DIR = Path(__file__).resolve().parents[1]
REPO = CORE_DIR.parents[1]
# Generated per test session: no credential-like literal is stored in the repository.
STRONG_TOKEN = secrets.token_urlsafe(32)


def manifest_dict(module_id: str = "M03", slug: str = "document-repository", **overrides: Any) -> dict[str, Any]:
    n = module_id.lower()
    data: dict[str, Any] = {
        "manifest_version": 1, "id": module_id, "slug": slug, "name": f"Test {module_id}", "version": "0.1.0",
        "criticality": "high", "package": f"cdip_test_{n}",
        "runtime": {"service": f"cdip-{n}", "base_url": f"http://cdip-{n}:8000", "liveness_path": "/health/live",
                    "readiness_path": "/health/ready", "metrics_path": "/metrics"},
        "data": {"owns_schemas": [f"cdip_{n}"], "owns_buckets": []},
        "contracts": {"provides": [], "consumes": ["core.execution-context@^1.0"]},
        "capabilities": [], "events": {"publishes": [], "subscribes": []},
    }
    data.update(overrides)
    return data


@pytest.fixture
def catalog_all_implemented(tmp_path: Path) -> Path:
    """Copy of the real catalog where every module is 'implemented' (for registration tests)."""
    data = yaml.safe_load((CORE_DIR / "config" / "module_catalog.yaml").read_text())
    for m in data["modules"]:
        m["status"] = "implemented"
    path = tmp_path / "catalog_test.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


@pytest.fixture
def contracts() -> ContractRegistry:
    reg = ContractRegistry()
    assert bootstrap_core_contracts(CORE_DIR, reg) == []
    return reg


@pytest.fixture
def registry(contracts: ContractRegistry, catalog_all_implemented: Path) -> ModuleRegistry:
    reg = ModuleRegistry(ModuleCatalog.load(catalog_all_implemented), contracts)
    reg.register(ModuleManifest.model_validate(yaml.safe_load((CORE_DIR / "module.yaml").read_text())), "bootstrap")
    reg.transition("M00", ModuleState.STARTING, "test bootstrap")
    reg.transition("M00", ModuleState.RUNNING, "test bootstrap")
    return reg


@pytest.fixture
def modules_tree(tmp_path: Path) -> Callable[..., Path]:
    """Build an isolated modules/ directory containing a copy of m00_core plus synthetic modules."""
    root = tmp_path / "modules"
    core = root / "m00_core"
    core.mkdir(parents=True)
    for entry in ("module.yaml", "contracts", "config"):
        src = CORE_DIR / entry
        (shutil.copytree if src.is_dir() else shutil.copy)(src, core / entry)

    def add(module_id: str, slug: str, manifest: dict[str, Any] | str | None = None, dirname: str | None = None,
            files: dict[str, str] | None = None) -> Path:
        d = root / (dirname or f"{module_id.lower()}_{slug.replace('-', '_')}")
        d.mkdir(parents=True, exist_ok=True)
        if manifest is not None:
            text = manifest if isinstance(manifest, str) else yaml.safe_dump(manifest)
            (d / "module.yaml").write_text(text)
        for rel, content in (files or {}).items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(content)
        return root

    add.root = root  # type: ignore[attr-defined]
    return add


@pytest.fixture
def settings_factory(catalog_all_implemented: Path) -> Callable[..., CoreSettings]:
    def make(modules_dir: Path, **kw: Any) -> CoreSettings:
        base = dict(environment="test", modules_dir=modules_dir, core_dir=CORE_DIR, catalog_file=catalog_all_implemented,
                    probe_timeout_s=0.5, health_cache_ttl_s=0)
        base.update(kw)
        return CoreSettings(**base)
    return make
