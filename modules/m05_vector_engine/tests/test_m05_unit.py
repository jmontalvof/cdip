"""M05 unit tests (no database, no inference runtime): configuration, fail-closed API, scope rules, embedding client,
deduplication hashing, hybrid fusion and contracts. Database + real bge-m3 behaviour: tests_integration/ and e2e/."""

from __future__ import annotations

import asyncio
import glob
import json
import math
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from cdip_vectors.app import create_app
from cdip_vectors.clients import EmbeddingUnavailable, Embedder, SourceClient, SourceRejected, SourceUnavailable
from cdip_vectors.config import ConfigError, VectorSettings
from cdip_vectors.iam_client import Introspector
from cdip_vectors.service import VectorService, content_hash, job_dict, normalise

MODULE_DIR = Path(__file__).resolve().parents[1]
SVC = "s" * 40
USER, ADMIN, SERVICE = "tok-user", "tok-admin", "tok-service"


def schema(name: str) -> Draft202012Validator:
    return Draft202012Validator(json.loads((MODULE_DIR / f"contracts/vectors/v1/{name}.schema.json").read_text()),
                                format_checker=FormatChecker())


def settings(**kw) -> VectorSettings:
    base = dict(environment="test", db_port=1, db_connect_timeout_s=0.3, db_retry_interval_s=60, core_poll_interval_s=0,
                event_poll_interval_s=0)
    base.update(kw)
    return VectorSettings(**base)


def introspector() -> Introspector:
    who = {USER: {"active": True, "kind": "user", "subject": "user:u1", "role": "USUARIO"},
           ADMIN: {"active": True, "kind": "user", "subject": "user:a1", "role": "ADMINISTRADOR"},
           SERVICE: {"active": True, "kind": "service", "subject": "service:m07", "role": "SERVICIO"}}
    return Introspector("http://cdip-m14:8000", SVC, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json=who.get(json.loads(r.content)["token"], {"active": False}))))


@pytest.mark.parametrize("env", [{"CDIP_M05_DB_HOST": "db.example.com"}, {"CDIP_M05_UNKNOWN": "1"},
                                 {"CDIP_M05_DOCINTEL_URL": "http://cdip-m04:8000"},  # without service token
                                 {"CDIP_M05_OLLAMA_URL": "https://api.example.com"},  # never an external service
                                 {"CDIP_M05_EMBED_MODEL": "bge m3; rm"}, {"CDIP_M05_TEXT_SEARCH_CONFIG": "german"},
                                 {"CDIP_M05_BIND_HOST": "0.0.0.0"}])
def test_configuration_is_fail_closed(env):
    with pytest.raises(ConfigError):
        VectorSettings.from_env(env)


def test_without_identity_every_endpoint_is_denied():
    with TestClient(create_app(settings())) as c:
        assert c.post("/api/v1/search", json={"query": "x"}).status_code == 503
        assert c.get("/api/v1/stats").json()["error"]["code"] == "identity_unavailable"
        assert c.get("/health/live").status_code == 200


def test_authentication_authorisation_and_validation_before_database():
    with TestClient(create_app(settings(), introspector=introspector())) as c:
        assert c.post("/api/v1/search", json={"query": "x"}).status_code == 401
        assert c.post("/api/v1/search", json={"query": "x"}, headers={"Authorization": "Bearer nope"}).status_code == 401
        h = {"Authorization": f"Bearer {USER}"}
        assert c.post("/api/v1/search", json={"query": ""}, headers=h).json()["error"]["code"] == "invalid_request"
        assert c.post("/api/v1/search", json={"query": "x", "mode": "fuzzy"}, headers=h).status_code == 422
        assert c.post("/api/v1/search", json={"query": "x", "limit": 1000}, headers=h).status_code == 422
        assert c.post("/api/v1/search", json={"query": "x", "drop": 1}, headers=h).status_code == 422
        assert c.get("/api/v1/stats", headers=h).status_code == 403
        assert c.post("/api/v1/reindex", headers=h).status_code == 403
        assert c.post("/api/v1/reindex", headers={"Authorization": f"Bearer {SERVICE}"}).status_code == 403
        assert c.post(f"/api/v1/documents/{uuid.uuid4()}/reindex", headers={"Authorization": f"Bearer {SERVICE}"}).status_code == 403
        r = c.get("/api/v1/stats", headers={"Authorization": f"Bearer {ADMIN}"})
        assert r.status_code == 503 and r.json()["error"]["code"] == "database_unavailable"  # authorised, DB down


def test_user_scope_cannot_be_widened(monkeypatch):
    seen = {}

    async def fake_search(self, query, mode, owner, document_ids, version, limit, caller_kind):
        seen.update(owner=owner, kind=caller_kind)
        return {"query": query, "mode": mode, "model": "bge-m3", "degraded": False, "took_ms": 0, "items": []}
    monkeypatch.setattr(VectorService, "search", fake_search)
    with TestClient(create_app(settings(), introspector=introspector())) as c:
        c.post("/api/v1/search", json={"query": "x", "owner": "user:otro"}, headers={"Authorization": f"Bearer {USER}"})
        assert seen == {"owner": "user:u1", "kind": "user"}  # the requested owner is ignored for users
        c.post("/api/v1/search", json={"query": "x", "owner": "user:otro"}, headers={"Authorization": f"Bearer {SERVICE}"})
        assert seen == {"owner": "user:otro", "kind": "service"}


def test_embedder_normalises_checks_dimension_and_reports_unavailability():
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "bge-m3:latest"}]})
        body = json.loads(req.content)
        calls.append(body)
        if body["input"] == ["fallo"]:
            return httpx.Response(500)
        if body["input"] == ["corto"]:
            return httpx.Response(200, json={"embeddings": [[1.0, 2.0]]})
        return httpx.Response(200, json={"embeddings": [[3.0, 4.0, 0.0] for _ in body["input"]]})

    async def go():
        e = Embedder("http://cdip-ollama:11434", "bge-m3", 3, threads=4, transport=httpx.MockTransport(handler))
        assert await e.available()
        v = await e.embed(["a", "b"])
        assert v == [[0.6, 0.8, 0.0], [0.6, 0.8, 0.0]] and all(math.isclose(sum(x * x for x in r), 1) for r in v)
        for bad in (["fallo"], ["corto"]):
            with pytest.raises(EmbeddingUnavailable):
                await e.embed(bad)
        assert await e.embed([]) == []
        await e.aclose()
    asyncio.run(go())
    assert calls[0]["model"] == "bge-m3" and calls[0]["options"] == {"num_thread": 4} and calls[0]["truncate"] is True


def test_source_client_is_read_only_with_service_identity():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.headers["authorization"]))
        return {"/api/v1/events": httpx.Response(200, json={"items": [], "last_seq": 0}),
                "/api/v1/documents/d/versions/1/chunks": httpx.Response(200, json={"items": [{"id": "x"}]}),
                "/api/v1/documents/gone/versions/1/chunks": httpx.Response(404)}.get(req.url.path, httpx.Response(503))

    async def go():
        c = SourceClient("http://cdip-m04:8000", SVC, transport=httpx.MockTransport(handler))
        assert (await c.events(0))["items"] == [] and await c.chunks("d", 1, 0, 256) == {"items": [{"id": "x"}]}
        with pytest.raises(SourceRejected):
            await c.chunks("gone", 1, 0, 256)
        with pytest.raises(SourceUnavailable):
            await c.chunks("down", 1, 0, 256)
        await c.aclose()
    asyncio.run(go())
    assert {m for m, _ in seen} == {"GET"} and {a for _, a in seen} == {f"Bearer {SVC}"}


def test_deduplication_hash_is_model_and_whitespace_aware():
    assert normalise("  Plazo\n de   conservación ") == "Plazo de conservación"
    assert content_hash("bge-m3", "Plazo  de\nconservación") == content_hash("bge-m3", "Plazo de conservación")
    assert content_hash("bge-m3", "a") != content_hash("otro", "a")


def test_hybrid_fusion_is_reciprocal_rank():
    svc = VectorService(settings(), None, None, None, None)

    def row(i, score):
        return {"id": uuid.UUID(int=i), "document_id": uuid.UUID(int=99), "version": 1, "page": i, "ordinal": 0,
                "section": None, "source": "text", "bbox": "[0, 0, 1, 1]", "text": f"t{i}", "score": score,
                "locator": None}
    sem, txt = [row(1, 0.9), row(2, 0.8), row(3, 0.7)], [row(3, 0.5), row(4, 0.4)]
    out = svc._fuse(sem, txt, "hybrid", 3)
    assert [x["page"] for x in out] == [3, 1, 2]  # present in both lists wins
    assert out[0]["semantic_score"] == 0.7 and out[0]["text_score"] == 0.5 and out[2]["text_score"] is None
    assert [x["page"] for x in svc._fuse(sem, [], "semantic", 2)] == [1, 2]
    res = {"query": "q", "mode": "hybrid", "model": "bge-m3", "degraded": False, "took_ms": 3, "items": out}
    schema("search-result").validate(res)


def test_contracts_examples_and_manifest():
    schemas = {json.loads(Path(p).read_text())["x-cdip-contract"]["name"]: json.loads(Path(p).read_text())
               for p in glob.glob(str(MODULE_DIR / "contracts/vectors/v1/*.schema.json"))}
    assert sorted(schemas) == ["vectors.index-job", "vectors.search-request", "vectors.search-result", "vectors.stats"]
    provides = {f"{c['name']}@{c['version']}" for c in yaml.safe_load((MODULE_DIR / "module.yaml").read_text())["contracts"]["provides"]}
    assert {f"{n}@1.0.0" for n in schemas} <= provides
    # CR-0009: search-result@1.1.0 (multiformat locators) with its own examples
    v11 = json.loads((MODULE_DIR / "contracts/vectors/v1.1/search-result.schema.json").read_text())
    assert "vectors.search-result@1.1.0" in provides
    Draft202012Validator.check_schema(v11)
    for p in glob.glob(str(MODULE_DIR / "contracts/examples/vectors.search-result@1.1.0/*.json")):
        ok = not list(Draft202012Validator(v11, format_checker=FormatChecker()).iter_errors(json.loads(Path(p).read_text())))
        assert ok == Path(p).name.startswith("valid"), p
    for name, sc in schemas.items():
        Draft202012Validator.check_schema(sc)
        examples = sorted(glob.glob(str(MODULE_DIR / f"contracts/examples/{name}/*.json")))
        assert any("valid-" in p and "invalid" not in p for p in examples) and any("invalid" in p for p in examples)
        for p in examples:
            ok = not list(Draft202012Validator(sc, format_checker=FormatChecker()).iter_errors(json.loads(Path(p).read_text())))
            assert ok == Path(p).name.startswith("valid"), p


def test_job_serialisation_matches_contract():
    t = datetime(2026, 12, 4, 10, tzinfo=timezone.utc)
    row = {"id": uuid.uuid4(), "document_id": uuid.uuid4(), "version": 1, "status": "indexing", "reason": "nuevo",
           "stage": "calculando embeddings", "chunks_total": 8, "chunks_done": 2, "reused": 1, "model": "bge-m3",
           "attempts": 1, "error": None, "created_at": t, "started_at": t, "finished_at": None, "updated_at": t}
    j = job_dict(row)
    assert j["progress"] == 25
    schema("index-job").validate(j)


def test_keepalive_invariants():
    from cdip_vectors import __main__ as entry, clients, core_client
    assert entry.SERVER_KEEPALIVE_S > 5 and clients.CLIENT_KEEPALIVE_EXPIRY_S < 5 and core_client.CLIENT_KEEPALIVE_EXPIRY_S < 5
