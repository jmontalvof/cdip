"""M04 integration tests with a REAL PostgreSQL (cdip_m04 schema created by the cdip-pg init script), the REAL extraction
worker process and REAL Tesseract (spa+eng) inside the M04 image. Run with:
    scripts/cdip_db_integration.sh m04_document_intelligence
M03 and M14 are replaced by in-process HTTP fakes that speak their published contracts (documents.*@1.1.0,
iam.introspection@1.0.0); their real behaviour is covered by the operational E2E (scripts/m04_e2e.sh)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
import uuid
from pathlib import Path

import asyncpg
import httpx
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

import docintel_corpus as corpus
from cdip_docintel.app import create_app
from cdip_docintel.config import DocintelSettings
from cdip_docintel.db import Database
from cdip_docintel.iam_client import Introspector
from cdip_docintel.m03_client import RepositoryClient
from cdip_docintel.query import TableQuery
from cdip_docintel.service import DocintelService

SECRETS = Path(os.environ.get("IT_SECRETS", "/run/secrets"))
HOST = os.environ.get("IT_DB_HOST", "cdip-it-pg")
MODULE_DIR = Path(os.environ.get("IT_MODULE_DIR", Path(__file__).resolve().parents[1]))
SVC = "servicio-m04-de-prueba-" + "x" * 30
ALICE, BOB, M05, ADMIN = "tok-alice", "tok-bob", "tok-m05", "tok-admin"
WHO = {ALICE: {"active": True, "kind": "user", "subject": "user:alice", "role": "USUARIO"},
       BOB: {"active": True, "kind": "user", "subject": "user:bob", "role": "USUARIO"},
       ADMIN: {"active": True, "kind": "user", "subject": "user:admin", "role": "ADMINISTRADOR"},
       M05: {"active": True, "kind": "service", "subject": "service:m05", "role": "SERVICIO"}}


def schema(name: str, directory: str = "v1") -> Draft202012Validator:
    return Draft202012Validator(json.loads((MODULE_DIR / f"contracts/docintel/{directory}/{name}.schema.json").read_text()),
                                format_checker=FormatChecker())


class FakeRepository:
    """M03 API v1 subset used by M04: GET events / versions / content. Records every request (method, auth)."""

    def __init__(self):
        self.events: list[dict] = []
        self.files: dict[tuple[str, int], bytes] = {}
        self.media: dict[tuple[str, int], str] = {}   # default: PDF
        self.calls: list[tuple[str, str]] = []
        self.down = False
        self.tamper: set[tuple[str, int]] = set()

    def add(self, owner: str, data: bytes, doc: str | None = None, version: int = 1,
            media: str = "application/pdf") -> tuple[str, int]:
        doc = doc or str(uuid.uuid4())
        self.files[(doc, version)] = data
        self.media[(doc, version)] = media
        self.events.append({"seq": len(self.events) + 1, "type": "document.stored" if version == 1 else "document.version_added",
                            "occurred_at": "2026-12-04T10:00:00Z", "document_id": doc, "version": version,
                            "data": {"owner": owner, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}})
        return doc, version

    def purge(self, owner: str, doc: str) -> None:
        self.events.append({"seq": len(self.events) + 1, "type": "document.purged", "occurred_at": "2026-12-04T10:00:00Z",
                            "document_id": doc, "version": None, "data": {"owner": owner}})

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append((req.method, req.headers.get("authorization", "")))
        if self.down:
            return httpx.Response(503, json={"error": {"code": "unavailable"}})
        parts = req.url.path.strip("/").split("/")
        if req.url.path == "/api/v1/events":
            after, limit = int(req.url.params["after"]), int(req.url.params["limit"])
            items = [e for e in self.events if e["seq"] > after][:limit]
            return httpx.Response(200, json={"items": items, "last_seq": items[-1]["seq"] if items else after})
        if len(parts) == 5 and parts[4] == "versions":
            return httpx.Response(200, json={"items": [{"version": v, "sha256": hashlib.sha256(b).hexdigest(),
                                                       "media_type": self.media[(d, v)], "size_bytes": len(b),
                                                       "original_filename": "datos"}
                                                       for (d, v), b in self.files.items() if d == parts[3]]})
        if len(parts) == 7 and parts[6] == "content":
            key = (parts[3], int(parts[5]))
            if key not in self.files:
                return httpx.Response(404, json={"error": {"code": "not_found"}})
            body = self.files[key]
            return httpx.Response(200, content=body + b"%tampered" if key in self.tamper else body)
        return httpx.Response(404)


def introspector() -> Introspector:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=WHO.get(json.loads(req.content)["token"], {"active": False}))
    return Introspector("http://127.0.0.1:9", SVC, transport=httpx.MockTransport(handler))


def settings(tmp: Path, **kw) -> DocintelSettings:
    base = dict(environment="test", db_host=HOST, db_password=(SECRETS / "cdip_m04_db_password").read_text().strip(),
                core_poll_interval_s=0, event_poll_interval_s=0, work_dir=tmp / "work", data_dir=tmp / "data",
                min_free_bytes=0, max_attempts=2, retry_backoff_s=0,
                worker_timeout_s=300, repository_url="http://127.0.0.1:9", service_token=SVC)
    base.update(kw)
    return DocintelSettings(**base)


@pytest.fixture()
def env(tmp_path):
    """A clean cdip_m04 schema (migrated), a fake M03 and a service bound to both."""
    s = settings(tmp_path)
    repo = FakeRepository()
    loop = asyncio.new_event_loop()
    db = Database(s)
    assert loop.run_until_complete(db.connect()), db.last_error

    async def clean():
        async with db.tx() as c:
            await c.execute("TRUNCATE jobs, documents, outbox, consumer_offsets CASCADE")
    loop.run_until_complete(clean())
    client = RepositoryClient(s.repository_url, SVC, transport=httpx.MockTransport(repo.handler))
    svc = DocintelService(s, db, client)

    def run(coro):
        return loop.run_until_complete(coro)

    async def drain():
        while await svc.consume_events():
            pass
        while await svc.run_one():
            pass
    yield type("Env", (), {"s": s, "repo": repo, "db": db, "svc": svc, "run": staticmethod(run),
                           "drain": staticmethod(lambda: run(drain()))})
    run(client.aclose())
    run(db.close())
    loop.close()


def q(env, sql, *args):
    async def go():
        async with env.db.acquire() as c:
            return await c.fetch(sql, *args)
    return env.run(go())


# ---------------------------------------------------------------------------------------------------------------
def test_migration_is_idempotent_and_role_is_confined(env):
    assert env.run(env.db.connect())  # second connect: same pool, no re-apply
    rows = q(env, "SELECT version FROM schema_migrations")
    assert [r["version"] for r in rows] == ["0001_initial", "0002_multiformat_datasets"]
    # the module role cannot connect to any other module database (ADR-021); names discovered at runtime
    others = [r["datname"] for r in q(env, "SELECT datname FROM pg_database WHERE datname LIKE 'cdip\\_m%' AND datname <> 'cdip_m04'")]
    assert len(others) >= 3, others

    async def foreign(name):
        conn = await asyncpg.connect(host=HOST, database=name, user="cdip_m04_app",
                                     password=(SECRETS / "cdip_m04_db_password").read_text().strip())
        await conn.close()
    for name in others:
        with pytest.raises(asyncpg.PostgresError):
            env.run(foreign(name))


def test_full_pipeline_text_table_and_real_ocr(env):
    doc_t, _ = env.repo.add("user:alice", corpus.text_pdf())
    doc_tab, _ = env.repo.add("user:alice", corpus.table_pdf())
    doc_s, _ = env.repo.add("user:bob", corpus.scanned_pdf())
    env.drain()
    jobs = {j["document_id"]: j for j in env.run(env.svc.jobs(None, None, 50))}
    assert {j["status"] for j in jobs.values()} == {"done"} and all(j["progress"] == 100 for j in jobs.values())
    for j in jobs.values():
        schema("job").validate(j)
    d = env.run(env.svc.document("user:alice", uuid.UUID(doc_t), 1))
    assert d["page_count"] == 3 and d["metadata"]["xmp"] is True and d["chunk_count"] >= 3
    chunks = env.run(env.svc.chunks("user:alice", uuid.UUID(doc_t), 1))
    for c in chunks:
        schema("chunk").validate(c)
        assert c["owner"] == "user:alice" and c["version"] == 1
    assert {c["page"] for c in chunks} == {1, 2, 3}
    tables = env.run(env.svc.tables("user:alice", uuid.UUID(doc_tab), 1))
    assert tables[0]["rows"][0] == ["Tipo de documento", "Plazo", "Responsable"]
    # real Tesseract OCR (spa+eng) on the image-only page
    pages = env.run(env.svc.pages("user:bob", uuid.UUID(doc_s), 1, None))
    assert pages[0]["source"] == "ocr" and pages[0]["ocr_confidence"] > 60, pages[0]
    assert "48.500" in pages[0]["text"] and "presupuesto" in pages[0]["text"]
    ocr_chunks = env.run(env.svc.chunks("user:bob", uuid.UUID(doc_s), 1))
    assert ocr_chunks and all(c["source"] == "ocr" for c in ocr_chunks)
    # outbox for M05
    ev = env.run(env.svc.events(0, 100))
    ready = [e for e in ev["items"] if e["type"] == "docintel.chunks-ready"]
    assert len(ready) == 3
    for e in ev["items"]:
        schema("event").validate(e)
    assert next(e for e in ready if e["document_id"] == doc_s)["data"]["ocr_pages"] == 1
    st = env.run(env.svc.stats())
    schema("stats").validate(st)
    assert st["jobs"]["done"] == 3 and st["ocr_pages"] == 1 and st["tables"] == 1 and st["events_offset"] == 3
    # M04 only reads from M03, always with its service identity
    assert {m for m, _ in env.repo.calls} == {"GET"} and {a for _, a in env.repo.calls} == {f"Bearer {SVC}"}


def test_events_are_idempotent_and_versions_are_independent(env):
    doc, _ = env.repo.add("user:alice", corpus.text_pdf())
    env.repo.add("user:alice", corpus.text_pdf("v2"), doc=doc, version=2)
    env.drain()
    env.run(env.svc.consume_events())  # nothing new: offset persisted
    q(env, "DELETE FROM consumer_offsets")  # even a replay from 0 does not duplicate jobs
    env.drain()
    rows = q(env, "SELECT version, status FROM jobs WHERE document_id = $1 ORDER BY version", uuid.UUID(doc))
    assert [(r["version"], r["status"]) for r in rows] == [(1, "done"), (2, "done")]
    v2 = env.run(env.svc.chunks("user:alice", uuid.UUID(doc), 2))
    assert any("v2" in c["text"] for c in v2) and not any("v2" in c["text"] for c in env.run(env.svc.chunks("user:alice", uuid.UUID(doc), 1)))
    ids = [c["id"] for c in v2]
    assert len(set(ids)) == len(ids)


def test_owner_isolation_in_reads(env):
    doc, _ = env.repo.add("user:alice", corpus.text_pdf())
    env.drain()
    assert env.run(env.svc.document("user:bob", uuid.UUID(doc), 1)) is None
    assert env.run(env.svc.chunks("user:bob", uuid.UUID(doc), 1)) is None
    assert env.run(env.svc.jobs("user:bob", None, 50)) == []
    assert env.run(env.svc.document(None, uuid.UUID(doc), 1)) is not None  # service scope


def test_transient_failure_is_retried_then_fails_with_spanish_reason(env):
    doc, _ = env.repo.add("user:alice", corpus.text_pdf())
    env.run(env.svc.consume_events())
    env.repo.down = True
    assert env.run(env.svc.run_one())
    j = env.run(env.svc.jobs(None, None, 5))[0]
    assert j["status"] == "queued" and j["attempts"] == 1 and "reintentará" in j["error"]
    assert env.run(env.svc.run_one())  # backoff 0 in tests; attempts exhausted (max 2)
    j = env.run(env.svc.jobs(None, None, 5))[0]
    assert j["status"] == "error" and j["attempts"] == 2
    failed = [e for e in env.run(env.svc.events(0, 50))["items"] if e["type"] == "docintel.processing-failed"]
    assert failed and failed[0]["data"]["reason"] == "repository"
    # manual retry after recovery
    env.repo.down = False
    assert env.run(env.svc.retry(uuid.UUID(doc), 1, "user:bob")) is None  # not the owner
    assert env.run(env.svc.retry(uuid.UUID(doc), 1, "user:alice"))["status"] == "queued"
    env.drain()
    assert env.run(env.svc.jobs(None, None, 5))[0]["status"] == "done"


def test_integrity_mismatch_and_corrupt_pdf_are_permanent_errors(env):
    doc, _ = env.repo.add("user:alice", corpus.text_pdf())
    env.repo.tamper.add((doc, 1))
    bad, _ = env.repo.add("user:alice", b"%PDF-1.7\n" + b"\x00basura" * 300)
    env.drain()
    jobs = {j["document_id"]: j for j in env.run(env.svc.jobs(None, None, 10))}
    assert jobs[doc]["status"] == "error" and jobs[doc]["attempts"] == 1 and "SHA-256" in jobs[doc]["error"]
    assert jobs[bad]["status"] == "error" and "estructura" in jobs[bad]["error"]
    assert list(Path(env.s.work_dir).iterdir()) == []  # no leftovers


def test_interrupted_job_is_requeued_after_restart(env):
    env.repo.add("user:alice", corpus.text_pdf())
    env.run(env.svc.consume_events())
    q(env, "UPDATE jobs SET status = 'processing', attempts = 1")
    assert env.run(env.svc.requeue_interrupted()) == 1
    env.drain()
    assert env.run(env.svc.jobs(None, None, 5))[0]["status"] == "done"


def test_purge_removes_derived_data_and_notifies(env):
    doc, _ = env.repo.add("user:alice", corpus.text_pdf())
    env.drain()
    env.repo.purge("user:alice", doc)
    env.drain()
    assert q(env, "SELECT count(*) AS n FROM chunks WHERE document_id = $1", uuid.UUID(doc))[0]["n"] == 0
    assert q(env, "SELECT count(*) AS n FROM pages WHERE document_id = $1", uuid.UUID(doc))[0]["n"] == 0
    types = [e["type"] for e in env.run(env.svc.events(0, 50))["items"]]
    assert types == ["docintel.chunks-ready", "docintel.document-removed"]


def test_api_end_to_end_with_scoping_and_service_only_events(tmp_path):
    s = settings(tmp_path, event_poll_interval_s=0.2, job_poll_interval_s=0.2)

    async def reset():  # a fresh fake M03 restarts its sequence at 1: start from an empty schema
        conn = await asyncpg.connect(host=HOST, database="cdip_m04", user="cdip_m04_app", password=s.db_password.get_secret_value(),
                                     server_settings={"search_path": "cdip_m04"})
        await conn.execute("TRUNCATE jobs, documents, outbox, consumer_offsets CASCADE")
        await conn.close()
    asyncio.run(reset())
    repo = FakeRepository()
    doc, _ = repo.add("user:alice", corpus.text_pdf())
    app = create_app(s, introspector=introspector(),
                     repository=RepositoryClient(s.repository_url, SVC, transport=httpx.MockTransport(repo.handler)))
    with TestClient(app) as c:
        H = lambda t: {"Authorization": f"Bearer {t}"}
        deadline = time.time() + 120
        while time.time() < deadline:
            js = c.get("/api/v1/jobs", headers=H(ALICE)).json().get("items", [])
            if any(j["document_id"] == doc and j["status"] == "done" for j in js):
                break
            time.sleep(0.5)
        else:
            pytest.fail(f"job not done: {js}")
        checks = {x["name"]: x["status"] for x in c.get("/health/ready").json()["checks"]}
        assert checks["database"] == checks["repository"] == checks["ocr"] == "ok", checks
        assert c.get(f"/api/v1/documents/{doc}/versions/1/chunks", headers=H(ALICE)).status_code == 200
        r = c.get(f"/api/v1/documents/{doc}/versions/1/chunks", headers=H(BOB))
        assert r.status_code == 404  # other users' documents are not even revealed
        assert c.get(f"/api/v1/documents/{doc}/versions/1/chunks").status_code == 401
        assert c.get("/api/v1/events", headers=H(ALICE)).status_code == 403
        ev = c.get("/api/v1/events", headers=H(M05)).json()
        assert any(e["document_id"] == doc and e["type"] == "docintel.chunks-ready" for e in ev["items"])
        assert c.get("/api/v1/stats", headers=H(ADMIN)).status_code == 200
        assert c.get("/api/v1/stats", headers=H(BOB)).status_code == 403
        p = c.get(f"/api/v1/documents/{doc}/versions/1/pages?page=2", headers=H(ALICE)).json()
        assert [x["page"] for x in p["items"]] == [2]


# ---------------------------------------------------------------- CR-0009: multiformat, datasets, queries, cancel
def xlsx_bytes(rows: int = 3000) -> bytes:
    import io

    from openpyxl import Workbook

    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Ventas")
    ws.append(["region", "importe"])
    for i in range(rows):
        ws.append([("Norte", "Sur")[i % 2], i + 0.5])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def test_spreadsheet_pipeline_datasets_query_scope_and_purge(env):
    doc, _ = env.repo.add("user:alice", xlsx_bytes(), media=XLSX)
    csv_doc, _ = env.repo.add("user:bob", b"a;b\nuno;1,5\ndos;2,5\n", media="text/csv")
    env.drain()
    assert {j["status"] for j in env.run(env.svc.jobs(None, None, 10))} == {"done"}
    d = uuid.UUID(doc)
    ds = env.run(env.svc.datasets("user:alice", d, 1))
    for item in ds:
        schema("dataset", "v1.1").validate(item)
    assert ds[0]["row_count"] == 3000 and ds[0]["columns"][1]["sum"] == "4500000"
    assert env.run(env.svc.datasets("user:bob", d, 1)) is None  # not revealed to other users
    chunks = env.run(env.svc.chunks("user:alice", d, 1))
    assert len(chunks) < 6 and chunks[0]["locator"]["sheet"] == "Ventas"  # profile only, not one chunk per row
    for c in chunks:
        schema("chunk", "v1.1").validate(c)
    result = env.run(env.svc.query("user:alice", d, 1, TableQuery(dataset=0, operation="sum", column=2, group_by=1)))
    schema("table-result", "v1.1").validate(result)
    assert result["value"] == "4500000" and [g["key"] for g in result["groups"]] == ["Sur", "Norte"]
    assert result["citation"]["range"] == "B2:B3001"
    assert env.run(env.svc.query("user:bob", d, 1, TableQuery(dataset=0, operation="count"))) is None
    bob = env.run(env.svc.query("user:bob", uuid.UUID(csv_doc), 1, TableQuery(dataset=0, operation="sum", column=2)))
    assert bob["value"] == "4"
    stored = env.s.data_dir / "datasets" / doc / "1" / "0.parquet"
    assert stored.is_file() and not list(env.s.work_dir.glob("*"))  # working copies removed
    env.repo.purge("user:alice", doc)
    env.drain()
    assert not stored.exists() and q(env, "SELECT count(*) AS n FROM datasets WHERE document_id = $1", d)[0]["n"] == 0


def test_cancel_running_job_discards_partial_data_and_allows_retry(env):
    doc, _ = env.repo.add("user:alice", xlsx_bytes(120000), media=XLSX)
    d = uuid.UUID(doc)
    env.run(env.svc.consume_events())

    async def cancel_while_running():
        task = asyncio.create_task(env.svc.run_one())
        while not env.svc.running:
            await asyncio.sleep(0.02)
            assert not task.done(), "the job finished before it could be cancelled"
        assert await env.svc.cancel(d, 1, "user:bob") is None  # only the owner
        job = await env.svc.cancel(d, 1, "user:alice")
        await task
        return job
    assert env.run(cancel_while_running())["status"] == "cancelled"
    assert env.run(env.svc.jobs(None, d, 1))[0]["status"] == "cancelled"
    assert q(env, "SELECT count(*) AS n FROM documents WHERE document_id = $1", d)[0]["n"] == 0
    assert not env.svc.running and not list(env.s.work_dir.glob("*"))
    assert env.run(env.svc.retry(d, 1, "user:alice"))["status"] == "queued"
    env.drain()
    assert env.run(env.svc.jobs(None, d, 1))[0]["status"] == "done"
