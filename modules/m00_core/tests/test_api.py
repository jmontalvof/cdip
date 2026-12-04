"""HTTP API: health, registry, lifecycle, contracts, correlation, auth and error hygiene."""

import warnings

import pytest

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    from fastapi.testclient import TestClient

from cdip_core.app import create_app
from cdip_core.ids import is_valid_id

from conftest import CORE_DIR, STRONG_TOKEN, manifest_dict

AUTH = {"Authorization": f"Bearer {STRONG_TOKEN}"}


async def _ok_probe(record, ctx):
    return "ok", "test probe"


@pytest.fixture
def client(settings_factory, modules_tree):
    app = create_app(settings_factory(modules_tree.root, registration_token=STRONG_TOKEN), probe=_ok_probe)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def readonly_client(settings_factory, modules_tree):
    with TestClient(create_app(settings_factory(modules_tree.root), probe=_ok_probe)) as c:
        yield c


def test_liveness_and_readiness(client):
    assert client.get("/health/live").json() == {"module_id": "M00", "status": "ok"}
    ready = client.get("/health/ready")
    assert ready.status_code == 200 and ready.json()["status"] == "ok"
    errors = client.post("/api/v1/contracts/core.health-report/1.0.0/validate", json=ready.json()).json()
    assert errors["valid"], "the Core's own readiness payload must satisfy core.health-report"


def test_correlation_headers(client):
    r = client.get("/health/live", headers={"X-Correlation-ID": "corr-abc-12345"})
    assert r.headers["X-Correlation-ID"] == "corr-abc-12345"
    assert is_valid_id(r.headers["X-Execution-ID"])
    bad = client.get("/health/live", headers={"X-Correlation-ID": "bad id\r\nX-Injected: 1"})
    assert bad.headers["X-Correlation-ID"] != "bad id" and is_valid_id(bad.headers["X-Correlation-ID"])
    assert "X-Injected" not in bad.headers
    ids = {client.get("/health/live").headers["X-Execution-ID"] for _ in range(20)}
    assert len(ids) == 20


def test_modules_catalog_and_discovery(client):
    modules = client.get("/api/v1/modules").json()["modules"]
    assert [m["id"] for m in modules] == ["M00"] and modules[0]["state"] == "running"
    assert client.get("/api/v1/modules/M00").json()["manifest"]["package"] == "cdip_core"
    assert client.get("/api/v1/modules/M07").status_code == 404
    catalog = client.get("/api/v1/catalog").json()["modules"]
    assert len(catalog) == 8 and [m["id"] for m in catalog if m["registered"]] == ["M00"]  # CR-0007
    assert client.get("/api/v1/discovery").json()["quarantined"] == []


def test_write_endpoints_disabled_without_token(readonly_client):
    r = readonly_client.post("/api/v1/modules/register", json=manifest_dict(), headers=AUTH)
    assert r.status_code == 403
    assert readonly_client.delete("/api/v1/modules/M03").status_code == 403
    assert readonly_client.post("/api/v1/modules/M03/lifecycle", json={"target_state": "running", "reason": "x"}).status_code == 403


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": STRONG_TOKEN},
                                     {"Authorization": f"Basic {STRONG_TOKEN}"}])
def test_write_endpoints_require_valid_bearer(client, headers):
    assert client.post("/api/v1/modules/register", json=manifest_dict(), headers=headers).status_code == 401


def test_self_registration_and_lifecycle(client):
    r = client.post("/api/v1/modules/register", json=manifest_dict(), headers=AUTH)
    assert r.status_code == 201 and r.json()["state"] == "registered"
    bad = client.post("/api/v1/modules/M03/lifecycle", json={"target_state": "running", "reason": "skip"}, headers=AUTH)
    assert bad.status_code == 409
    for target in ("starting", "running"):
        r = client.post("/api/v1/modules/M03/lifecycle", json={"target_state": target, "reason": "deploy"}, headers=AUTH)
        assert r.status_code == 200 and r.json()["state"] == target
    assert client.post("/api/v1/modules/M03/lifecycle", json={"target_state": "deleted", "reason": "x"}, headers=AUTH).status_code == 422
    assert client.post("/api/v1/modules/M00/lifecycle", json={"target_state": "stopping", "reason": "nope"}, headers=AUTH).status_code == 409
    agg = client.get("/api/v1/health/aggregate?force=true").json()
    assert agg["status"] == "ok" and agg["modules"][0]["module_id"] == "M03"
    assert client.delete("/api/v1/modules/M03", headers=AUTH).status_code == 204
    assert client.delete("/api/v1/modules/M00", headers=AUTH).status_code == 409


def test_registration_rejections(client):
    r = client.post("/api/v1/modules/register", json={**manifest_dict(), "extra": 1}, headers=AUTH)
    assert r.status_code == 422 and r.json()["detail"]["contract"] == "core.module-manifest@1.0.0"
    r = client.post("/api/v1/modules/register", json=manifest_dict(capabilities=["guardrails.output"]), headers=AUTH)
    assert r.status_code == 409 and "reserved namespace" in r.json()["detail"]


def test_contract_endpoints(client):
    listed = client.get("/api/v1/contracts").json()["contracts"]
    assert len(listed) == 23 and all(len(c["sha256"]) == 64 for c in listed)
    schema = client.get("/api/v1/contracts/guardrails.verdict/1.0.0").json()
    assert schema["$id"] == "cdip://contracts/guardrails.verdict/1.0.0"
    assert client.get("/api/v1/contracts/guardrails.verdict/9.9.9").status_code == 404
    r = client.post("/api/v1/contracts/core.health-report/^1.0/validate", json={"status": "healthy"}).json()
    assert r["valid"] is False and r["errors"]


def test_contract_publication_rules(client):
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "cdip://contracts/documents.stored/1.0.0",
              "x-cdip-contract": {"name": "documents.stored", "version": "1.0.0", "owner": "M03"}, "type": "object"}
    assert client.post("/api/v1/contracts", json=schema, headers=AUTH).status_code == 403  # M03 not registered
    client.post("/api/v1/modules/register", json=manifest_dict(), headers=AUTH)
    assert client.post("/api/v1/contracts", json=schema, headers=AUTH).status_code == 201
    schema["type"] = "array"
    assert client.post("/api/v1/contracts", json=schema, headers=AUTH).status_code == 409  # immutable
    core_owned = {**schema, "x-cdip-contract": {**schema["x-cdip-contract"], "owner": "M00"}}
    assert client.post("/api/v1/contracts", json=core_owned, headers=AUTH).status_code == 403


def test_safety_is_fail_closed_without_providers(client):
    s = client.get("/api/v1/integration/safety").json()
    assert s["mode"] == "fail_closed" and s["agent_execution_allowed"] is False
    assert s["default_policy_decision"] == "deny" and s["retrieved_content_trust"] == "untrusted"
    assert s["providers"]["guardrails"] == {"module_id": "M07", "registered": False, "state": "not_deployed", "available": False}  # CR-0007
    assert sorted(s["providers"]) == ["guardrails", "iam", "llm"]
    assert len(s["contracts"]) == 18  # 10 harness.* + 8 guardrails.*


def test_metrics_exposition(client):
    client.get("/health/live")
    text = client.get("/metrics").text
    assert 'cdip_core_module_state{module="M00",state="running"} 1' in text
    assert "cdip_core_contracts_registered 23" in text
    assert 'cdip_core_http_requests_total{method="GET",path="/health/live",status="200"}' in text


def test_config_endpoint_and_errors_do_not_leak_secrets(client):
    body = client.get("/api/v1/config").text
    assert STRONG_TOKEN not in body and "registration_enabled" in body
    for path in ("/api/v1/modules", "/metrics", "/api/v1/discovery", "/api/v1/integration/safety"):
        assert STRONG_TOKEN not in client.get(path).text


def test_unhandled_error_is_generic(settings_factory, modules_tree):
    app = create_app(settings_factory(modules_tree.root), probe=_ok_probe)

    @app.get("/boom")
    def boom():
        raise RuntimeError("database password=hunter2 leaked")

    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/boom", headers={"X-Correlation-ID": "corr-boom-0001"})
    assert r.status_code == 500
    assert r.json() == {"error": "internal error", "correlation_id": "corr-boom-0001"}
    assert "hunter2" not in r.text and "Traceback" not in r.text


def test_oversized_payload_rejected(client):
    big = "x" * 300000
    r = client.post("/api/v1/contracts/core.health-report/1.0.0/validate", content=f'"{big}"',
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_core_stays_alive_when_every_module_is_down(settings_factory, modules_tree):
    async def dead(record, ctx):
        raise ConnectionError("unreachable")

    app = create_app(settings_factory(modules_tree.root, registration_token=STRONG_TOKEN), probe=dead)
    with TestClient(app) as c:
        for mid, slug in (("M03", "document-repository"), ("M04", "document-intelligence")):
            c.post("/api/v1/modules/register", json=manifest_dict(mid, slug), headers=AUTH)
            c.post(f"/api/v1/modules/{mid}/lifecycle", json={"target_state": "starting", "reason": "deploy"}, headers=AUTH)
        agg = c.get("/api/v1/health/aggregate?force=true").json()
        assert agg["status"] == "degraded" and {m["status"] for m in agg["modules"]} == {"down"}
        assert agg["core"]["status"] == "ok"
        assert c.get("/health/live").status_code == 200 and c.get("/health/ready").status_code == 200


def test_docs_disabled_in_prod(settings_factory, modules_tree):
    with TestClient(create_app(settings_factory(modules_tree.root, environment="prod"), probe=_ok_probe)) as c:
        assert c.get("/docs").status_code == 404


def test_core_not_ready_if_core_manifest_missing(settings_factory, tmp_path):
    with TestClient(create_app(settings_factory(tmp_path), probe=_ok_probe)) as c:
        assert c.get("/health/live").status_code == 200
        assert c.get("/health/ready").status_code == 503
