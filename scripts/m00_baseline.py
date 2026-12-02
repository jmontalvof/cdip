#!/usr/bin/env python3
"""M00 Core change control: sha256 baseline of every protected file.

  m00_baseline.py check                 -> exit 1 if any protected file was added, removed or modified
  m00_baseline.py update --cr CR-XXXX   -> re-baseline; requires docs/change-control/CR-XXXX*.md with
                                           'Estado: Aprobado' and a full green test run (pytest) first

Protected scope: everything under modules/m00_core plus the M00 documentation, the contract-lock and
baseline tooling, and the platform tests that guarantee M00's properties.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LOCK = REPO / "docs" / "change-control" / "m00_baseline.lock.json"
CR_DIR = REPO / "docs" / "change-control"
PROTECTED_DIRS = ["modules/m00_core"]
PROTECTED_FILES = [
    "docs/modules/M00_CORE.md",
    "scripts/contracts_lock.py",
    "scripts/m00_baseline.py",
    "tests/platform/test_architecture.py",
    "tests/platform/test_protected_resources.py",
    "tests/platform/test_security_and_regression.py",
    "tests/platform/test_m00_baseline.py",
    "tests/platform/snapshots/openapi_paths.json",
]
IGNORED_PARTS = {"__pycache__", ".pytest_cache"}


def protected_files() -> list[Path]:
    files = [REPO / f for f in PROTECTED_FILES if (REPO / f).is_file()]
    for d in PROTECTED_DIRS:
        files += [p for p in (REPO / d).rglob("*") if p.is_file() and not IGNORED_PARTS & set(p.parts)]
    return sorted(set(files))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def current() -> dict[str, str]:
    return {str(p.relative_to(REPO)): digest(p) for p in protected_files()}


def diff(locked: dict[str, str], now: dict[str, str]) -> tuple[list[str], list[str], list[str]]:
    added = sorted(set(now) - set(locked))
    removed = sorted(set(locked) - set(now))
    changed = sorted(k for k in set(now) & set(locked) if now[k] != locked[k])
    return added, removed, changed


def check() -> int:
    if not LOCK.is_file():
        print(f"FAIL: baseline lock missing: {LOCK.relative_to(REPO)}")
        return 1
    lock = json.loads(LOCK.read_text())
    added, removed, changed = diff(lock["files"], current())
    for label, items in (("ADDED", added), ("REMOVED", removed), ("MODIFIED", changed)):
        for item in items:
            print(f"{label}: {item}")
    if added or removed or changed:
        print("FAIL: M00 differs from its approved baseline "
              f"({lock['change_request']}). An approved Change Request is required (docs/change-control/CHANGE_CONTROL.md).")
        return 1
    print(f"OK: {len(lock['files'])} protected M00 file(s) match baseline {lock['change_request']}")
    return 0


def approved_cr(cr: str) -> Path:
    if not re.fullmatch(r"CR-\d{4}", cr):
        raise SystemExit("invalid CR id (expected CR-NNNN)")
    matches = sorted(CR_DIR.glob(f"{cr}*.md"))
    if not matches:
        raise SystemExit(f"{cr}: change request document not found in {CR_DIR.relative_to(REPO)}")
    text = matches[0].read_text(encoding="utf-8")
    if not re.search(r"^\|?\s*\**Estado\**\s*\|?\s*:?\s*\**Aprobado\**", text, re.M | re.I):
        raise SystemExit(f"{cr}: status is not 'Aprobado'")
    if not re.search(r"Aprobado por", text):
        raise SystemExit(f"{cr}: approver missing")
    return matches[0]


def update(cr: str, skip_tests: bool) -> int:
    doc = approved_cr(cr)
    if not skip_tests:
        rc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                             "--ignore=tests/platform/test_m00_baseline.py"], cwd=REPO).returncode
        if rc != 0:
            raise SystemExit("regression tests failed: baseline NOT updated")
    previous = json.loads(LOCK.read_text()) if LOCK.is_file() else {"files": {}, "history": []}
    now = current()
    added, removed, changed = diff(previous["files"], now)
    entry = {"change_request": cr, "document": str(doc.relative_to(REPO)),
             "at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
             "added": added, "removed": removed, "modified": changed}
    LOCK.write_text(json.dumps({"module": "M00", "change_request": cr, "files": now,
                                "history": previous.get("history", []) + [entry]}, indent=2) + "\n")
    print(f"baseline updated under {cr}: +{len(added)} -{len(removed)} ~{len(changed)}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["check", "update"])
    ap.add_argument("--cr")
    ap.add_argument("--skip-tests", action="store_true", help="only for the initial baseline CR-0000")
    args = ap.parse_args()
    if args.mode == "check":
        raise SystemExit(check())
    if not args.cr:
        raise SystemExit("--cr is required for update")
    if args.skip_tests and args.cr != "CR-0000":
        raise SystemExit("--skip-tests is only allowed for the initial baseline CR-0000")
    raise SystemExit(update(args.cr, args.skip_tests))
