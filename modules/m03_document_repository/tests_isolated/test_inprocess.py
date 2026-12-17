"""M03 integration tests with REAL PostgreSQL (cdip-m03-test-db) and REAL file systems, inside the isolated
test environment (scripts/m03_isolated_tests.sh). The app runs in-process under uvicorn with writes enabled
explicitly (create_app(..., ingestion_allowed=True)); the operational deployment is never involved.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import socket
import threading
import time
import uuid
from pathlib import Path

import asyncpg
import httpx
import pytest
import uvicorn
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

import pdf_corpus as corpus
from cdip_documents import MiB
from cdip_documents.app import create_app
from cdip_documents.config import DocumentsSettings
from cdip_documents.db import Database, MigrationError
from cdip_documents.service import SimulatedCrash, encode_metadata
from cdip_documents.storage import owner_key

DB_PASSWORD = Path(os.environ["M03_TEST_DB_PASSWORD_FILE"]).read_text().strip()
ADMIN_PASSWORD = Path(os.environ["M03_TEST_DB_ADMIN_PASSWORD_FILE"]).read_text().strip()
BLOBS = Path(os.environ.get("M03_TEST_BLOBS", "/blobs"))
FULLFS = Path(os.environ.get("M03_TEST_FULLFS", "/fullfs"))
CONTRACTS = Path(os.environ.get("M03_CONTRACTS", "/module/contracts"))
SUBJECT_HEADER = "X-CDIP-Test-Subject"
SCHEMAS = {json.loads(p.read_text())["x-cdip-contract"]["name"]: json.loads(p.read_text())
           for p in sorted((CONTRACTS / "documents").glob("v*/*.schema.json"))}  # latest version wins (v1 < v1.1)
REGISTRY = Registry().with_resources([(s["$id"], Resource.from_contents(s)) for s in SCHEMAS.values()])


def conforms(name: str, payload) -> list[str]:
    return [e.message for e in Draft202012Validator(SCHEMAS[name], registry=REGISTRY).iter_errors(payload)]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def make_settings(blob_root: Path, **kw) -> DocumentsSettings:
    base = dict(environment="test", db_host="cdip-m03-test-db", db_password=DB_PASSWORD, blob_root=blob_root,
                core_poll_interval_s=0, purge_interval_s=0, verify_interval_s=0, reconcile_interval_s=0,
                min_free_bytes=0, log_level="WARNING", port=free_port())
    base.update(kw)
    return DocumentsSettings(**base)


def fresh_settings(blob_root: Path, **kw) -> DocumentsSettings:
    """Own database + own blob root: an instance never reconciles against another instance's files."""
    name = f"cdip_m03_t{uuid.uuid4().hex[:10]}"

    async def create():
        a = await admin_conn()
        try:
            await a.execute(f"CREATE DATABASE {name}")
            await a.execute(f"REVOKE ALL ON DATABASE {name} FROM PUBLIC")
            await a.execute(f"GRANT CONNECT ON DATABASE {name} TO cdip_m03_app")
        finally:
            await a.close()
        b = await asyncpg.connect(host="cdip-m03-test-db", user="cdip_m03_admin", password=ADMIN_PASSWORD, database=name)
        try:
            await b.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
            await b.execute("CREATE SCHEMA cdip_m03 AUTHORIZATION cdip_m03_app")
        finally:
            await b.close()
    asyncio.run(create())
    return make_settings(blob_root, db_name=name, **kw)


class Served:
    def __init__(self, settings: DocumentsSettings, app=None):
        self.app = app or create_app(settings, ingestion_allowed=True, subject_header=SUBJECT_HEADER)
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=settings.port, log_level="error",
                                                    lifespan="on", timeout_keep_alive=75))
        self.loop = asyncio.new_event_loop()  # exposed so a test can run repository coroutines on the server loop
        self.thread = threading.Thread(target=self.loop.run_until_complete, args=(self.server.serve(),), daemon=True)
        self.url = f"http://127.0.0.1:{settings.port}"

    def __enter__(self):
        self.thread.start()
        deadline = time.time() + 20
        while not self.server.started and time.time() < deadline:
            time.sleep(0.05)
        assert self.server.started
        deadline = time.time() + 30
        while time.time() < deadline:  # database connected + migrations applied
            if httpx.get(self.url + "/health/ready").json()["checks"][0]["status"] == "ok":
                return self
            time.sleep(0.3)
        raise AssertionError("database not ready")

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(timeout=20)

    @property
    def repo(self):
        return self.app.state.repo


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    root = BLOBS / f"inproc-{uuid.uuid4().hex[:8]}"
    s = make_settings(root)
    with Served(s) as served:
        yield served


def subject() -> str:
    return f"user:{uuid.uuid4().hex[:12]}"


def upload(base: str, who: str, data: bytes, title="Documento", filename="doc.pdf", **extra):
    meta = {"title": title, "original_filename": filename}
    meta.update(extra.pop("meta", {}))
    headers = {SUBJECT_HEADER: who, "X-CDIP-Metadata": encode_metadata(meta), "Content-Type": "application/pdf"}
    headers.update(extra.pop("headers", {}))
    return httpx.post(base + "/api/v1/documents", content=data, headers=headers, timeout=120, **extra)


def get(base: str, who: str, path: str, **kw):
    return httpx.get(base + path, headers={SUBJECT_HEADER: who}, timeout=120, **kw)


async def admin_conn():
    return await asyncpg.connect(host="cdip-m03-test-db", user="cdip_m03_admin", password=ADMIN_PASSWORD, database="cdip_m03")


async def app_conn(database="cdip_m03"):
    return await asyncpg.connect(host="cdip-m03-test-db", user="cdip_m03_app", password=DB_PASSWORD, database=database,
                                 server_settings={"search_path": "cdip_m03"})


# ================================================================ persistence and integrity round trip
def test_upload_persists_and_reads_back_byte_identical(srv):
    who, data = subject(), corpus.valid_pdf(3, "roundtrip")
    r = upload(srv.url, who, data, title="Informe técnico", filename="../../etc/informe.pdf",
               meta={"tags": ["técnico"], "classification": "confidential"},
               headers={"X-Content-SHA256": hashlib.sha256(data).hexdigest()})
    assert r.status_code == 201, r.text
    doc = r.json()
    assert conforms("documents.document", doc) == []
    assert doc["state"] == "stored" and doc["current"]["sha256"] == hashlib.sha256(data).hexdigest()
    assert doc["current"]["original_filename"] == "informe.pdf"  # traversal stripped, display only
    assert doc["current"]["page_count"] == 3 and r.headers["X-CDIP-Content-Reused"] == "false"
    content = get(srv.url, who, f"/api/v1/documents/{doc['id']}/versions/1/content")
    assert content.status_code == 200 and content.content == data
    assert content.headers["ETag"] == f'"sha256:{doc["current"]["sha256"]}"'
    assert content.headers["Content-Security-Policy"].startswith("sandbox")
    assert "attachment" in content.headers["Content-Disposition"]
    rep = get(srv.url, who, f"/api/v1/documents/{doc['id']}/integrity").json()
    assert rep["status"] == "ok" and conforms("documents.integrity-report", rep) == []
    # on disk: content-addressed path under the owner's opaque key, read-only file
    path = Path(srv.repo.store.path_for(owner_key(who), doc["current"]["sha256"]))
    assert path.read_bytes() == data and "etc" not in str(path) and "informe" not in str(path)


def test_checksum_mismatch_and_invalid_pdfs_are_rejected_without_traces(srv):
    who = subject()
    before = srv.repo.store.disk_usage()
    r = upload(srv.url, who, corpus.valid_pdf(1, "sum"), headers={"X-Content-SHA256": "0" * 64})
    assert r.status_code == 422 and r.json()["error"]["code"] == "checksum_mismatch"
    for data, reason in [(corpus.not_a_pdf(), "not_pdf"), (corpus.zip_polyglot_pdf(), "no_eof_marker"),
                         (corpus.truncated_pdf(), "no_eof_marker"), (corpus.renamed_zip(), "not_pdf"), (b"", "empty")]:
        r = upload(srv.url, who, data, filename="parece.pdf")
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_pdf"
        assert r.json()["error"]["detail"] == reason
    assert get(srv.url, who, "/api/v1/documents").json()["items"] == []
    assert srv.repo.store.disk_usage() == before and list(srv.repo.store.tmp_dir.iterdir()) == []


def test_active_content_is_reported_never_executed(srv):
    who = subject()
    r = upload(srv.url, who, corpus.javascript_pdf())
    assert r.status_code == 201
    ac = r.json()["current"]["active_content"]
    assert ac["javascript"] and ac["open_action"]
    r = upload(srv.url, who, corpus.launch_and_embedded_pdf())
    assert r.json()["current"]["active_content"]["launch"] and r.json()["current"]["active_content"]["embedded_files"]


def test_size_limit_is_enforced_while_streaming(tmp_path):
    with Served(fresh_settings(BLOBS / f"limit-{uuid.uuid4().hex[:6]}", max_document_bytes=64 * 1024,
                              storage_quota_bytes=10 * MiB)) as s:
        who = subject()

        def body():  # chunked, no Content-Length: the limit must be enforced during streaming
            data = corpus.large_valid_pdf(200 * 1024)
            for i in range(0, len(data), 16384):
                yield data[i:i + 16384]
        r = httpx.post(s.url + "/api/v1/documents", content=body(), headers={
            SUBJECT_HEADER: who, "X-CDIP-Metadata": encode_metadata({"title": "x", "original_filename": "x.pdf"})})
        assert r.status_code == 413 and r.json()["error"]["code"] == "too_large"
        r = upload(s.url, who, corpus.large_valid_pdf(200 * 1024))  # with Content-Length: rejected before reading
        assert r.status_code == 413
        assert list(s.repo.store.tmp_dir.iterdir()) == []


# ================================================================ duplicates scoped per owner
def test_duplicates_detected_per_owner_never_across_owners(srv):
    ana, bea, data = subject(), subject(), corpus.valid_pdf(2, "dedup")
    a1, a2 = upload(srv.url, ana, data), upload(srv.url, ana, data, title="Copia")
    assert a1.headers["X-CDIP-Content-Reused"] == "false" and a2.headers["X-CDIP-Content-Reused"] == "true"
    assert a1.json()["id"] != a2.json()["id"]
    b1 = upload(srv.url, bea, data)  # same bytes, other owner: no signal about ana's content
    assert b1.headers["X-CDIP-Content-Reused"] == "false"
    sha = hashlib.sha256(data).hexdigest()
    assert srv.repo.store.exists(owner_key(ana), sha) and srv.repo.store.exists(owner_key(bea), sha)

    async def refs():
        c = await app_conn()
        try:
            return {r["owner_key"]: r["ref_count"] for r in await c.fetch("SELECT owner_key, ref_count FROM blobs WHERE sha256 = $1", sha)}
        finally:
            await c.close()
    assert asyncio.run(refs()) == {owner_key(ana): 2, owner_key(bea): 1}
    # owner isolation on every read path
    doc_a = a1.json()["id"]
    assert get(srv.url, bea, f"/api/v1/documents/{doc_a}").status_code == 404
    assert get(srv.url, bea, f"/api/v1/documents/{doc_a}/versions/1/content").status_code == 404
    assert get(srv.url, bea, f"/api/v1/documents/{doc_a}/integrity").status_code == 404
    assert [d["id"] for d in get(srv.url, bea, "/api/v1/documents").json()["items"]] == [b1.json()["id"]]
    assert all(e["document_id"] != doc_a for e in get(srv.url, bea, "/api/v1/events").json()["items"])


def test_concurrent_identical_uploads_are_consistent(srv):
    who, data = subject(), corpus.valid_pdf(1, "concurrent")

    async def burst():
        async with httpx.AsyncClient(timeout=120) as c:
            meta = encode_metadata({"title": "c", "original_filename": "c.pdf"})
            return await asyncio.gather(*[c.post(srv.url + "/api/v1/documents", content=data,
                                                 headers={SUBJECT_HEADER: who, "X-CDIP-Metadata": meta}) for _ in range(8)])
    responses = asyncio.run(burst())
    assert [r.status_code for r in responses] == [201] * 8
    assert sum(r.headers["X-CDIP-Content-Reused"] == "true" for r in responses) == 7
    assert len(get(srv.url, who, "/api/v1/documents?limit=50").json()["items"]) == 8
    assert get(srv.url, who, "/api/v1/stats").status_code == 200
    assert httpx.get(srv.url + "/api/v1/consistency", headers={SUBJECT_HEADER: "user:operador"}).json()["consistent"] is True


# ================================================================ versions, lifecycle, retention, events, audit
def test_versions_lifecycle_legal_hold_and_events(srv):
    who = subject()
    doc = upload(srv.url, who, corpus.valid_pdf(1, "v1"), meta={"legal_hold": True}).json()
    did = doc["id"]
    v2 = httpx.post(f"{srv.url}/api/v1/documents/{did}/versions?filename=v2.pdf", content=corpus.valid_pdf(2, "v2"),
                    headers={SUBJECT_HEADER: who}).json()
    assert v2["current_version"] == 2 and v2["current"]["page_count"] == 2
    versions = get(srv.url, who, f"/api/v1/documents/{did}/versions").json()["items"]
    assert [v["version"] for v in versions] == [1, 2] and all(conforms("documents.document-version", v) == [] for v in versions)
    assert get(srv.url, who, f"/api/v1/documents/{did}/versions/1/content").content == corpus.valid_pdf(1, "v1")

    def act(action, method="POST"):
        return httpx.request(method, f"{srv.url}/api/v1/documents/{did}" + ("" if method == "DELETE" else f"/{action}"),
                             headers={SUBJECT_HEADER: who})
    assert act("delete", "DELETE").json()["error"]["code"] == "legal_hold"
    assert act("restore").json()["error"]["code"] == "invalid_transition"
    assert act("archive").json()["state"] == "archived"
    nv = httpx.post(f"{srv.url}/api/v1/documents/{did}/versions", content=corpus.valid_pdf(1, "v3"), headers={SUBJECT_HEADER: who})
    assert nv.status_code == 409  # archived documents do not accept versions
    assert act("restore").json()["state"] == "stored"
    p = httpx.patch(f"{srv.url}/api/v1/documents/{did}", json={"legal_hold": False, "title": "Título nuevo"},
                    headers={SUBJECT_HEADER: who})
    assert p.json()["legal_hold"] is False and p.json()["title"] == "Título nuevo"
    deleted = act("delete", "DELETE").json()
    assert deleted["state"] == "deleted" and deleted["purge_after"] is not None
    assert act("restore").json()["state"] == "stored"
    events = get(srv.url, who, "/api/v1/events").json()["items"]
    assert [e["type"] for e in events] == ["document.stored", "document.version_added", "document.archived",
                                           "document.restored", "document.updated", "document.deleted", "document.restored"]
    assert all(conforms("documents.lifecycle-event", e) == [] for e in events)

    async def audit():
        c = await app_conn()
        try:
            return [r["action"] for r in await c.fetch("SELECT action FROM audit_log WHERE document_id = $1 ORDER BY seq", uuid.UUID(did))]
        finally:
            await c.close()
    acts = asyncio.run(audit())
    assert acts.count("document.transition_rejected") == 2 and acts[0] == "document.stored"


def test_retention_purges_content_and_keeps_tombstone(tmp_path):
    with Served(fresh_settings(BLOBS / f"ret-{uuid.uuid4().hex[:6]}", retention_days=1 / 86400)) as s:  # 1 second
        who, data = subject(), corpus.valid_pdf(1, "purge")
        did = upload(s.url, who, data).json()["id"]
        keep = upload(s.url, who, data, meta={"legal_hold": True}).json()["id"]  # same content, held
        sha = hashlib.sha256(data).hexdigest()
        assert httpx.delete(f"{s.url}/api/v1/documents/{did}", headers={SUBJECT_HEADER: who}).status_code == 200
        time.sleep(1.5)
        purged = asyncio.run(_purge(s))
        assert purged == 1
        doc = get(s.url, who, f"/api/v1/documents/{did}").json()
        assert doc["state"] == "purged" and doc["title"] == "" and doc["current"] is None
        assert conforms("documents.document", doc) == []
        assert get(s.url, who, f"/api/v1/documents/{did}/versions/1/content").status_code == 404
        assert s.repo.store.exists(owner_key(who), sha)  # still referenced by the held document
        httpx.patch(f"{s.url}/api/v1/documents/{keep}", json={"legal_hold": False}, headers={SUBJECT_HEADER: who})
        httpx.delete(f"{s.url}/api/v1/documents/{keep}", headers={SUBJECT_HEADER: who})
        time.sleep(1.5)
        assert asyncio.run(_purge(s)) == 1
        assert not s.repo.store.exists(owner_key(who), sha)  # last reference gone: content removed
        assert httpx.get(s.url + "/api/v1/consistency", headers={SUBJECT_HEADER: "user:operador"}).json()["consistent"] is True


async def _purge(s: Served) -> int:
    db = Database(s.repo.settings)  # own pool on this loop; same database, same rules
    from cdip_documents.service import Repository
    repo = Repository(s.repo.settings, db, s.repo.store)
    try:
        return await repo.purge_due("test-purge")
    finally:
        await db.close()


# ================================================================ corruption, missing files, repair
def test_corruption_is_detected_on_read_never_delivered_and_quarantined(srv):
    who, data = subject(), corpus.large_valid_pdf(3 * MiB, "corrupt")
    doc = upload(srv.url, who, data).json()
    did, sha = doc["id"], doc["current"]["sha256"]
    path = srv.repo.store.path_for(owner_key(who), sha)
    os.chmod(path, 0o640)
    raw = bytearray(path.read_bytes())
    raw[len(raw) // 2] ^= 0xFF  # flip one byte
    path.write_bytes(bytes(raw))
    received = bytearray()
    with pytest.raises(httpx.HTTPError):
        with httpx.stream("GET", f"{srv.url}/api/v1/documents/{did}/versions/1/content",
                          headers={SUBJECT_HEADER: who}, timeout=60) as r:
            for chunk in r.iter_bytes():
                received += chunk
    assert len(received) < len(data)  # the last chunk is held back: the corrupted file is never complete
    after = get(srv.url, who, f"/api/v1/documents/{did}").json()
    assert after["state"] == "quarantined" and after["current"]["integrity"] == "quarantined"
    assert get(srv.url, who, f"/api/v1/documents/{did}/versions/1/content").json()["error"]["code"] == "document_quarantined"
    rep = get(srv.url, who, f"/api/v1/documents/{did}/integrity").json()
    assert rep["status"] == "corrupted" and rep["computed_sha256"] != sha
    rel = httpx.post(f"{srv.url}/api/v1/documents/{did}/release", headers={SUBJECT_HEADER: who})
    assert rel.json()["error"]["code"] == "integrity_still_failing"
    types = [e["type"] for e in get(srv.url, who, "/api/v1/events").json()["items"]]
    assert "document.integrity_failed" in types and "document.quarantined" in types
    # repair: uploading the verified original content restores the blob; release then succeeds
    fix = upload(srv.url, who, data, title="Reparación")
    assert fix.status_code == 201 and fix.headers["X-CDIP-Content-Reused"] == "false"
    assert path.read_bytes() == data
    assert httpx.post(f"{srv.url}/api/v1/documents/{did}/release", headers={SUBJECT_HEADER: who}).json()["state"] == "stored"
    assert get(srv.url, who, f"/api/v1/documents/{did}/versions/1/content").content == data


def test_missing_file_and_periodic_verification(srv):
    who = subject()
    d1 = upload(srv.url, who, corpus.valid_pdf(1, "missing")).json()
    d2 = upload(srv.url, who, corpus.valid_pdf(1, "scrub")).json()
    okey = owner_key(who)
    srv.repo.store.path_for(okey, d1["current"]["sha256"]).unlink()
    r = get(srv.url, who, f"/api/v1/documents/{d1['id']}/versions/1/content")
    assert r.status_code == 409 and r.json()["error"]["code"] == "content_unavailable"
    assert get(srv.url, who, f"/api/v1/documents/{d1['id']}").json()["state"] == "quarantined"
    p2 = srv.repo.store.path_for(okey, d2["current"]["sha256"])
    os.chmod(p2, 0o640)
    p2.write_bytes(p2.read_bytes().replace(b"scrub", b"SCRUB"))

    async def scrub():
        db = Database(srv.repo.settings.model_copy(update={"verify_interval_s": 0.0}))
        from cdip_documents.service import Repository
        repo = Repository(db.settings, db, srv.repo.store)
        try:
            return await repo.verify_due("test-verify", limit=10000)
        finally:
            await db.close()
    result = asyncio.run(scrub())
    assert result["failed"] >= 1
    assert get(srv.url, who, f"/api/v1/documents/{d2['id']}").json()["state"] == "quarantined"
    report = httpx.get(srv.url + "/api/v1/consistency", headers={SUBJECT_HEADER: "user:operador"}).json()
    assert report["metadata_without_file"] == report["metadata_without_file_flagged"]


# ================================================================ crash between publishing content and commit
def test_crash_after_publish_leaves_orphan_that_reconciliation_removes(tmp_path):
    root = BLOBS / f"crash-{uuid.uuid4().hex[:6]}"
    settings = fresh_settings(root)
    with Served(settings) as s:
        who, data = subject(), corpus.valid_pdf(1, "crash")

        def crash():
            raise SimulatedCrash()
        s.repo.fault_after_publish = crash
        r = upload(s.url, who, data)
        assert r.status_code == 500
        s.repo.fault_after_publish = None
        sha = hashlib.sha256(data).hexdigest()
        assert s.repo.store.exists(owner_key(who), sha)  # orphan file: content published, metadata rolled back
        report = httpx.get(s.url + "/api/v1/consistency", headers={SUBJECT_HEADER: "user:operador"}).json()
        assert report["files_without_metadata"] == 1 and report["consistent"] is False
        assert get(s.url, who, "/api/v1/documents").json()["items"] == []  # unreachable by any reader
    # restart on the same volume: start-up reconciliation removes the orphan
    with Served(settings.model_copy(update={"port": free_port()})) as s2:
        deadline = time.time() + 20
        while time.time() < deadline and httpx.get(s2.url + "/api/v1/consistency", headers={SUBJECT_HEADER: "user:operador"}).json()["files_without_metadata"]:
            time.sleep(0.5)
        report = httpx.get(s2.url + "/api/v1/consistency", headers={SUBJECT_HEADER: "user:operador"}).json()
        assert report["files_without_metadata"] == 0 and report["consistent"] is True
        assert not s2.repo.store.exists(owner_key(who), hashlib.sha256(data).hexdigest())
        # and the same upload now succeeds normally
        assert upload(s2.url, who, data).status_code == 201


# ================================================================ quota and real disk full (ENOSPC)
def test_quota_is_enforced(tmp_path):
    with Served(fresh_settings(BLOBS / f"quota-{uuid.uuid4().hex[:6]}", storage_quota_bytes=1536 * 1024,
                               max_document_bytes=1536 * 1024)) as s:  # 1.5 MiB quota (configurable minimum: 1 MiB)
        who = subject()
        assert upload(s.url, who, corpus.large_valid_pdf(1200 * 1024, "q1")).status_code == 201
        r = upload(s.url, who, corpus.large_valid_pdf(500 * 1024, "q2"))
        assert r.status_code == 507 and r.json()["error"]["code"] == "quota_exceeded"
        assert list(s.repo.store.tmp_dir.iterdir()) == []
        assert httpx.get(s.url + "/api/v1/consistency", headers={SUBJECT_HEADER: "user:operador"}).json()["consistent"] is True


def test_disk_full_returns_507_and_leaves_nothing_behind(tmp_path):
    """FULLFS is a 48 MiB tmpfs: a 100 MiB upload hits a real ENOSPC."""
    with Served(fresh_settings(FULLFS / "blobs", storage_quota_bytes=1024 * MiB)) as s:
        who = subject()
        data = corpus.large_valid_pdf(100 * MiB, "full")
        r = upload(s.url, who, data)
        assert r.status_code == 507 and r.json()["error"]["code"] == "insufficient_storage"
        assert list(s.repo.store.tmp_dir.iterdir()) == []
        st = os.statvfs(FULLFS)
        assert st.f_bavail * st.f_frsize > 40 * MiB  # the partial file was removed
        assert get(s.url, who, "/api/v1/documents").json()["items"] == []
        small = upload(s.url, who, corpus.valid_pdf(1, "after-full"))  # service keeps working
        assert small.status_code == 201
    with Served(fresh_settings(FULLFS / "blobs", min_free_bytes=10 * 1024 * MiB)) as s:
        r = upload(s.url, subject(), corpus.valid_pdf(1, "floor"))
        assert r.status_code == 507 and r.json()["error"]["code"] == "insufficient_storage"


# ================================================================ database hardening
def test_least_privilege_immutability_and_append_only_audit():
    async def check():
        c = await app_conn()
        try:
            role = await c.fetchrow("SELECT rolsuper, rolcreatedb, rolcreaterole, rolbypassrls FROM pg_roles WHERE rolname = current_user")
            assert not any(role.values())
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await c.execute("CREATE TABLE public.intruder (i int)")
            with pytest.raises(asyncpg.RaiseError):
                await c.execute("UPDATE audit_log SET actor = 'x' WHERE seq = (SELECT min(seq) FROM audit_log)")
            with pytest.raises(asyncpg.RaiseError):
                await c.execute("DELETE FROM audit_log")
            with pytest.raises(asyncpg.RaiseError):
                await c.execute("UPDATE document_versions SET sha256 = repeat('0', 64)")
            schemas = {r["nspname"] for r in await c.fetch("SELECT nspname FROM pg_namespace WHERE nspowner = "
                                                            "(SELECT oid FROM pg_roles WHERE rolname = current_user)")}
            assert schemas == {"cdip_m03"}
        finally:
            await c.close()
        with pytest.raises(asyncpg.PostgresError):
            await app_conn("postgres")  # no CONNECT on other databases
        a = await admin_conn()
        try:
            checksums = await a.fetchval("SHOW data_checksums")
            assert checksums == "on"
        finally:
            await a.close()
    asyncio.run(check())


def test_applied_migrations_are_immutable(tmp_path):
    async def check():
        a = await admin_conn()
        try:
            original = await a.fetchval("SELECT checksum FROM cdip_m03.schema_migrations WHERE version = '0001_initial'")
            await a.execute("UPDATE cdip_m03.schema_migrations SET checksum = 'tampered' WHERE version = '0001_initial'")
            db = Database(make_settings(tmp_path))
            with pytest.raises(MigrationError):
                await db.connect()
            await a.execute("UPDATE cdip_m03.schema_migrations SET checksum = $1 WHERE version = '0001_initial'", original)
            db2 = Database(make_settings(tmp_path))
            assert await db2.connect() is True
            await db2.close()
        finally:
            await a.close()
    asyncio.run(check())


def test_stats_and_pagination_conform(srv):
    who = subject()
    ids = [upload(srv.url, who, corpus.valid_pdf(1, f"page-{i}")).json()["id"] for i in range(5)]
    page1 = get(srv.url, who, "/api/v1/documents?limit=2").json()
    page2 = get(srv.url, who, f"/api/v1/documents?limit=2&cursor={page1['next_cursor']}").json()
    page3 = get(srv.url, who, f"/api/v1/documents?limit=2&cursor={page2['next_cursor']}").json()
    seen = [d["id"] for d in page1["items"] + page2["items"] + page3["items"]]
    assert seen == list(reversed(ids)) and page3["next_cursor"] is None
    stats = httpx.get(srv.url + "/api/v1/stats", headers={SUBJECT_HEADER: "user:operador"}).json()
    assert conforms("documents.stats", stats) == [] and stats["ingestion_allowed"] is True


def test_version_traceability_and_restore(srv):
    """CR-0007: every version records author, previous version, change description and validation; restoring an
    older version creates a NEW version with the same bytes (history is never rewritten)."""
    who = subject()
    v1 = corpus.valid_pdf(1, "trace-v1")
    did = upload(srv.url, who, v1).json()["id"]
    import base64 as _b64
    vm = _b64.urlsafe_b64encode(json.dumps({"original_filename": "editado.pdf", "change_description": "Rotación de la página 1",
                                            "validation": {"structure": "ok", "visual_diff_outside_zones": 0}}).encode()).decode().rstrip("=")
    r = httpx.post(f"{srv.url}/api/v1/documents/{did}/versions", content=corpus.valid_pdf(2, "trace-v2"),
                   headers={SUBJECT_HEADER: who, "X-CDIP-Version-Metadata": vm})
    assert r.status_code == 201, r.text
    cur = r.json()["current"]
    assert conforms("documents.document", r.json()) == []
    assert (cur["version"], cur["parent_version"], cur["change_description"]) == (2, 1, "Rotación de la página 1")
    assert cur["validation"]["visual_diff_outside_zones"] == 0 and cur["created_by"] == who
    assert cur["original_filename"] == "editado.pdf"
    restored = httpx.post(f"{srv.url}/api/v1/documents/{did}/versions/1/restore", headers={SUBJECT_HEADER: who})
    assert restored.status_code == 201, restored.text
    v3 = restored.json()["current"]
    assert (v3["version"], v3["parent_version"], v3["sha256"]) == (3, 2, hashlib.sha256(v1).hexdigest())
    assert v3["change_description"] == "Restauración de la versión 1" and v3["validation"]["restored_from"] == 1
    assert get(srv.url, who, f"/api/v1/documents/{did}/versions/3/content").content == v1
    versions = get(srv.url, who, f"/api/v1/documents/{did}/versions").json()["items"]
    assert [v["version"] for v in versions] == [1, 2, 3] and versions[0]["sha256"] == versions[2]["sha256"]
    events = [e for e in get(srv.url, who, "/api/v1/events").json()["items"] if e["document_id"] == did]
    assert all(e["data"]["owner"] == who for e in events)
    assert all(conforms("documents.lifecycle-event", e) == [] for e in events)
