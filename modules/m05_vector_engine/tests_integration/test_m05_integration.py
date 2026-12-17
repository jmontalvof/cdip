"""M05 integration tests: REAL PostgreSQL 16 + pgvector (cdip_m05 created by the cdip-pg init script) and REAL bge-m3
embeddings from the local runtime cdip-ollama (runner attached to cdip-ai-internal). M03/M04 are in-process fakes that
speak their published contracts (documents.lifecycle-event@1.1, docintel.event@1.0, docintel.chunk@1.0).
    scripts/cdip_db_integration.sh m05_vector_engine"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from cdip_vectors.app import create_app
from cdip_vectors.clients import EmbeddingUnavailable, Embedder, SourceClient
from cdip_vectors.config import VectorSettings
from cdip_vectors.db import Database
from cdip_vectors.iam_client import Introspector
from cdip_vectors.service import VectorService

SECRETS = Path(os.environ.get("IT_SECRETS", "/run/secrets"))
HOST = os.environ.get("IT_DB_HOST", "cdip-it-pg")
OLLAMA = os.environ.get("IT_OLLAMA_URL") or "http://cdip-ollama:11434"
MODULE_DIR = Path(os.environ.get("IT_MODULE_DIR", Path(__file__).resolve().parents[1]))
SVC = "servicio-m05-de-prueba-" + "x" * 30
NS = uuid.UUID("6f1d3c52-0b6e-4f39-9c1a-2a7b5c4d0e04")

ALICE_V1 = {1: ["La organización conserva los contratos firmados durante un periodo mínimo de diez años desde su finalización.",
                "Los expedientes de personal se conservan seis años tras la baja del empleado."],
            2: ["La destrucción de soportes en papel se realiza con trituradora de corte cruzado de nivel P-4."]}
ALICE_V2 = {1: ["La organización conserva los contratos firmados durante un periodo mínimo de quince años desde su finalización.",
                "Los expedientes de personal se conservan seis años tras la baja del empleado."],
            2: ["La destrucción de soportes en papel se realiza con trituradora de corte cruzado de nivel P-4."]}
BOB_V1 = {1: ["El comité aprueba el presupuesto anual de mantenimiento del archivo central por 48.500 euros."]}


def validator(name):
    return Draft202012Validator(json.loads((MODULE_DIR / f"contracts/vectors/v1/{name}.schema.json").read_text()),
                                format_checker=FormatChecker())


class FakeSources:
    """M04 (docintel events + chunks) and M03 (lifecycle events)."""

    def __init__(self):
        self.m04_events: list[dict] = []
        self.m03_events: list[dict] = []
        self.chunks: dict[tuple[str, int], list[dict]] = {}
        self.blocks: list[tuple[int, int]] = []
        self.m04_down = False

    def processed(self, owner: str, pages: dict[int, list[str]], doc: str | None = None, version: int = 1) -> str:
        doc = doc or str(uuid.uuid4())
        self.chunks[(doc, version)] = [
            {"id": str(uuid.uuid5(NS, f"{doc}:{version}:{p}:{i}")), "document_id": doc, "version": version, "owner": owner,
             "page": p, "ordinal": i, "text": t, "bbox": [72.0, 100.0 + 20 * i, 520.0, 118.0 + 20 * i],
             "section": "Política" if p == 1 else "Destrucción", "source": "text"}
            for p, texts in pages.items() for i, t in enumerate(texts)]
        self.m04_events.append({"seq": len(self.m04_events) + 1, "type": "docintel.chunks-ready", "occurred_at": "2026-12-04T10:00:00Z",
                                "document_id": doc, "version": version, "owner": owner,
                                "data": {"chunk_count": len(self.chunks[(doc, version)]), "page_count": len(pages), "ocr_pages": 0,
                                         "sha256": "0" * 64}})
        return doc

    def lifecycle(self, etype: str, doc: str, owner: str) -> None:
        self.m03_events.append({"seq": len(self.m03_events) + 1, "type": etype, "occurred_at": "2026-12-04T10:00:00Z",
                                "document_id": doc, "version": None, "data": {"owner": owner}})

    @staticmethod
    def _page(events, req):
        after, limit = int(req.url.params["after"]), int(req.url.params["limit"])
        items = [e for e in events if e["seq"] > after][:limit]
        return httpx.Response(200, json={"items": items, "last_seq": items[-1]["seq"] if items else after})

    def m04(self, req: httpx.Request) -> httpx.Response:
        if self.m04_down:
            return httpx.Response(503)
        if req.url.path == "/api/v1/events":
            return self._page(self.m04_events, req)
        parts = req.url.path.strip("/").split("/")
        key = (parts[3], int(parts[5]))
        if key not in self.chunks:
            return httpx.Response(404)
        offset, limit = int(req.url.params["offset"]), int(req.url.params["limit"])
        self.blocks.append((offset, limit))
        return httpx.Response(200, json={"items": self.chunks[key][offset:offset + limit], "total": len(self.chunks[key])})

    def m03(self, req: httpx.Request) -> httpx.Response:
        return self._page(self.m03_events, req)


def settings(**kw) -> VectorSettings:
    base = dict(environment="test", db_host=HOST, db_password=(SECRETS / "cdip_m05_db_password").read_text().strip(),
                core_poll_interval_s=0, event_poll_interval_s=0, max_attempts=2, retry_backoff_s=0,
                docintel_url="http://127.0.0.1:9", repository_url="http://127.0.0.1:9", service_token=SVC)
    base.update(kw)
    return VectorSettings(**base)


@pytest.fixture()
def env():
    s = settings()
    src = FakeSources()
    loop = asyncio.new_event_loop()
    db = Database(s)
    assert loop.run_until_complete(db.connect()), db.last_error

    async def clean():
        async with db.tx() as c:
            await c.execute("TRUNCATE documents, chunks, index_jobs, embedding_cache, consumer_offsets, search_log CASCADE")
    loop.run_until_complete(clean())
    m04 = SourceClient("http://127.0.0.1:9", SVC, transport=httpx.MockTransport(src.m04))
    m03 = SourceClient("http://127.0.0.1:9", SVC, transport=httpx.MockTransport(src.m03))
    emb = Embedder(OLLAMA, "bge-m3", 1024, threads=4)
    svc = VectorService(s, db, m04, m03, emb)

    def run(coro):
        return loop.run_until_complete(coro)

    async def drain():
        while await svc.consume_docintel():
            pass
        while await svc.consume_repository():
            pass
        while await svc.run_one():
            pass
    yield type("Env", (), {"src": src, "db": db, "svc": svc, "run": staticmethod(run), "drain": staticmethod(lambda: run(drain()))})
    for c in (m04, m03, emb):
        run(c.aclose())
    run(db.close())
    loop.close()


def q(env, sql, *args):
    async def go():
        async with env.db.acquire() as c:
            return await c.fetch(sql, *args)
    return env.run(go())


def search(env, query, mode="hybrid", owner="user:alice", **kw):
    r = env.run(env.svc.search(query, mode, owner, kw.get("document_ids"), kw.get("version"), kw.get("limit", 5), "user"))
    validator("search-result").validate(r)
    return r


# ---------------------------------------------------------------------------------------------------------------
def test_runtime_has_bge_m3_and_vector_extension(env):
    assert env.run(env.svc.embedder.available())
    assert q(env, "SELECT extname FROM pg_extension WHERE extname = 'vector'")[0]["extname"] == "vector"
    assert q(env, "SELECT indexdef FROM pg_indexes WHERE indexname = 'chunks_embedding'")[0]["indexdef"].find("hnsw") > 0


def test_index_and_semantic_text_hybrid_search_with_owner_isolation(env):
    a = env.src.processed("user:alice", ALICE_V1)
    b = env.src.processed("user:bob", BOB_V1)
    env.drain()
    jobs = env.run(env.svc.jobs(None, None, 10))
    assert {j["status"] for j in jobs} == {"done"}
    for j in jobs:
        validator("index-job").validate(j)
    # semantic: a paraphrase with no shared keywords still finds the right page
    r = search(env, "¿Cuánto tiempo hay que guardar los acuerdos firmados?", "semantic")
    assert r["items"][0]["document_id"] == a and r["items"][0]["page"] == 1 and "diez años" in r["items"][0]["text"]
    assert r["items"][0]["semantic_score"] > 0.5
    # full text (Spanish stemming): "trituradoras" matches "trituradora"
    r = search(env, "trituradoras", "text")
    assert [(x["page"], x["document_id"]) for x in r["items"]] == [(2, a)]
    r = search(env, "destrucción de papel", "hybrid")
    assert r["items"][0]["page"] == 2 and r["items"][0]["semantic_score"] is not None and r["items"][0]["text_score"] is not None
    # isolation: alice never sees bob's document, even with an exact keyword or an explicit filter
    for mode in ("semantic", "text", "hybrid"):
        assert all(x["document_id"] != b for x in search(env, "presupuesto 48.500 euros", mode)["items"])
    assert search(env, "presupuesto", "hybrid", document_ids=[uuid.UUID(b)])["items"] == []
    assert search(env, "presupuesto", "text", owner="user:bob")["items"][0]["document_id"] == b
    assert search(env, "presupuesto", "text", owner=None)["items"][0]["document_id"] == b  # service scope


def test_new_version_activation_obsolete_removal_and_deduplication(env):
    a = env.src.processed("user:alice", ALICE_V1)
    env.drain()
    computed = env.svc.counters["embeddings_computed"]
    env.src.processed("user:alice", ALICE_V2, doc=a, version=2)
    env.run(env.svc.consume_docintel())
    # before v2 is indexed, normal queries still serve v1 (never a half-indexed version)
    assert "diez años" in search(env, "plazo de conservación de contratos", "text")["items"][0]["text"]
    env.drain()
    d = env.run(env.svc.document("user:alice", uuid.UUID(a)))
    assert d["active_version"] == 2 and d["up_to_date"] and d["indexed_versions"] == [{"version": 2, "chunks": 3}]
    top = search(env, "plazo de conservación de contratos", "hybrid")["items"]
    assert "quince años" in top[0]["text"] and all(x["version"] == 2 for x in top)
    assert not any("diez años" in x["text"] for x in top)
    job2 = next(j for j in env.run(env.svc.jobs(None, None, 10)) if j["version"] == 2)
    assert job2["reused"] == 2 and env.svc.counters["embeddings_computed"] - computed == 1  # only the changed chunk


def test_lifecycle_deleted_restored_and_purged(env):
    a = env.src.processed("user:alice", ALICE_V1)
    env.drain()
    env.src.lifecycle("document.deleted", a, "user:alice")
    env.drain()
    assert search(env, "trituradora", "text")["items"] == []
    env.src.lifecycle("document.restored", a, "user:alice")
    env.drain()
    assert search(env, "trituradora", "text")["items"]
    env.src.lifecycle("document.purged", a, "user:alice")
    env.drain()
    assert q(env, "SELECT count(*) AS n FROM chunks")[0]["n"] == 0
    assert env.run(env.svc.document(None, uuid.UUID(a))) is None


def test_transient_failures_retry_and_hybrid_degrades_to_text(env):
    env.src.processed("user:alice", ALICE_V1)
    env.run(env.svc.consume_docintel())
    env.src.m04_down = True
    env.run(env.svc.run_one())
    j = env.run(env.svc.jobs(None, None, 5))[0]
    assert j["status"] == "queued" and "reintentará" in j["error"]
    env.src.m04_down = False
    good = env.svc.embedder
    env.svc.embedder = Embedder("http://127.0.0.1:9", "bge-m3", 1024)  # runtime down
    env.run(env.svc.run_one())
    j = env.run(env.svc.jobs(None, None, 5))[0]
    assert j["status"] == "error" and "embeddings" in j["error"]
    env.svc.embedder = good
    env.run(env.svc.reindex(None, None))
    env.drain()
    assert env.run(env.svc.jobs(None, None, 5))[0]["status"] == "done"
    env.svc.embedder = Embedder("http://127.0.0.1:9", "bge-m3", 1024)
    r = search(env, "trituradora", "hybrid")
    assert r["degraded"] is True and r["items"]
    with pytest.raises(EmbeddingUnavailable):
        search(env, "trituradora", "semantic")
    env.run(env.svc.embedder.aclose())
    env.svc.embedder = good


def test_model_change_triggers_reindex_and_restart_resumes(env):
    env.src.processed("user:alice", ALICE_V1)
    env.drain()
    q(env, "UPDATE chunks SET model = 'modelo-anterior'")
    assert env.run(env.svc.reindex_stale_model()) == 1
    q(env, "UPDATE index_jobs SET status = 'indexing'")  # simulated crash in the middle
    assert env.run(env.svc.requeue_interrupted()) == 1
    env.drain()
    assert {r["model"] for r in q(env, "SELECT DISTINCT model FROM chunks")} == {"bge-m3"}
    st = env.run(env.svc.stats())
    validator("stats").validate(st)
    assert st["chunks"] == 3 and st["embeddings_cached"] == 3 and st["embeddings_reused"] >= 3


def test_api_search_scoping(env):
    a = env.src.processed("user:alice", ALICE_V1)
    env.drain()
    who = {"alice": {"active": True, "kind": "user", "subject": "user:alice", "role": "USUARIO"},
           "bob": {"active": True, "kind": "user", "subject": "user:bob", "role": "USUARIO"}}
    intro = Introspector("http://127.0.0.1:9", SVC, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json=who.get(json.loads(r.content)["token"], {"active": False}))))
    app = create_app(settings(), introspector=intro, embedder=Embedder(OLLAMA, "bge-m3", 1024))
    with TestClient(app) as c:
        deadline = time.time() + 30
        while time.time() < deadline and c.app.state.db.pool is None:
            time.sleep(0.2)
        r = c.post("/api/v1/search", json={"query": "contratos firmados", "owner": "user:bob"},
                   headers={"Authorization": "Bearer alice"})
        assert r.status_code == 200 and r.json()["items"][0]["document_id"] == a
        r = c.post("/api/v1/search", json={"query": "contratos firmados"}, headers={"Authorization": "Bearer bob"})
        assert r.status_code == 200 and r.json()["items"] == []
        assert c.get(f"/api/v1/documents/{a}", headers={"Authorization": "Bearer bob"}).status_code == 404
        assert c.post(f"/api/v1/documents/{a}/reindex", headers={"Authorization": "Bearer bob"}).status_code == 404
        assert c.post(f"/api/v1/documents/{a}/reindex", headers={"Authorization": "Bearer alice"}).json() == {"queued": 1}


# ---------------------------------------------------------------- CR-0009: block indexing, locators and cancellation
def test_large_document_is_indexed_block_by_block_with_locators_then_cancel(env):
    a = env.src.processed("user:alice", {p: [f"El código de la partida {p} es REF{p:05d}."] for p in range(1, 601)})
    for c in env.src.chunks[(a, 1)]:
        c.update(source="sheet", locator={"kind": "sheet", "sheet": "Partidas", "range": "A1:B600"})
    env.drain()
    assert env.src.blocks == [(0, 256), (256, 256), (512, 256)]
    d = env.run(env.svc.document(None, uuid.UUID(a)))
    assert d["active_version"] == 1 and d["indexed_versions"] == [{"version": 1, "chunks": 600}]
    job = env.run(env.svc.jobs(None, uuid.UUID(a), 1))[0]
    assert job["status"] == "done" and job["chunks_done"] == job["chunks_total"] == 600
    found = env.run(env.svc.search("REF00450", "text", "user:alice", None, None, 5, "user"))
    v11 = json.loads((MODULE_DIR / "contracts/vectors/v1.1/search-result.schema.json").read_text())
    Draft202012Validator(v11).validate(found)  # non-PDF results follow search-result@1.1.0
    top = found["items"][0]
    assert top["source"] == "sheet" and top["locator"]["sheet"] == "Partidas" and top["page"] == 450
    # a second version cancelled while queued is never indexed nor served
    env.src.processed("user:alice", {1: ["Versión cancelada."]}, doc=a, version=2)
    env.run(env.svc.consume_docintel())
    assert env.run(env.svc.cancel(uuid.UUID(a), 2, "user:bob")) is None
    assert env.run(env.svc.cancel(uuid.UUID(a), 2, "user:alice"))["status"] == "cancelled"
    env.drain()
    assert env.run(env.svc.document(None, uuid.UUID(a)))["active_version"] == 1
