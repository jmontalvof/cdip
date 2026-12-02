"""Contract Registry.

Contracts are JSON Schema (2020-12) documents identified by ``name@version``.
Published versions are immutable: re-registering the same name+version with a
different canonical content is rejected. Cross-contract ``$ref`` uses the
``cdip://contracts/<name>/<version>`` identifiers.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

NAME_RE = re.compile(r"^[a-z][a-z0-9]*(\.[a-z][a-z0-9-]*)+$")
SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
SPEC_RE = re.compile(r"^(?P<op>\^|~)?(?P<maj>0|[1-9]\d*)\.(?P<min>0|[1-9]\d*)(\.(?P<pat>0|[1-9]\d*))?$")
REF_RE = re.compile(r"^(?P<name>[a-z][a-z0-9]*(\.[a-z][a-z0-9-]*)+)@(?P<spec>.+)$")
MAX_SCHEMA_BYTES = 262144


class ContractError(ValueError):
    pass


class ContractConflict(ContractError):
    pass


Version = tuple[int, int, int]


def parse_version(v: str) -> Version:
    m = SEMVER_RE.match(v or "")
    if not m:
        raise ContractError(f"invalid semantic version: {v!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def version_matches(version: Version, spec: str) -> bool:
    """Exact ``1.2.3``, caret ``^1.2`` (same major, >=), tilde ``~1.2`` (same major.minor, >=)."""
    m = SPEC_RE.match(spec)
    if not m:
        raise ContractError(f"invalid version spec: {spec!r}")
    want = (int(m["maj"]), int(m["min"]), int(m["pat"] or 0))
    op = m["op"]
    if op is None:
        # "1.2.3" is exact; "1.2" means any patch of 1.2.
        return version == want if m["pat"] is not None else version[:2] == want[:2]
    if op == "^":
        return version[0] == want[0] and version >= want
    return version[:2] == want[:2] and version >= want


def parse_ref(ref: str) -> tuple[str, str]:
    m = REF_RE.match(ref or "")
    if not m:
        raise ContractError(f"invalid contract reference: {ref!r}")
    if not SPEC_RE.match(m["spec"]):
        raise ContractError(f"invalid version spec in {ref!r}")
    return m["name"], m["spec"]


def canonical_sha256(schema: dict[str, Any]) -> str:
    blob = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(blob).hexdigest()


@dataclass(frozen=True)
class Contract:
    name: str
    version: str
    owner: str
    schema: dict[str, Any]
    sha256: str
    status: str
    intended_provider: str | None = None

    @property
    def key(self) -> str:
        return f"{self.name}@{self.version}"

    @property
    def uri(self) -> str:
        return f"cdip://contracts/{self.name}/{self.version}"

    def summary(self) -> dict[str, Any]:
        return {"name": self.name, "version": self.version, "owner": self.owner, "status": self.status,
                "intended_provider": self.intended_provider, "sha256": self.sha256,
                "title": self.schema.get("title"), "uri": self.uri}


class ContractRegistry:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._contracts: dict[tuple[str, str], Contract] = {}
        self._refs: Registry = Registry()

    # ------------------------------------------------------------------ registration
    def register(self, schema: dict[str, Any], owner: str) -> Contract:
        if not isinstance(schema, dict):
            raise ContractError("contract must be a JSON object")
        if len(json.dumps(schema)) > MAX_SCHEMA_BYTES:
            raise ContractError("contract exceeds maximum size")
        meta = schema.get("x-cdip-contract")
        if not isinstance(meta, dict):
            raise ContractError("missing x-cdip-contract metadata")
        name, version, declared_owner = meta.get("name"), meta.get("version"), meta.get("owner")
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise ContractError(f"invalid contract name: {name!r}")
        parse_version(version)
        if declared_owner != owner:
            raise ContractError(f"contract {name}@{version} declares owner {declared_owner!r} but was registered by {owner!r}")
        expected_id = f"cdip://contracts/{name}/{version}"
        if schema.get("$id") != expected_id:
            raise ContractError(f"$id must be {expected_id!r}")
        if schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
            raise ContractError("contracts must use JSON Schema draft 2020-12")
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            raise ContractError(f"invalid JSON Schema for {name}@{version}: {exc.message}") from exc
        digest = canonical_sha256(schema)
        contract = Contract(name, version, owner, schema, digest, meta.get("status", "draft"), meta.get("intended_provider"))
        with self._lock:
            existing = self._contracts.get((name, version))
            if existing is not None:
                if existing.sha256 != digest:
                    raise ContractConflict(f"{name}@{version} is already published with different content (immutable)")
                return existing
            self._contracts[(name, version)] = contract
            self._refs = self._refs.with_resource(expected_id, Resource.from_contents(schema, default_specification=DRAFT202012))
        return contract

    def load_files(self, paths: Iterable[Path], owner: str) -> tuple[list[Contract], list[dict[str, str]]]:
        """Load contract files. A broken file is reported, never fatal for the others."""
        loaded: list[Contract] = []
        errors: list[dict[str, str]] = []
        for path in sorted(paths):
            try:
                if path.stat().st_size > MAX_SCHEMA_BYTES:
                    raise ContractError("file too large")
                loaded.append(self.register(json.loads(path.read_text(encoding="utf-8")), owner))
            except (OSError, json.JSONDecodeError, ContractError) as exc:
                errors.append({"path": str(path), "error": f"{type(exc).__name__}: {exc}"[:500]})
        return loaded, errors

    # ------------------------------------------------------------------ queries
    def get(self, name: str, version: str) -> Contract | None:
        return self._contracts.get((name, version))

    def resolve(self, name: str, spec: str) -> Contract | None:
        with self._lock:
            candidates = [c for (n, _), c in self._contracts.items() if n == name and version_matches(parse_version(c.version), spec)]
        return max(candidates, key=lambda c: parse_version(c.version), default=None)

    def resolve_ref(self, ref: str) -> Contract | None:
        name, spec = parse_ref(ref)
        return self.resolve(name, spec)

    def list(self) -> list[Contract]:
        with self._lock:
            return sorted(self._contracts.values(), key=lambda c: (c.name, parse_version(c.version)))

    def __len__(self) -> int:
        return len(self._contracts)

    # ------------------------------------------------------------------ validation
    def validate(self, name: str, spec: str, payload: Any) -> list[str]:
        """Return a list of validation errors (empty means valid)."""
        contract = self.resolve(name, spec)
        if contract is None:
            return [f"contract {name}@{spec} not found"]
        validator = Draft202012Validator(contract.schema, registry=self._refs, format_checker=FormatChecker())
        errors = sorted(validator.iter_errors(payload), key=lambda e: list(e.absolute_path))
        return [f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}"[:300] for e in errors[:50]]
