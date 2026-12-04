"""Repository configuration security and non-regression guards."""

import json
import re
import subprocess
import sys
import warnings
from pathlib import Path

import yaml

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    from fastapi.testclient import TestClient

from cdip_core.app import create_app
from cdip_core.config import CoreSettings

REPO = Path(__file__).resolve().parents[2]
SNAPSHOT = Path(__file__).parent / "snapshots" / "openapi_paths.json"

SECRET_PATTERNS = {
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "aws key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "github token": re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}"),
    "slack token": re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    "jwt": re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "assigned secret": re.compile(r"(?i)(password|passwd|secret|api[_-]?key|token)\s*[:=]\s*['\"][^'\"\s]{12,}['\"]"),
}
# No exemptions: test fixtures generate secrets at runtime.
ALLOWED_SECRET_FILES: set[str] = set()


def _tracked_candidates():
    for path in REPO.rglob("*"):
        rel = path.relative_to(REPO)
        if path.is_file() and not set(rel.parts) & {".git", ".venv", "__pycache__", ".pytest_cache", "node_modules"}:
            yield rel, path


def test_no_secrets_in_repository():
    hits = []
    for rel, path in _tracked_candidates():
        if str(rel) in ALLOWED_SECRET_FILES:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        hits += [(str(rel), name) for name, rx in SECRET_PATTERNS.items() if rx.search(text)]
    assert hits == []


def test_env_files_ignored_and_absent():
    gitignore = (REPO / ".gitignore").read_text().splitlines()
    assert ".env" in gitignore and ".env.*" in gitignore and "!.env.example" in gitignore
    assert not (REPO / ".env").exists()
    ignored = subprocess.run(["git", "-C", str(REPO), "check-ignore", "-q", ".env"], check=False).returncode
    assert ignored == 0


def test_env_example_has_no_values_for_secrets():
    for line in (REPO / ".env.example").read_text().splitlines():
        if line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        assert "TOKEN" not in key and "PASSWORD" not in key and "SECRET" not in key, line
    assert CoreSettings.from_env({k: v for k, v in (l.split("=", 1) for l in (REPO / ".env.example").read_text().splitlines()
                                                     if l and not l.startswith("#"))})


def test_dockerfile_runs_as_non_root_and_excludes_tests():
    dockerfile = (REPO / "modules/m00_core/Dockerfile").read_text()
    users = re.findall(r"^USER\s+(\S+)", dockerfile, re.M)
    assert users and users[-1].split(":")[0] not in ("root", "0")
    assert "HEALTHCHECK" in dockerfile
    dockerignore = (REPO / ".dockerignore").read_text().splitlines()
    assert {".env", ".git", ".venv", "**/tests"} <= set(dockerignore)


def test_compose_does_not_inline_secrets():
    compose = yaml.safe_load((REPO / "docker-compose.yml").read_text())
    for svc in compose["services"].values():
        for key in svc.get("environment", {}):
            assert not re.search(r"TOKEN$|PASSWORD|SECRET", key) or key.endswith("_FILE"), key


# ---------------------------------------------------------------- non-regression
def test_contracts_match_immutable_lock():
    result = subprocess.run([sys.executable, str(REPO / "scripts/contracts_lock.py"), "check"], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout


def _openapi_surface() -> list[str]:
    app = create_app(CoreSettings(environment="test"))
    with TestClient(app) as client:
        spec = client.get("/openapi.json").json()
    return sorted(f"{method.upper()} {path}" for path, ops in spec["paths"].items() for method in ops)


def test_public_api_surface_matches_snapshot():
    assert _openapi_surface() == json.loads(SNAPSHOT.read_text()), (
        "public API changed: review compatibility, then update tests/platform/snapshots/openapi_paths.json")


def test_catalog_has_8_modules_and_only_authorized_implemented():
    catalog = yaml.safe_load((REPO / "modules/m00_core/config/module_catalog.yaml").read_text())
    assert [m["id"] for m in catalog["modules"]] == ["M00", "M01", "M02", "M03", "M04", "M05", "M07", "M14"]  # CR-0007
    assert [m["id"] for m in catalog["modules"] if m["status"] == "implemented"] == ["M00", "M01", "M02", "M03", "M04", "M05", "M07", "M14"]  # CR-0002, CR-0004, CR-0006, CR-0007
    module_dirs = sorted(p.name for p in (REPO / "modules").iterdir() if p.is_dir())
    assert module_dirs == ["m00_core", "m01_dashboard", "m02_cognitive_assistant", "m03_document_repository", "m04_document_intelligence", "m05_vector_engine", "m07_cognitive_rag", "m14_security_iam"], "only authorized modules may exist (CR-0001/2/4/6/7)"


def test_required_documentation_exists():
    for doc in ("README.md", "ARCHITECTURE.md", "AGENTS.md", "MODULE_CATALOG.md", "SECURITY.md", "PROTECTED_RESOURCES.md",
                "GUARDRAILS.md", "AGENT_HARNESS.md", "DATA_ARCHITECTURE.md", "DEVELOPMENT_RULES.md", "docs/modules/M00_CORE.md"):
        path = REPO / doc
        assert path.is_file() and len(path.read_text().strip()) > 200, doc
