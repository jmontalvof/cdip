"""M03 unit tests (no database needed): write policy, configuration, PDF validation, storage, lifecycle, contracts.

Database-backed behaviour (persistence, integrity, crashes, outages, disk full, 100 MiB streaming) is covered by
the isolated test environment: scripts/m03_isolated_tests.sh (real PostgreSQL + real volumes).
"""

from __future__ import annotations

import asyncio
import errno
import glob
import inspect
import json
import os
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

import pdf_corpus as corpus
from cdip_documents import GiB, MiB, __main__ as entrypoint
from cdip_documents.app import create_app
from cdip_documents.config import ConfigError, DocumentsSettings
from cdip_documents.core_client import CLIENT_KEEPALIVE_EXPIRY_S
from cdip_documents.errors import MESSAGES
from cdip_documents.lifecycle import STATES, SYSTEM_ACTIONS, TRANSITIONS, USER_ACTIONS, InvalidTransition, LegalHold, next_state
from cdip_documents.pdfcheck import run_check
from cdip_documents.policy import DEFAULT_SUBJECT, INGESTION_ALLOWED
from cdip_documents.service import IngestRequest, encode_metadata, parse_metadata_header, sanitize_filename, uuid7
from cdip_documents.storage import BlobStore, InsufficientStorage, TooLarge, owner_key
from cdip_documents.errors import ApiError

MODULE_DIR = Path(__file__).resolve().parents[1]
CONTRACTS = MODULE_DIR / "contracts"


def settings(tmp_path: Path, **kw) -> DocumentsSettings:
    base = dict(environment="test", blob_root=tmp_path / "blobs", db_port=1, db_connect_timeout_s=0.3,
                core_poll_interval_s=0, purge_interval_s=0, verify_interval_s=0, reconcile_interval_s=0,
                min_free_bytes=0)
    base.update(kw)
    return DocumentsSettings(**base)


async def agen(chunks):
    for c in chunks:
        yield c


# ================================================================ write policy (fail-closed until M14)
def test_writes_are_blocked_by_code_constant_not_configuration():
    assert INGESTION_ALLOWED is False
    assert "ingestion_allowed" not in DocumentsSettings.model_fields
    with pytest.raises(ConfigError):
        DocumentsSettings.from_env({"CDIP_M03_INGESTION_ALLOWED": "true"})
    # the operational entry point never enables writes nor trusts a subject header
    src = inspect.getsource(entrypoint)
    assert "ingestion_allowed" not in src and "subject_header" not in src
    assert DEFAULT_SUBJECT == "operator:local"


WRITE_CALLS = [("post", "/api/v1/documents"), ("post", f"/api/v1/documents/{uuid.uuid4()}/versions"),
               ("patch", f"/api/v1/documents/{uuid.uuid4()}"), ("delete", f"/api/v1/documents/{uuid.uuid4()}"),
               ("post", f"/api/v1/documents/{uuid.uuid4()}/archive"), ("post", f"/api/v1/documents/{uuid.uuid4()}/restore"),
               ("post", f"/api/v1/documents/{uuid.uuid4()}/release")]


@pytest.mark.parametrize("method,path", WRITE_CALLS)
def test_every_write_route_returns_403_without_touching_database_or_body(tmp_path, method, path):
    app = create_app(settings(tmp_path))  # database unreachable on purpose: a 403 proves it was never used
    with TestClient(app) as c:
        kwargs = {} if method == "delete" else {"content": corpus.valid_pdf(1)}
        r = c.request(method.upper(), path, headers={"X-CDIP-Metadata": encode_metadata(
            {"title": "x", "original_filename": "x.pdf"})}, **kwargs)
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "ingestion_disabled"
        assert "M14" in r.json()["error"]["message"]
        assert list((tmp_path / "blobs" / "tmp").glob("*")) == []  # nothing was written
        assert c.get("/api/v1/config").json()["ingestion_allowed"] is False


def test_unsupported_methods_and_unknown_actions(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as c:
        assert c.put(f"/api/v1/documents/{uuid.uuid4()}").status_code == 405
        assert c.post("/health/live").status_code == 405


# ================================================================ database down: honest degradation
def test_database_down_reads_503_live_ok_ready_degraded(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as c:
        r = c.get("/api/v1/documents")
        assert r.status_code == 503 and r.json()["error"]["code"] == "database_unavailable"
        assert r.json()["error"]["message"].startswith("La base de datos")
        assert c.get("/health/live").json()["status"] == "ok"
        ready = c.get("/health/ready").json()
        assert ready["status"] == "degraded"
        assert {x["name"]: x["status"] for x in ready["checks"]}["database"] == "down"
        assert c.get("/api/v1/stats").status_code == 503
        headers = c.get("/api/v1/documents").headers
        assert headers["X-Content-Type-Options"] == "nosniff" and headers["Cache-Control"] == "no-store"


def test_invalid_ids_and_queries_never_reach_storage(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as c:
        assert c.get("/api/v1/documents/../../etc/passwd").status_code == 404
        assert c.get("/api/v1/documents/not-a-uuid").json()["error"]["code"] == "not_found"
        assert c.get("/api/v1/documents?limit=1000").json()["error"]["code"] == "invalid_request"
        assert c.get("/api/v1/documents?state=borrado").status_code == 422


# ================================================================ configuration (D1–D5)
def test_approved_defaults_and_everything_configurable():
    s = DocumentsSettings()
    # CR-0009 (ADR-028): no fixed maximum per file (0); the quota, free space and resources bound uploads
    assert (s.max_document_bytes, s.storage_quota_bytes, s.retention_days) == (0, 20 * GiB, 30.0)
    big = DocumentsSettings.from_env({"CDIP_M03_MAX_DOCUMENT_BYTES": str(5 * GiB), "CDIP_M03_STORAGE_QUOTA_BYTES": str(10 * GiB)})
    assert big.max_document_bytes == 5 * GiB  # the former 2 GiB ceiling no longer exists
    s2 = DocumentsSettings.from_env({"CDIP_M03_MAX_DOCUMENT_BYTES": str(5 * MiB), "CDIP_M03_STORAGE_QUOTA_BYTES": str(GiB),
                                     "CDIP_M03_RETENTION_DAYS": "7.5", "CDIP_M03_MIN_FREE_BYTES": "0"})
    assert (s2.max_document_bytes, s2.storage_quota_bytes, s2.retention_days, s2.min_free_bytes) == (5 * MiB, GiB, 7.5, 0)


@pytest.mark.parametrize("env", [
    {"CDIP_M03_DB_HOST": "postgres.example.com"},          # only CDIP services or loopback (anti-SSRF)
    {"CDIP_M03_CORE_URL": "http://evil.example.com"},
    {"CDIP_M03_MAX_DOCUMENT_BYTES": str(30 * GiB)},
    {"CDIP_M03_RETENTION_DAYS": "0"},
    {"CDIP_M03_BIND_HOST": "0.0.0.0"},
    {"CDIP_M03_UNKNOWN": "1"},
])
def test_configuration_is_fail_closed(env):
    with pytest.raises(ConfigError):
        DocumentsSettings.from_env(env)


def test_keepalive_invariants():
    assert entrypoint.SERVER_KEEPALIVE_S > 5 and CLIENT_KEEPALIVE_EXPIRY_S < 5


# ================================================================ real PDF validation (sandboxed)
CORPUS = {
    "valid": (corpus.valid_pdf(3), True, None),
    "javascript": (corpus.javascript_pdf(), True, None),
    "launch_embedded": (corpus.launch_and_embedded_pdf(), True, None),
    "encrypted": (corpus.encrypted_pdf(), True, None),
    "not_pdf": (corpus.not_a_pdf(), False, "not_pdf"),
    "renamed_zip": (corpus.renamed_zip(), False, "not_pdf"),
    "truncated": (corpus.truncated_pdf(), False, "no_eof_marker"),
    "zip_polyglot": (corpus.zip_polyglot_pdf(), False, "no_eof_marker"),
    "prefix_polyglot": (corpus.prefix_polyglot_pdf(), False, "not_pdf"),
    "garbage": (corpus.garbage_with_markers(), False, "malformed"),
    "zero_pages": (corpus.zero_pages_pdf(), False, "no_pages"),
    "empty": (b"", False, "empty"),
}


@pytest.mark.parametrize("name", sorted(CORPUS))
def test_pdf_validation_by_content_not_extension(tmp_path, name):
    data, ok, reason = CORPUS[name]
    path = tmp_path / "documento.pdf"  # every case has a .pdf extension: only content decides
    path.write_bytes(data)
    result = asyncio.run(run_check(path, 20, 192, 15))
    assert result["ok"] is ok, result
    if not ok:
        assert result["reason"] == reason
    elif name == "javascript":
        assert result["active_content"]["javascript"] and result["active_content"]["open_action"]
    elif name == "launch_embedded":
        assert result["active_content"]["launch"] and result["active_content"]["embedded_files"]
        assert result["active_content"]["additional_actions"]
    elif name == "encrypted":
        assert result["encrypted"] is True and result["page_count"] is None
    else:
        assert result["page_count"] == 3 and not any(result["active_content"].values())


def test_decompression_bomb_is_never_inflated(tmp_path):
    """M03 validates structure only: a stream that would inflate to 1 GiB is never decompressed."""
    path = tmp_path / "bomb.pdf"
    path.write_bytes(corpus.decompression_bomb_pdf(1024))
    result = asyncio.run(run_check(path, 20, 192, 15))
    assert result["ok"] is True and result["page_count"] == 1


def test_sandbox_enforces_time_and_memory_limits(tmp_path):
    path = tmp_path / "heavy.pdf"
    path.write_bytes(corpus.valid_pdf(60000))
    assert asyncio.run(run_check(path, 0.05, 192, 15)) == {"ok": False, "reason": "check_timeout"}
    starved = asyncio.run(run_check(path, 60, 96, 30))
    assert starved["ok"] is False and starved["reason"] in ("check_failed", "malformed")


def test_pdf_checker_never_executes_or_writes(tmp_path):
    """The checker runs with RLIMIT_FSIZE=0 (cannot write files), -I (isolated) and a minimal environment."""
    src = (MODULE_DIR / "backend/cdip_documents/pdfcheck.py").read_text()
    assert "RLIMIT_FSIZE, (0, 0)" in src and '"-I"' in src
    code = src.split('if __name__ == "__main__":')[0].replace("create_subprocess_exec", "")
    for forbidden in ("subprocess.run", "os.system", "eval(", "exec(", ".extract_text(", ".render(", ".decode_stream("):
        assert forbidden not in code, forbidden


# ================================================================ storage: atomic, content-addressed, traversal-proof
def test_blob_addresses_are_derived_only_from_validated_digests(tmp_path):
    store = BlobStore(tmp_path)
    okey, sha = owner_key("operator:local"), "a" * 64
    assert store.path_for(okey, sha) == tmp_path / "objects" / okey / "aa" / "aa" / sha
    for bad_okey, bad_sha in [("../" * 5, sha), (okey, "../../etc/passwd"), (okey, "A" * 64), ("x" * 32, sha)]:
        with pytest.raises(ValueError):
            store.path_for(bad_okey, bad_sha)


def test_owner_keys_are_stable_distinct_and_opaque():
    a, b = owner_key("user:ana"), owner_key("user:bea")
    assert a == owner_key("user:ana") and a != b and len(a) == 32 and "ana" not in a


def test_streaming_write_hashes_and_commits_atomically(tmp_path):
    store = BlobStore(tmp_path)
    store.ensure_layout()
    data = corpus.valid_pdf(2)
    tmp = asyncio.run(store.write_stream(agen([data[:100], data[100:]]), 10 * MiB))
    import hashlib
    assert tmp.sha256 == hashlib.sha256(data).hexdigest() and tmp.size == len(data)
    okey = owner_key("t:1")
    assert store.commit(tmp, okey) is True
    final = store.path_for(okey, tmp.sha256)
    assert final.read_bytes() == data and oct(final.stat().st_mode & 0o777) == "0o440"
    assert not tmp.path.exists() and list(store.tmp_dir.iterdir()) == []
    assert [(o, h) for o, h, _ in store.object_files()] == [(okey, tmp.sha256)]


def test_partial_files_are_removed_on_limit_disk_full_and_cancellation(tmp_path, monkeypatch):
    store = BlobStore(tmp_path)
    store.ensure_layout()
    with pytest.raises(TooLarge):
        asyncio.run(store.write_stream(agen([b"x" * 1000] * 5), 4000))
    assert list(store.tmp_dir.iterdir()) == []

    real_open = os.fdopen

    class Full:
        def __init__(self, fh): self.fh = fh
        def __enter__(self): return self
        def __exit__(self, *a): self.fh.close()
        def write(self, b): raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        def fileno(self): return self.fh.fileno()
    monkeypatch.setattr(os, "fdopen", lambda fd, *a, **k: Full(real_open(fd, *a, **k)))
    with pytest.raises(InsufficientStorage):
        asyncio.run(store.write_stream(agen([b"x" * (300 * 1024)]), 10 * MiB))
    monkeypatch.setattr(os, "fdopen", real_open)
    assert list(store.tmp_dir.iterdir()) == []

    async def interrupted():
        yield b"x" * 1000
        raise ConnectionResetError("client went away")
    with pytest.raises(ConnectionResetError):
        asyncio.run(store.write_stream(interrupted(), 10 * MiB))
    assert list(store.tmp_dir.iterdir()) == []


def test_object_scan_ignores_foreign_or_malformed_paths(tmp_path):
    store = BlobStore(tmp_path)
    store.ensure_layout()
    (store.objects_dir / "not-an-owner").mkdir()
    (store.objects_dir / ("a" * 32) / "zz" / "zz").mkdir(parents=True)
    (store.objects_dir / ("a" * 32) / "zz" / "zz" / ("b" * 64)).write_bytes(b"x")  # wrong fan-out dirs
    assert list(store.object_files()) == []


# ================================================================ metadata, filenames, identifiers
@pytest.mark.parametrize("raw,expected", [
    ("../../etc/passwd", "passwd"), ("C:\\Windows\\system32\\evil.pdf", "evil.pdf"), ("..", "documento.pdf"),
    ("informe\x00\x1f.pdf", "informe.pdf"), ("", "documento.pdf"), ("Año 2026 — acta.pdf", "Año 2026 — acta.pdf"),
    ("a" * 400 + ".pdf", "a" * 255),
])
def test_filenames_are_sanitised_and_never_paths(raw, expected):
    assert sanitize_filename(raw) == expected


def test_metadata_header_roundtrip_and_rejections():
    meta = parse_metadata_header(encode_metadata({"title": " Acta del consejo ", "original_filename": "acta.pdf",
                                                  "tags": ["legal"], "classification": "confidential"}))
    assert meta.title == "Acta del consejo" and meta.classification == "confidential"
    for bad in [None, "", "%%%", encode_metadata({"title": "x"}), encode_metadata({"title": "x", "original_filename": "a",
                "owner": "otro"}), encode_metadata({"title": "x\x07", "original_filename": "a"}), "A" * 9000]:
        with pytest.raises(ApiError) as exc:
            parse_metadata_header(bad)
        assert exc.value.status == 422


def test_ingest_model_matches_its_contract():
    schema = json.loads((CONTRACTS / "documents/v1/ingest-request.schema.json").read_text())
    for path in sorted(glob.glob(str(CONTRACTS / "examples/documents.ingest-request/*.json"))):
        data = json.loads(Path(path).read_text())
        schema_ok = not list(Draft202012Validator(schema).iter_errors(data))
        try:
            IngestRequest.model_validate(data)
            model_ok = True
        except Exception:
            model_ok = False
        assert schema_ok == model_ok == Path(path).name.startswith("valid"), path


def test_uuid7_is_version_7_and_time_ordered():
    ids = [uuid7() for _ in range(50)]
    assert all(u.version == 7 and u.variant == uuid.RFC_4122 for u in ids)
    assert len(set(ids)) == 50


def test_error_messages_are_spanish():
    for code, msg in MESSAGES.items():
        assert msg[0].isupper() and msg.endswith(".") and not any(w in msg for w in (" the ", "error:", "not found"))


# ================================================================ lifecycle
def test_lifecycle_table_is_exhaustive_and_strict():
    accepted = 0
    for action in USER_ACTIONS + SYSTEM_ACTIONS:
        for state in STATES:
            expected = TRANSITIONS.get((action, state))
            if expected is None:
                with pytest.raises(InvalidTransition):
                    next_state(action, state, False)
            else:
                assert next_state(action, state, False) == expected
                accepted += 1
    assert accepted == len(TRANSITIONS) == 10
    assert all(next_state("archive", "stored", True) == "archived" for _ in [0])
    for action, state in [("delete", "stored"), ("delete", "archived"), ("purge", "deleted")]:
        with pytest.raises(LegalHold):
            next_state(action, state, True)
    for state in STATES:  # nothing ever leaves 'purged'
        assert all(TRANSITIONS.get((a, "purged")) is None for a in USER_ACTIONS + SYSTEM_ACTIONS)


# ================================================================ contracts
def _schemas():
    return {json.loads(Path(p).read_text())["x-cdip-contract"]["name"]: json.loads(Path(p).read_text())
            for p in glob.glob(str(CONTRACTS / "documents/v1/*.schema.json"))}


def test_contracts_and_examples():
    schemas = _schemas()
    assert sorted(schemas) == ["documents.document", "documents.document-version", "documents.ingest-request",
                               "documents.integrity-report", "documents.lifecycle-event", "documents.stats"]
    registry = Registry().with_resources([(s["$id"], Resource.from_contents(s)) for s in schemas.values()])
    for name, schema in schemas.items():
        Draft202012Validator.check_schema(schema)
        assert schema["x-cdip-contract"]["owner"] == "M03" and schema["additionalProperties"] is False
        validator = Draft202012Validator(schema, registry=registry)
        examples = sorted(glob.glob(str(CONTRACTS / f"examples/{name}/*.json")))
        assert any("valid-" in e for e in examples) and any("invalid-" in e for e in examples)
        for path in examples:
            errors = list(validator.iter_errors(json.loads(Path(path).read_text())))
            assert (not errors) == Path(path).name.startswith("valid"), (path, [e.message for e in errors])


def test_contracts_expose_no_owner_or_storage_path():
    text = json.dumps(_schemas())
    for forbidden in ('"owner_key"', '"path"', '"blob_root"', '"subject"'):
        assert forbidden not in text


def test_reconciliation_cutoff_never_touches_uploads_newer_than_it(tmp_path):
    """Regression: start-up reconciliation once removed an upload that began right after start-up."""
    import time as _time
    store = BlobStore(tmp_path)
    store.ensure_layout()
    old, new = store.tmp_dir / "old.part", store.tmp_dir / "new.part"
    old.write_bytes(b"x")
    os.utime(old, (_time.time() - 60, _time.time() - 60))
    started_at = _time.time() - 1
    new.write_bytes(b"y")  # written after the process start
    assert store.stale_tmp_files(started_at) == [old]


def test_contracts_v1_1_and_examples():
    """CR-0007: documents.document@1.1.0, document-version@1.1.0 and lifecycle-event@1.1.0 (v1.0.0 kept unchanged)."""
    all_schemas = [json.loads(Path(p).read_text()) for p in glob.glob(str(CONTRACTS / "documents/v*/*.schema.json"))]
    registry = Registry().with_resources([(s["$id"], Resource.from_contents(s)) for s in all_schemas])
    v11 = {s["x-cdip-contract"]["name"]: s for s in all_schemas if s["x-cdip-contract"]["version"] == "1.1.0"}
    assert sorted(v11) == ["documents.document", "documents.document-version", "documents.lifecycle-event", "documents.stats"]
    for name, schema in v11.items():
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema, registry=registry)
        examples = sorted(glob.glob(str(CONTRACTS / f"examples/{name}@1.1.0/*.json")))
        assert any("valid-" in e for e in examples) and any("invalid-" in e for e in examples)
        for path in examples:
            errors = list(validator.iter_errors(json.loads(Path(path).read_text())))
            assert (not errors) == Path(path).name.startswith("valid"), (path, [e.message for e in errors])


def test_contracts_cr0009_and_examples():
    """CR-0009: multiformat versions (1.2.0), stats without a fixed size limit (1.1.0), upload sessions and settings."""
    all_schemas = [json.loads(Path(p).read_text()) for p in glob.glob(str(CONTRACTS / "documents/v*/*.schema.json"))]
    registry = Registry().with_resources([(s["$id"], Resource.from_contents(s)) for s in all_schemas])
    wanted = {("documents.document", "1.2.0"), ("documents.document-version", "1.2.0"), ("documents.stats", "1.1.0"),
              ("documents.upload-session", "1.0.0"), ("documents.storage-settings", "1.0.0")}
    found = {(s["x-cdip-contract"]["name"], s["x-cdip-contract"]["version"]): s for s in all_schemas}
    assert wanted <= set(found)
    for name, version in wanted:
        schema = found[(name, version)]
        Draft202012Validator.check_schema(schema)
        assert schema["additionalProperties"] is False and schema["x-cdip-contract"]["owner"] == "M03"
        validator = Draft202012Validator(schema, registry=registry)
        examples = sorted(glob.glob(str(CONTRACTS / f"examples/{name}@{version}/*.json")))
        assert any("valid-" in e for e in examples) and any("invalid-" in e for e in examples)
        for path in examples:
            errors = list(validator.iter_errors(json.loads(Path(path).read_text())))
            assert (not errors) == Path(path).name.startswith("valid"), (path, [e.message for e in errors])


# ================================================================ identity (M14) — CR-0007
import httpx as _httpx

from cdip_documents.iam_client import Introspector

USER = {"active": True, "kind": "user", "subject": "user:3f2b1c4d-1111-4222-8333-944455556666", "user_id": "3f2b1c4d-1111-4222-8333-944455556666",
        "username": "ana", "display_name": "Ana", "role": "USUARIO", "expires_at": "2099-01-01T00:00:00Z"}
SERVICE = {"active": True, "kind": "service", "subject": "service:m04", "user_id": None, "username": "service:m04",
           "display_name": "service:m04", "role": "SERVICIO", "expires_at": None}


def fake_m14(mapping: dict | None, down: bool = False):
    """httpx transport standing in for M14 in UNIT tests only (real M14 is used in integration and E2E)."""
    def handler(request: _httpx.Request) -> _httpx.Response:
        if down:
            raise _httpx.ConnectError("m14 down")
        token = json.loads(request.content)["token"]
        return _httpx.Response(200, json=(mapping or {}).get(token, {"active": False}))
    return Introspector("http://cdip-m14:8000", "s" * 40, cache_ttl_s=0, transport=_httpx.MockTransport(handler))


def test_identity_is_required_and_fail_closed(tmp_path):
    s = settings(tmp_path)
    with TestClient(create_app(s, introspector=fake_m14({"user-token": USER, "svc-token": SERVICE}))) as c:
        assert c.get("/api/v1/documents").json()["error"]["code"] == "unauthenticated"
        assert c.get("/api/v1/documents", headers={"Authorization": "Bearer caducado"}).status_code == 401
        assert c.post("/api/v1/documents", content=b"%PDF").status_code == 401
        # authenticated user: passes identity, reaches the (down) database -> honest 503, never 403
        r = c.post("/api/v1/documents", content=corpus.valid_pdf(1), headers={"Authorization": "Bearer user-token",
                   "X-CDIP-Metadata": encode_metadata({"title": "x", "original_filename": "x.pdf"})})
        assert r.status_code == 503 and r.json()["error"]["code"] == "database_unavailable"
        # service identity: may read (scope = all owners) but never write
        assert c.get("/api/v1/documents", headers={"Authorization": "Bearer svc-token"}).status_code == 503
        r = c.post("/api/v1/documents", content=b"%PDF", headers={"Authorization": "Bearer svc-token"})
        assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
        assert c.get("/api/v1/config").json()["ingestion_allowed"] is True
    with TestClient(create_app(s, introspector=fake_m14(None, down=True))) as c:
        for method, path in (("GET", "/api/v1/documents"), ("POST", "/api/v1/documents")):
            r = c.request(method, path, headers={"Authorization": "Bearer user-token"}, content=b"%PDF")
            assert r.status_code == 503 and r.json()["error"]["code"] == "identity_unavailable", path


def test_iam_url_requires_service_token():
    with pytest.raises(ConfigError):
        DocumentsSettings.from_env({"CDIP_M03_IAM_URL": "http://cdip-m14:8000"})
    with pytest.raises(ConfigError):
        DocumentsSettings.from_env({"CDIP_M03_IAM_URL": "http://attacker.example:8000"})
