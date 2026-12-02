#!/usr/bin/env python3
"""Contract lock: published contract versions are immutable.

  contracts_lock.py check   -> verify every contract file matches the lock (exit 1 on drift)
  contracts_lock.py update  -> add NEW name@version entries; refuses to change existing ones

The lock lives in modules/<module>/contracts/contracts.lock.json and stores the canonical sha256.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def canonical_sha256(schema: dict) -> str:
    return hashlib.sha256(json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def current(module_dir: Path) -> dict[str, str]:
    out = {}
    for path in sorted(module_dir.glob("contracts/*/v*/*.schema.json")):
        schema = json.loads(path.read_text(encoding="utf-8"))
        meta = schema["x-cdip-contract"]
        out[f"{meta['name']}@{meta['version']}"] = canonical_sha256(schema)
    return out


def run(mode: str) -> int:
    status = 0
    for module_dir in sorted((REPO / "modules").glob("m[0-9][0-9]_*")):
        lock_path = module_dir / "contracts" / "contracts.lock.json"
        locked = json.loads(lock_path.read_text()) if lock_path.exists() else {}
        now = current(module_dir)
        changed = sorted(k for k in now if k in locked and locked[k] != now[k])
        removed = sorted(k for k in locked if k not in now)
        added = sorted(k for k in now if k not in locked)
        for k in changed:
            print(f"IMMUTABILITY VIOLATION {module_dir.name}: {k} content changed; publish a new version instead")
        for k in removed:
            print(f"REMOVED {module_dir.name}: {k} was published and is missing")
        if changed or removed:
            status = 1
        if mode == "check" and added:
            print(f"UNLOCKED {module_dir.name}: {added} (run 'contracts_lock.py update')")
            status = 1
        if mode == "update" and added and not (changed or removed):
            locked.update({k: now[k] for k in added})
            lock_path.write_text(json.dumps(dict(sorted(locked.items())), indent=2) + "\n")
            print(f"locked {len(added)} new contract(s) in {module_dir.name}")
        if not (changed or removed or added):
            print(f"OK {module_dir.name}: {len(now)} contract(s) match the lock")
    return status


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("check", "update"):
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(run(sys.argv[1]))
