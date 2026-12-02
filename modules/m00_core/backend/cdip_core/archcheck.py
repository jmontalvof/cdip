"""Architecture validation (deterministic, static).

Rules:
  ARCH001 module layout: module.yaml, backend/, contracts/, config/, frontend/, tests/ and docs/modules/<ID>_<SLUG>.md
  ARCH002 no Python import of another module's package (AST based)
  ARCH003 no frontend import reaching into another module directory
  ARCH004 no reference to another module's database schema (cdip_mNN) or bucket (cdip-mNN-*)
  ARCH005 the Core must not depend on functional libraries of M01–M16
  ARCH006 module package names are unique and start with ``cdip_``

Usage: python -m cdip_core.archcheck [repo_root]
"""

from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

MODULE_DIR_RE = re.compile(r"^m([0-9]{2})_[a-z0-9_]+$")
REQUIRED_ENTRIES = ("module.yaml", "backend", "contracts", "config", "frontend", "tests")
SCHEMA_REF_RE = re.compile(r"\bcdip_m([0-9]{2})\b")
BUCKET_REF_RE = re.compile(r"\bcdip-m([0-9]{2})(?:-[a-z0-9]+)*\b")
FRONT_IMPORT_RE = re.compile(r"""(?:import|from)\s*(?:[^'"]*?from\s*)?['"]([^'"]+)['"]|require\(\s*['"]([^'"]+)['"]\s*\)""")
SKIP_DIRS = {"__pycache__", "node_modules", ".venv", "dist", "build", ".pytest_cache"}
CORE_FORBIDDEN_DEPS = {
    "pymupdf", "fitz", "docling", "pytesseract", "tesserocr", "langgraph", "langchain", "llama-index", "llama_index",
    "neo4j", "ragas", "deepeval", "ollama", "sentence-transformers", "flagembedding", "torch", "transformers",
    "minio", "boto3", "psycopg", "psycopg2", "asyncpg", "sqlalchemy", "pgvector", "redis", "openai", "anthropic", "langfuse",
}


@dataclass(frozen=True)
class Violation:
    rule: str
    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.rule} {self.path}:{self.line} {self.message}"


def _files(root: Path, suffixes: tuple[str, ...]):
    for path in root.rglob("*"):
        if path.is_file() and path.suffix in suffixes and not SKIP_DIRS.intersection(path.parts):
            yield path


def _modules(repo: Path) -> dict[str, Path]:
    base = repo / "modules"
    if not base.is_dir():
        return {}
    return {f"M{m.group(1)}": p for p in sorted(base.iterdir()) if p.is_dir() and (m := MODULE_DIR_RE.match(p.name))}


def _packages(module_dir: Path) -> set[str]:
    backend = module_dir / "backend"
    if not backend.is_dir():
        return set()
    return {p.name for p in backend.iterdir() if p.is_dir() and (p / "__init__.py").is_file()}


def _imported_roots(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.lineno, node.module.split(".")[0]
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in ("import_module", "__import__"):
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                yield node.lineno, node.args[0].value.split(".")[0]


def check_layout(repo: Path, modules: dict[str, Path]) -> list[Violation]:
    out: list[Violation] = []
    for mid, mdir in modules.items():
        rel = mdir.relative_to(repo)
        for entry in REQUIRED_ENTRIES:
            if not (mdir / entry).exists():
                out.append(Violation("ARCH001", str(rel), 0, f"missing required entry '{entry}'"))
        manifest = mdir / "module.yaml"
        if manifest.is_file():
            data = yaml.safe_load(manifest.read_text(encoding="utf-8")) or {}
            slug = str(data.get("slug", "")).upper().replace("-", "_")
            doc = repo / "docs" / "modules" / f"{mid}_{slug}.md"
            if not doc.is_file():
                out.append(Violation("ARCH001", str(rel), 0, f"missing module documentation {doc.relative_to(repo)}"))
            if data.get("id") != mid:
                out.append(Violation("ARCH001", str(rel / "module.yaml"), 0, f"manifest id {data.get('id')!r} != directory id {mid}"))
    return out


def check_python_imports(repo: Path, modules: dict[str, Path]) -> list[Violation]:
    out: list[Violation] = []
    owners: dict[str, str] = {}
    for mid, mdir in modules.items():
        for pkg in _packages(mdir):
            if not pkg.startswith("cdip_"):
                out.append(Violation("ARCH006", str((mdir / "backend" / pkg).relative_to(repo)), 0, "package must start with 'cdip_'"))
            if pkg in owners:
                out.append(Violation("ARCH006", str((mdir / "backend" / pkg).relative_to(repo)), 0, f"package also defined by {owners[pkg]}"))
            owners[pkg] = mid
    for mid, mdir in modules.items():
        for path in _files(mdir, (".py",)):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except SyntaxError as exc:
                out.append(Violation("ARCH002", str(path.relative_to(repo)), exc.lineno or 0, "unparseable Python file"))
                continue
            for lineno, root in _imported_roots(tree):
                owner = owners.get(root)
                if root == "modules" or (owner is not None and owner != mid):
                    out.append(Violation("ARCH002", str(path.relative_to(repo)), lineno,
                                         f"{mid} imports '{root}' owned by {owner or 'another module'}"))
    return out


def check_frontend_imports(repo: Path, modules: dict[str, Path]) -> list[Violation]:
    out: list[Violation] = []
    for mid, mdir in modules.items():
        for path in _files(mdir / "frontend", (".ts", ".tsx", ".js", ".jsx", ".mjs")):
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for m in FRONT_IMPORT_RE.finditer(line):
                    spec = m.group(1) or m.group(2)
                    target_dir = re.search(r"\bm([0-9]{2})_[a-z0-9_]+", spec)
                    escapes = spec.startswith(".") and not (path.parent / spec).resolve().is_relative_to(mdir.resolve())
                    if (target_dir and f"M{target_dir.group(1)}" != mid) or escapes:
                        out.append(Violation("ARCH003", str(path.relative_to(repo)), lineno, f"cross-module frontend import '{spec}'"))
    return out


def check_data_ownership(repo: Path, modules: dict[str, Path]) -> list[Violation]:
    out: list[Violation] = []
    for mid, mdir in modules.items():
        own = mid[1:]
        for path in _files(mdir, (".py", ".sql")):
            if "tests" in path.relative_to(mdir).parts:
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for rx, kind in ((SCHEMA_REF_RE, "schema"), (BUCKET_REF_RE, "bucket")):
                    for m in rx.finditer(line):
                        if m.group(1) != own:
                            out.append(Violation("ARCH004", str(path.relative_to(repo)), lineno,
                                                 f"{mid} references {kind} of M{m.group(1)}: '{m.group(0)}'"))
    return out


def _requirement_names(path: Path) -> set[str]:
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            names.add(re.split(r"[<>=!~\[; ]", line, maxsplit=1)[0].lower())
    return names


def check_core_minimal(repo: Path, modules: dict[str, Path]) -> list[Violation]:
    core = modules.get("M00")
    if core is None:
        return [Violation("ARCH005", "modules", 0, "M00 core module not found")]
    out: list[Violation] = []
    req = core / "requirements.txt"
    if req.is_file():
        for name in sorted(_requirement_names(req) & CORE_FORBIDDEN_DEPS):
            out.append(Violation("ARCH005", str(req.relative_to(repo)), 0, f"core must not depend on functional library '{name}'"))
    for path in _files(core / "backend", (".py",)):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for lineno, root in _imported_roots(tree):
            if root.lower() in CORE_FORBIDDEN_DEPS:
                out.append(Violation("ARCH005", str(path.relative_to(repo)), lineno, f"core imports functional library '{root}'"))
    return out


def validate(repo: Path) -> list[Violation]:
    repo = repo.resolve()
    modules = _modules(repo)
    checks = (check_layout, check_python_imports, check_frontend_imports, check_data_ownership, check_core_minimal)
    return [v for check in checks for v in check(repo, modules)]


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    repo = Path(argv[0]) if argv else Path(__file__).resolve().parents[4]
    violations = validate(repo)
    modules = _modules(repo.resolve())
    print(f"architecture check: {len(modules)} module(s) scanned in {repo}")
    for v in violations:
        print(f"  {v}")
    print("RESULT:", "PASS" if not violations else f"FAIL ({len(violations)} violation(s))")
    return 0 if not violations else 1


if __name__ == "__main__":
    raise SystemExit(main())
