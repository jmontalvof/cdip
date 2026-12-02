"""Architecture validation: the real repository passes; every rule detects a synthetic violation."""

import shutil
from pathlib import Path

import pytest
import yaml

from cdip_core.archcheck import main, validate

REPO = Path(__file__).resolve().parents[2]


def test_repository_has_no_architecture_violations():
    violations = validate(REPO)
    assert violations == [], "\n".join(map(str, violations))


def test_cli_reports_pass(capsys):
    assert main([str(REPO)]) == 0
    assert "RESULT: PASS" in capsys.readouterr().out


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Minimal synthetic repo: a copy of M00 plus a well-formed fake M03 module."""
    shutil.copytree(REPO / "modules" / "m00_core", tmp_path / "modules" / "m00_core",
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    (tmp_path / "docs" / "modules").mkdir(parents=True)
    (tmp_path / "docs" / "modules" / "M00_CORE.md").write_text("# M00")
    (tmp_path / "docs" / "modules" / "M03_DOCUMENT_REPOSITORY.md").write_text("# M03")
    m03 = tmp_path / "modules" / "m03_document_repository"
    for d in ("backend/cdip_document_repository", "contracts", "config", "frontend/src", "tests"):
        (m03 / d).mkdir(parents=True)
    (m03 / "backend/cdip_document_repository/__init__.py").write_text("")
    (m03 / "module.yaml").write_text(yaml.safe_dump({"id": "M03", "slug": "document-repository"}))
    assert validate(tmp_path) == []
    return tmp_path


def _rules(repo: Path) -> set[str]:
    return {v.rule for v in validate(repo)}


def _m03(repo: Path) -> Path:
    return repo / "modules" / "m03_document_repository"


@pytest.mark.parametrize("code", [
    "import cdip_core\n",
    "from cdip_core.registry import ModuleRegistry\n",
    "import importlib\nimportlib.import_module('cdip_core.health')\n",
    "x = __import__('cdip_core')\n",
    "from modules.m00_core.backend import cdip_core\n",
])
def test_cross_module_python_import_detected(repo, code):
    (_m03(repo) / "backend/cdip_document_repository/bad.py").write_text(code)
    assert "ARCH002" in _rules(repo)


def test_core_importing_another_module_detected(repo):
    (repo / "modules/m00_core/backend/cdip_core/bad.py").write_text("from cdip_document_repository import x\n")
    assert "ARCH002" in _rules(repo)


def test_own_package_import_allowed(repo):
    (_m03(repo) / "backend/cdip_document_repository/ok.py").write_text("from cdip_document_repository import y\nimport json\n")
    assert validate(repo) == []


@pytest.mark.parametrize("code", [
    "import { x } from '../../../m00_core/frontend/src/coreApi';\n",
    "import y from '../../m07_cognitive_rag/frontend/x';\n",
    "const z = require('../../../m00_core/frontend/src/coreApi');\n",
])
def test_cross_module_frontend_import_detected(repo, code):
    (_m03(repo) / "frontend/src/App.tsx").write_text(code)
    assert "ARCH003" in _rules(repo)


def test_frontend_relative_import_inside_module_allowed(repo):
    (_m03(repo) / "frontend/src/util.ts").write_text("export const a = 1;\n")
    (_m03(repo) / "frontend/src/App.tsx").write_text("import { a } from './util';\nimport React from 'react';\n")
    assert validate(repo) == []


@pytest.mark.parametrize("filename,code", [
    ("backend/cdip_document_repository/q.py", 'SQL = "SELECT * FROM cdip_m05.embeddings"\n'),
    ("backend/cdip_document_repository/m.sql", "INSERT INTO cdip_m08.nodes VALUES (1);\n"),
    ("backend/cdip_document_repository/s.py", 'BUCKET = "cdip-m16-cache"\n'),
])
def test_foreign_data_access_detected(repo, filename, code):
    (_m03(repo) / filename).write_text(code)
    assert "ARCH004" in _rules(repo)


def test_own_data_access_allowed(repo):
    (_m03(repo) / "backend/cdip_document_repository/q.py").write_text('SQL = "SELECT 1 FROM cdip_m03.documents"\nB = "cdip-m03-originals"\n')
    assert validate(repo) == []


@pytest.mark.parametrize("missing", ["module.yaml", "contracts", "config", "frontend", "tests", "backend"])
def test_missing_layout_entry_detected(repo, missing):
    target = _m03(repo) / missing
    shutil.rmtree(target) if target.is_dir() else target.unlink()
    assert "ARCH001" in _rules(repo)


def test_missing_module_doc_detected(repo):
    (repo / "docs/modules/M03_DOCUMENT_REPOSITORY.md").unlink()
    assert "ARCH001" in _rules(repo)


@pytest.mark.parametrize("dep", ["langgraph==0.2", "PyMuPDF>=1.24", "psycopg[binary]", "neo4j", "openai"])
def test_functional_dependency_in_core_detected(repo, dep):
    req = repo / "modules/m00_core/requirements.txt"
    req.write_text(req.read_text() + dep + "\n")
    assert "ARCH005" in _rules(repo)


def test_functional_import_in_core_detected(repo):
    (repo / "modules/m00_core/backend/cdip_core/bad.py").write_text("import fitz\n")
    assert "ARCH005" in _rules(repo)


def test_duplicate_or_badly_named_package_detected(repo):
    (_m03(repo) / "backend/cdip_core").mkdir()
    (_m03(repo) / "backend/cdip_core/__init__.py").write_text("")
    (_m03(repo) / "backend/helpers").mkdir()
    (_m03(repo) / "backend/helpers/__init__.py").write_text("")
    assert "ARCH006" in _rules(repo)
