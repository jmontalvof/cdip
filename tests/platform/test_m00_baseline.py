"""M00 is frozen: any change to a protected file without an approved Change Request fails this test."""

import importlib.util
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "m00_baseline.py"


def _load():
    spec = importlib.util.spec_from_file_location("m00_baseline", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_m00_matches_approved_baseline():
    result = subprocess.run([sys.executable, str(SCRIPT), "check"], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_baseline_detects_modification_addition_and_removal():
    mod = _load()
    locked = {"a": "1", "b": "2", "c": "3"}
    assert mod.diff(locked, {"a": "1", "b": "X", "d": "4"}) == (["d"], ["c"], ["b"])
    assert mod.diff(locked, dict(locked)) == ([], [], [])


def test_baseline_scope_covers_core_and_its_guards():
    mod = _load()
    scope = {str(p.relative_to(REPO)) for p in mod.protected_files()}
    for required in ("modules/m00_core/backend/cdip_core/registry.py", "modules/m00_core/module.yaml",
                     "modules/m00_core/contracts/contracts.lock.json", "modules/m00_core/config/module_catalog.yaml",
                     "docs/modules/M00_CORE.md", "tests/platform/test_architecture.py", "scripts/m00_baseline.py"):
        assert required in scope
    assert not any("__pycache__" in s for s in scope)


def test_update_requires_an_approved_change_request():
    for args in (["update"], ["update", "--cr", "CR-9999"], ["update", "--cr", "bad"],
                 ["update", "--cr", "CR-0001", "--skip-tests"]):
        result = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)
        assert result.returncode != 0, args
