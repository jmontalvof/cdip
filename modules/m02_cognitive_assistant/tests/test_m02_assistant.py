"""M02 backend tests: availability honesty, contract, no internal leakage, HTTP security, registration, isolation."""

from __future__ import annotations

import asyncio
import inspect
import json
import re
import secrets
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from cdip_assistant.app import create_app
from cdip_assistant.availability import FEATURE_KEYS, UPLOADS_ALLOWED, feature_status, load_features
from cdip_assistant.config import AssistantSettings, ConfigError
from cdip_assistant.core_client import CLIENT_KEEPALIVE_EXPIRY_S, CoreClient
from cdip_assistant.registration import Registrar

from m02_fake_core import FakeCore

MODULE_DIR = Path(__file__).resolve().parents[1]
TOKEN = secrets.token_urlsafe(32)
SCHEMA = json.loads((MODULE_DIR / "contracts/assistant/v1/portal-status.schema.json").read_text())
INTERNAL = re.compile(r"\bM\d{2}\b|cdip-(core|m\d{2})|module|módulo|catalog|harness|guardrail|provider", re.I)


def validate(payload) -> list[str]:
    return [e.message for e in Draft202012Validator(SCHEMA).iter_errors(payload)]


@pytest.fixture
def static_dir(tmp_path: Path) -> Path:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>CDIP</title>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path.parent / "secret.txt").write_text("outside static root")
    return tmp_path


def make_client(fake: FakeCore, static_dir: Path, **kw) -> TestClient:
    kw.setdefault("core_poll_interval_s", 0)  # deterministic M00 traffic; the poll has its own test
    settings = AssistantSettings(environment="test", static_dir=static_dir, cache_ttl_s=0, **kw)
    core = CoreClient(settings.core_url, 1.0, kw.get("registration_token"), transport=fake.transport())
    return TestClient(create_app(settings, client=core))


# ---------------------------------------------------------------- feature catalogue and availability rules
def test_feature_catalogue_has_the_13_portal_functions():
    features = load_features(MODULE_DIR)
    assert tuple(f["key"] for f in features) == FEATURE_KEYS and len(FEATURE_KEYS) == 13
    # CR-0007 phase G: every function is integrated and every one requires an authenticated session (M14)
    assert all(f["providers"] and f["integrated"] and "M14" in f["providers"] for f in features)
    assert all(set(f["providers"]) <= {"M03", "M04", "M05", "M07", "M14"} for f in features)  # 8-module architecture
    assert UPLOADS_ALLOWED is True


@pytest.mark.parametrize("operational,agents,expected", [
    (set(), False, ("NOT_AVAILABLE", "service_pending")),
    ({"M07", "M09", "M10"}, True, ("NOT_AVAILABLE", "service_pending")),            # one provider missing
    ({"M07", "M09", "M10", "M11"}, False, ("NOT_AVAILABLE", "security_restricted")),  # agents not allowed
    ({"M07", "M09", "M10", "M11"}, True, ("NOT_AVAILABLE", "integration_pending")),   # M02 not integrated yet
])
def test_feature_status_rules(operational, agents, expected):
    feature = {"key": "new_conversation", "providers": ["M07", "M09", "M10", "M11"], "agentic": True,
               "uploads": False, "integrated": False}
    assert feature_status(feature, operational, agents) == expected


def test_available_only_when_every_condition_holds():
    f = {"providers": ["M03"], "agentic": False, "uploads": True, "integrated": True}
    assert feature_status(f, {"M03"}, True, uploads_allowed=False) == ("NOT_AVAILABLE", "security_restricted")
    assert feature_status(f, {"M03"}, True) == ("AVAILABLE", None)
    assert feature_status({**f, "integrated": False}, {"M03"}, True) == ("NOT_AVAILABLE", "integration_pending")


# ---------------------------------------------------------------- portal API
def test_portal_is_honest_and_valid_against_contract(static_dir):
    with make_client(FakeCore(), static_dir) as c:
        body = c.get("/api/v1/portal").json()
    assert validate(body) == []
    assert body["availability_checked"] is True and body["summary"] == {"available": 0, "total": 13}
    assert {f["status"] for f in body["features"]} == {"NOT_AVAILABLE"}
    assert {f["reason"] for f in body["features"]} == {"service_pending"}
    assert body["security"] == {"uploads_allowed": True, "agent_execution_allowed": False}


def test_functions_available_only_with_running_providers_identity_and_agents(static_dir):
    fake = FakeCore()
    fake.run("M03", "M04", "M05", "M07")  # identity (M14) missing: nothing is available
    fake.agents_allowed = True
    with make_client(fake, static_dir) as c:
        body = c.get("/api/v1/portal").json()
    assert validate(body) == [] and body["summary"]["available"] == 0
    fake.run("M14")
    fake.agents_allowed = False  # agentic functions stay restricted, the rest become available
    with make_client(fake, static_dir) as c:
        body = c.get("/api/v1/portal").json()
    reasons = {f["key"]: f["reason"] for f in body["features"]}
    assert reasons["attach_pdf"] is None and reasons["search"] is None and reasons["new_conversation"] == "security_restricted"
    fake.agents_allowed = True
    with make_client(fake, static_dir) as c:
        body = c.get("/api/v1/portal").json()
    assert validate(body) == [] and body["summary"]["available"] == 13


def test_degraded_provider_is_not_operational(static_dir):
    fake = FakeCore()
    fake.run("M05", "M06", health="degraded")
    with make_client(fake, static_dir) as c:
        search = next(f for f in c.get("/api/v1/portal").json()["features"] if f["key"] == "search")
    assert search["reason"] == "service_pending"


def test_platform_unreachable_gives_unknown_not_guesses(static_dir):
    fake = FakeCore()
    fake.up = False
    with make_client(fake, static_dir) as c:
        r = c.get("/api/v1/portal")
        ready = c.get("/health/ready").json()
    body = r.json()
    assert r.status_code == 200 and validate(body) == []
    assert body["availability_checked"] is False
    assert {(f["status"], f["reason"]) for f in body["features"]} == {("UNKNOWN", "platform_unreachable")}
    assert ready["status"] == "degraded"  # M02 keeps serving the portal (fault isolation)


def test_end_user_api_never_exposes_internal_components(static_dir):
    fake = FakeCore()
    fake.run("M03", "M04")
    with make_client(fake, static_dir) as c:
        for path in ("/api/v1/portal", "/api/v1/config"):
            text = c.get(path).text
            assert not INTERNAL.search(text), (path, INTERNAL.search(text))


# ---------------------------------------------------------------- HTTP security
def test_public_api_read_only_and_security_headers(static_dir):
    with make_client(FakeCore(), static_dir) as c:
        for method in ("post", "put", "patch", "delete"):
            assert getattr(c, method)("/api/v1/portal").status_code == 405
        r = c.get("/api/v1/portal", headers={"X-Correlation-ID": "corr-portal-0001"})
    assert r.headers["X-Correlation-ID"] == "corr-portal-0001"
    assert "default-src 'self'" in r.headers["Content-Security-Policy"] and "form-action 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Frame-Options"] == "DENY" and r.headers["Cache-Control"] == "no-store"


def test_spa_serving_blocks_path_traversal(static_dir):
    with make_client(FakeCore(), static_dir) as c:
        assert c.get("/").text.startswith("<!doctype html>")
        assert c.get("/assets/app.js").text == "console.log(1)"
        assert "outside" not in c.get("/../secret.txt").text
        assert "outside" not in c.get("/%2e%2e/secret.txt").text
        assert c.get("/api/v1/nope").status_code == 404


def test_ready_down_without_frontend(tmp_path):
    with make_client(FakeCore(), tmp_path / "missing") as c:
        r = c.get("/health/ready")
    assert r.status_code == 503 and r.json()["status"] == "down"


# ---------------------------------------------------------------- configuration
def test_config_is_fail_closed():
    with pytest.raises(ValueError):
        AssistantSettings(core_url="http://evil.example.com:8000")
    with pytest.raises(ValueError):
        AssistantSettings(bind_host="0.0.0.0")
    with pytest.raises(ValueError):
        AssistantSettings(self_register=True)
    with pytest.raises(ConfigError):
        AssistantSettings.from_env({"CDIP_M02_UNKNOWN": "x"})
    assert AssistantSettings.from_env({"CDIP_M02_CORE_URL": "http://cdip-core:8000"}).core_url == "http://cdip-core:8000"


# ---------------------------------------------------------------- registration in M00
def _registrar(fake: FakeCore, token: str | None):
    settings = AssistantSettings(environment="test", self_register=token is not None, registration_token=token)
    return Registrar(settings, CoreClient(settings.core_url, 1.0, token, transport=fake.transport()))


def test_self_registration_publishes_contract_and_starts():
    fake = FakeCore(token=TOKEN)
    asyncio.run(_registrar(fake, TOKEN).ensure_registered())
    assert fake.registered["M02"]["state"] == "starting"
    assert fake.contracts == ["assistant.portal-status"]
    assert fake.registered["M02"]["manifest"]["runtime"]["service"] == "cdip-m02"


def test_upgrade_re_registers_the_new_manifest_once():
    fake = FakeCore(token=TOKEN)
    fake.registered["M02"] = {"state": "running", "manifest": {"id": "M02", "version": "0.0.9"}}  # older version in M00
    reg = _registrar(fake, TOKEN)
    asyncio.run(reg.ensure_registered())
    assert fake.registered["M02"]["manifest"]["version"] == yaml.safe_load((MODULE_DIR / "module.yaml").read_text())["version"]
    assert fake.registered["M02"]["state"] == "starting"
    fake.registered["M02"]["state"] = "running"
    asyncio.run(reg.ensure_registered())  # same version: nothing is re-registered
    assert fake.registered["M02"]["state"] == "running"


def test_planned_m02_is_rejected_by_m00():
    fake = FakeCore(m02_status="planned", token=TOKEN)
    reg = _registrar(fake, TOKEN)
    asyncio.run(reg.ensure_registered())
    assert reg.state["status"] == "rejected" and "M02" not in fake.registered


def test_registration_tolerates_m00_outage():
    fake = FakeCore(token=TOKEN)
    fake.up = False
    reg = _registrar(fake, TOKEN)
    asyncio.run(reg.ensure_registered())
    assert reg.state["status"] == "core_unreachable"


# ---------------------------------------------------------------- isolation and stability (lessons from M01)
def test_readiness_follows_core_without_user_traffic(static_dir):
    fake = FakeCore()

    def ready_status(c: TestClient, expected: str) -> str:
        deadline = time.monotonic() + 5
        status = c.get("/health/ready").json()["status"]
        while status != expected and time.monotonic() < deadline:
            time.sleep(0.05)
            status = c.get("/health/ready").json()["status"]
        return status

    with make_client(fake, static_dir, core_poll_interval_s=0.05) as c:
        assert ready_status(c, "ok") == "ok"  # no /api/v1/portal request made
        fake.up = False
        assert ready_status(c, "degraded") == "degraded"
        fake.up = True
        assert ready_status(c, "ok") == "ok"


def test_keepalive_invariants_prevent_stale_connection_race():
    import cdip_assistant.__main__ as entry

    server_default_ka = inspect.signature(uvicorn.Config).parameters["timeout_keep_alive"].default
    assert CLIENT_KEEPALIVE_EXPIRY_S < server_default_ka
    pool = CoreClient("http://cdip-core:8000", 1.0)._client._transport._pool
    assert pool._keepalive_expiry == CLIENT_KEEPALIVE_EXPIRY_S
    assert entry.SERVER_KEEPALIVE_S > httpx.Limits().keepalive_expiry
    assert "timeout_keep_alive=SERVER_KEEPALIVE_S" in inspect.getsource(entry.main)


# ---------------------------------------------------------------- contract examples
@pytest.mark.parametrize("example", sorted((MODULE_DIR / "contracts/examples/assistant.portal-status").glob("*.json")),
                         ids=lambda p: p.name)
def test_contract_examples(example: Path):
    errors = validate(json.loads(example.read_text()))
    assert (errors == []) is example.name.startswith("valid-")


def test_cr0005_hysteresis_one_isolated_core_failure_is_not_an_outage(static_dir):
    fake = FakeCore()
    with make_client(fake, static_dir) as c:
        assert c.get("/api/v1/portal").json()["availability_checked"] is True
        fake.up = False
        first = c.get("/api/v1/portal").json()
        assert first["availability_checked"] is True  # last real result kept once
        second = c.get("/api/v1/portal").json()
        assert second["availability_checked"] is False and {f["status"] for f in second["features"]} == {"UNKNOWN"}
        fake.up = True
        assert c.get("/api/v1/portal").json()["availability_checked"] is True  # recovery is immediate
