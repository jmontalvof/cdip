"""M01 backend: honesty rules, contracts, fault isolation, registration, security."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import warnings
from pathlib import Path

import httpx
import pytest
from jsonschema import Draft202012Validator

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    from fastapi.testclient import TestClient

from cdip_dashboard.app import create_app
from cdip_dashboard.config import ConfigError, DashboardSettings, clamp_refresh
from cdip_dashboard.core_client import CoreClient
from cdip_dashboard.events import EventLog
from cdip_dashboard.overview import visual_status
from cdip_dashboard.registration import Registrar
from cdip_dashboard.resources import CgroupReader

from m01_fake_core import FakeCore

MODULE_DIR = Path(__file__).resolve().parents[1]
TOKEN = secrets.token_urlsafe(32)
SCHEMAS = {p.stem.replace(".schema", ""): json.loads(p.read_text())
           for p in (MODULE_DIR / "contracts/dashboard/v1").glob("*.schema.json")}
SCHEMAS["overview"] = json.loads((MODULE_DIR / "contracts/dashboard/v2/overview.schema.json").read_text())  # CR-0007


def validate(name: str, payload) -> list[str]:
    return [e.message for e in Draft202012Validator(SCHEMAS[name]).iter_errors(payload)]


@pytest.fixture
def static_dir(tmp_path: Path) -> Path:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>CDIP</title>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path.parent / "secret.txt").write_text("outside static root")
    return tmp_path


def make_client(fake: FakeCore, static_dir: Path, **kw) -> TestClient:
    kw.setdefault("core_poll_interval_s", 0)  # deterministic M00 traffic; the poll has its own test
    kw.setdefault("metrics_poll_interval_s", 0)
    settings = DashboardSettings(environment="test", static_dir=static_dir, cache_ttl_s=0, **kw)
    core = CoreClient(settings.core_url, 1.0, kw.get("registration_token"), transport=fake.transport())
    return TestClient(create_app(settings, client=core))


# ---------------------------------------------------------------- status mapping
@pytest.mark.parametrize("args,expected", [
    (("planned", False, None, None, True), "NOT_IMPLEMENTED"),
    (("implemented", False, None, None, True), "DEGRADED"),
    (("implemented", True, "running", "ok", True), "HEALTHY"),
    (("implemented", True, "starting", None, True), "PROCESSING"),
    (("implemented", True, "registered", None, True), "PROCESSING"),
    (("implemented", True, "running", "inactive", True), "PROCESSING"),
    (("implemented", True, "degraded", "degraded", True), "DEGRADED"),
    (("implemented", True, "running", "unknown", True), "DEGRADED"),
    (("implemented", True, "failed", None, True), "ERROR"),
    (("implemented", True, "running", "down", True), "ERROR"),
    (("implemented", True, "running", "ok", False), "UNKNOWN"),
    (("planned", False, None, None, False), "UNKNOWN"),
])
def test_visual_status_mapping(args, expected):
    assert visual_status(*args)[0] == expected


def test_core_unreachable_is_error_for_m00():
    assert visual_status("implemented", True, "running", "ok", False, is_core=True)[0] == "ERROR"


# ---------------------------------------------------------------- contracts
@pytest.mark.parametrize("example", sorted((MODULE_DIR / "contracts/examples").glob("*/*.json")),
                         ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_contract_examples(example: Path):
    errors = validate(example.parent.name.split(".", 1)[1], json.loads(example.read_text()))
    assert (errors == []) == example.name.startswith("valid")


def test_manifest_declares_exactly_its_contract_files():
    import yaml
    manifest = yaml.safe_load((MODULE_DIR / "module.yaml").read_text())
    declared = {p["path"] for p in manifest["contracts"]["provides"]}
    files = {str(p.relative_to(MODULE_DIR)) for p in MODULE_DIR.glob("contracts/*/v*/*.schema.json")}
    assert declared <= files
    # files not declared may only be superseded, immutable older versions of a declared contract (CR-0007: overview v1)
    assert {f for f in files - declared} == {"contracts/dashboard/v1/overview.schema.json"}
    assert all(c.startswith("dashboard.") for c in manifest["capabilities"])
    assert manifest["data"] == {"owns_schemas": [], "owns_buckets": []}


# ---------------------------------------------------------------- overview honesty
def test_overview_uses_only_real_data(static_dir):
    fake = FakeCore(m01_status="planned")
    with make_client(fake, static_dir) as c:
        ov = c.get("/api/v1/overview").json()
    assert validate("overview", ov) == []
    assert ov["platform"] == {"name": "Cognitive Document Intelligence Platform", "acronym": "CDIP"}
    assert len(ov["modules"]) == 8 and len({m["id"] for m in ov["modules"]}) == 8  # CR-0007
    status = {m["id"]: m["visual_status"] for m in ov["modules"]}
    assert status["M00"] == "HEALTHY"
    assert all(status[m] == "NOT_IMPLEMENTED" for m in ("M01", "M02", "M03", "M04", "M05", "M07", "M14"))
    inds = {i["key"]: i for i in ov["indicators"]}
    for key in ("documents_stored", "pages_processed", "chunks_indexed", "queries_total", "active_sessions"):
        assert inds[key]["status"] == "NOT_IMPLEMENTED" and inds[key]["value"] is None, key
    assert inds["guardrails"]["value"] == "FAIL_CLOSED" and "harness" not in inds  # CR-0007
    assert inds["services_status"]["value"] == "OK" and inds["contracts_registered"]["value"] == 23
    assert inds["m01_memory"]["status"] == "UNAVAILABLE" and inds["m01_memory"]["value"] is None
    assert ov["safety"]["mode"] == "fail_closed" and ov["safety"]["agent_execution_allowed"] is False


def test_implemented_unregistered_m01_is_not_shown_healthy(static_dir):
    with make_client(FakeCore(m01_status="implemented"), static_dir) as c:
        m01 = next(m for m in c.get("/api/v1/overview").json()["modules"] if m["id"] == "M01")
    assert m01["visual_status"] == "DEGRADED" and m01["registered"] is False


def test_provider_implemented_without_metrics_contract_is_unavailable(static_dir):
    fake = FakeCore()
    fake.catalog[3]["status"] = "implemented"  # M03 implemented, but publishes no metrics contract yet
    with make_client(fake, static_dir) as c:
        ind = next(i for i in c.get("/api/v1/overview").json()["indicators"] if i["key"] == "documents_stored")
    assert ind["status"] == "UNAVAILABLE" and ind["value"] is None


# ---------------------------------------------------------------- fault isolation
def test_m01_survives_m00_outage_and_recovers(static_dir):
    fake = FakeCore()
    with make_client(fake, static_dir) as c:
        assert c.get("/api/v1/overview").json()["core"]["reachable"] is True
        fake.up = False
        first = c.get("/api/v1/overview").json()  # CR-0005: one isolated failure keeps the last real snapshot
        assert first["core"]["reachable"] is True
        ov = c.get("/api/v1/overview")  # second consecutive failure: unreachable
        assert ov.status_code == 200
        body = ov.json()
        assert validate("overview", body) == []
        assert body["core"] == {**body["core"], "reachable": False, "status": "unreachable"}
        status = {m["id"]: m["visual_status"] for m in body["modules"]}
        assert status["M00"] == "ERROR" and {status[m] for m in ("M01", "M02", "M03", "M04", "M05", "M07", "M14")} == {"UNKNOWN"}
        assert all(i["value"] is None for i in body["indicators"] if i["source"].startswith("M00"))
        assert c.get("/health/live").status_code == 200
        ready = c.get("/health/ready").json()
        assert ready["status"] == "degraded" and ready["module_id"] == "M01"
        fake.up = True
        assert c.get("/api/v1/overview").json()["core"]["reachable"] is True
        types = [e["type"] for e in c.get("/api/v1/events").json()["events"]]
    assert "core.unreachable" in types and "core.reachable" in types
    assert types.count("module.status_changed") >= 2


def test_events_follow_contract_and_include_m00_history(static_dir):
    with make_client(FakeCore(), static_dir) as c:
        c.get("/api/v1/overview")
        events = c.get("/api/v1/events?limit=50").json()["events"]
    assert events and all(validate("event", e) == [] for e in events)
    assert any(e["type"] == "module.lifecycle" and e["source"] == "M00" for e in events)
    assert any(e["type"] == "dashboard.started" for e in events)


def test_correlation_id_propagated_to_m00(static_dir):
    fake = FakeCore()
    with make_client(fake, static_dir) as c:
        r = c.get("/api/v1/overview", headers={"X-Correlation-ID": "corr-dashboard-01"})
    assert r.headers["X-Correlation-ID"] == "corr-dashboard-01"
    assert {req.headers["x-correlation-id"] for req in fake.requests} == {"corr-dashboard-01"}


# ---------------------------------------------------------------- registration
def _registrar(fake: FakeCore, token: str | None):
    settings = DashboardSettings(environment="test", self_register=token is not None, registration_token=token)
    client = CoreClient(settings.core_url, 1.0, token, transport=fake.transport())
    return Registrar(settings, client, EventLog()), client


def test_self_registration_sequence():
    fake = FakeCore(m01_status="implemented", token=TOKEN)
    reg, client = _registrar(fake, TOKEN)
    asyncio.run(reg.ensure_registered())
    posts = [(r.url.path, json.loads(r.content)) for r in fake.requests if r.method == "POST"]
    assert [p for p, _ in posts] == ["/api/v1/modules/register", "/api/v1/contracts", "/api/v1/contracts",
                                     "/api/v1/modules/register", "/api/v1/modules/M01/lifecycle"]
    assert posts[0][1]["contracts"]["provides"] == [] and len(posts[3][1]["contracts"]["provides"]) == 2
    assert posts[3][1]["runtime"]["base_url"] == "http://cdip-m01:8000"
    assert posts[4][1]["target_state"] == "starting"
    assert reg.status()["status"] == "registered" and fake.registered["M01"]["state"] == "starting"
    fake.requests.clear()
    asyncio.run(reg.ensure_registered())  # already registered: no writes
    assert not [r for r in fake.requests if r.method == "POST"]
    del fake.registered["M01"]  # M00 restarted (in-memory registry)
    asyncio.run(reg.ensure_registered())
    assert "M01" in fake.registered


def test_registration_rejected_while_planned():
    fake = FakeCore(m01_status="planned", token=TOKEN)
    reg, _ = _registrar(fake, TOKEN)
    asyncio.run(reg.ensure_registered())
    assert reg.status()["status"] == "rejected" and "planned" in reg.status()["detail"]


def test_registration_handles_core_down_and_disabled_writes():
    fake = FakeCore(token=TOKEN)
    fake.up = False
    reg, _ = _registrar(fake, TOKEN)
    asyncio.run(reg.ensure_registered())
    assert reg.status()["status"] == "core_unreachable"
    fake = FakeCore(token=None)
    reg, _ = _registrar(fake, TOKEN)
    asyncio.run(reg.ensure_registered())
    assert reg.status()["status"] == "rejected"
    reg, _ = _registrar(FakeCore(), None)
    assert reg.status()["status"] == "disabled"


# ---------------------------------------------------------------- security
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_read_only_api(static_dir, method):
    with make_client(FakeCore(), static_dir) as c:
        for path in ("/api/v1/overview", "/api/v1/upload", "/api/v1/documents", "/"):
            assert c.request(method, path).status_code == 405


def test_security_headers_and_no_cache(static_dir):
    with make_client(FakeCore(), static_dir) as c:
        r = c.get("/")
        api = c.get("/api/v1/config")
    assert "script-src 'self'" in r.headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Frame-Options"] == "DENY" and r.headers["X-Content-Type-Options"] == "nosniff"
    assert api.headers["Cache-Control"] == "no-store"
    cfg = api.json()
    assert cfg["refresh"] == {"min_s": 1, "max_s": 10, "default_s": 5}
    assert cfg["capabilities"] == {"document_upload": False, "agent_execution": False, "administration": False}
    assert cfg["assistant_portal_url"] == "http://localhost:17002"  # CR-0003 part B: link only, loopback


def test_static_serving_blocks_traversal(static_dir):
    with make_client(FakeCore(), static_dir) as c:
        assert c.get("/assets/app.js").text == "console.log(1)"
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt"):
            assert "outside static root" not in c.get(path).text
        assert c.get("/api/v1/unknown").status_code == 404
        assert c.get("/api/v1/modules/../../etc").status_code == 404
        assert c.get("/api/v1/modules/X99").status_code == 404


def test_frontend_missing_means_not_ready(tmp_path):
    with make_client(FakeCore(), tmp_path) as c:
        c.get("/api/v1/overview")
        assert c.get("/health/ready").status_code == 503
        assert c.get("/").status_code == 503


def test_unhandled_error_is_generic(static_dir):
    """An unexpected exception (not a network error) must yield a generic 500 without internals."""
    def explode(request):
        raise RuntimeError("password=hunter2 internal detail")

    settings = DashboardSettings(environment="test", static_dir=static_dir, cache_ttl_s=0)
    app = create_app(settings, client=CoreClient(settings.core_url, 1, transport=httpx.MockTransport(explode)))
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/api/v1/overview", headers={"X-Correlation-ID": "corr-boom-0001"})
    assert r.status_code == 500
    assert r.json() == {"error": "internal error", "correlation_id": "corr-boom-0001"}
    assert "hunter2" not in r.text and "Traceback" not in r.text


# ---------------------------------------------------------------- configuration
def test_secure_defaults_and_refresh_clamp():
    s = DashboardSettings()
    assert s.bind_host == "127.0.0.1" and s.self_register is False and 1 <= s.refresh_default_s <= 10
    assert [clamp_refresh(v) for v in (0, 1, 5.4, 10, 99)] == [1, 1, 5, 10, 10]


@pytest.mark.parametrize("env", [
    {"CDIP_M01_CORE_URL": "http://aris-core-hub:8080"},
    {"CDIP_M01_CORE_URL": "http://169.254.169.254"},
    {"CDIP_M01_CORE_URL": "http://user:pw@cdip-core:8000"},
    {"CDIP_M01_CORE_URL": "file:///etc/passwd"},
    {"CDIP_M01_BIND_HOST": "0.0.0.0"},
    {"CDIP_M01_REFRESH_DEFAULT_S": "30"},
    {"CDIP_M01_REFRESH_DEFAULT_S": "0"},
    {"CDIP_M01_SELF_REGISTER": "true"},
    {"CDIP_M01_TYPO": "x"},
])
def test_invalid_configuration_rejected(env):
    with pytest.raises(ConfigError):
        DashboardSettings.from_env(env)


def test_token_never_rendered(tmp_path):
    f = tmp_path / "t"
    f.write_text(TOKEN)
    s = DashboardSettings.from_env({"CDIP_M01_REGISTRATION_TOKEN_FILE": str(f), "CDIP_M01_SELF_REGISTER": "true"})
    assert s.registration_token.get_secret_value() == TOKEN
    assert TOKEN not in repr(s) and TOKEN not in s.model_dump_json()


def test_cgroup_reader(tmp_path):
    (tmp_path / "memory.current").write_text("52428800\n")
    (tmp_path / "memory.max").write_text("201326592\n")
    (tmp_path / "pids.current").write_text("3\n")
    (tmp_path / "cpu.stat").write_text("usage_usec 1000000\nuser_usec 1\n")
    snap = CgroupReader(tmp_path).snapshot()
    assert snap["memory_bytes"] == 52428800 and snap["memory_limit_bytes"] == 201326592 and snap["pids"] == 3
    assert snap["cpu_percent"] is None  # needs two samples: never estimated
    assert CgroupReader(tmp_path / "missing").snapshot() is None


def test_keepalive_invariants_prevent_stale_connection_race():
    """Regression: running->degraded->running flaps (ReadError/RemoteProtocolError) caused by reusing pooled
    connections that the peer's uvicorn closes after its keep-alive (default 5 s, same as httpx's default)."""
    import inspect

    import uvicorn

    import cdip_dashboard.__main__ as entry
    from cdip_dashboard import core_client

    server_default_ka = inspect.signature(uvicorn.Config).parameters["timeout_keep_alive"].default
    httpx_default_expiry = httpx.Limits().keepalive_expiry
    # M01 -> M00: client pool forgets idle sockets before M00's server closes them.
    assert core_client.CLIENT_KEEPALIVE_EXPIRY_S < server_default_ka
    pool = CoreClient("http://cdip-core:8000", 1.0)._client._transport._pool
    assert pool._keepalive_expiry == core_client.CLIENT_KEEPALIVE_EXPIRY_S
    # M00 -> M01: M01's server keeps sockets open longer than M00's probe client (httpx default) reuses them.
    assert entry.SERVER_KEEPALIVE_S > httpx_default_expiry
    assert "timeout_keep_alive=SERVER_KEEPALIVE_S" in inspect.getsource(entry.main)


def test_readiness_follows_core_without_browser_traffic(static_dir):
    """Regression: after an M00 outage M01 stayed 'degraded' in M00 until someone opened the dashboard, because the
    reachability flag was only refreshed by /api/v1/overview requests. The background poll keeps it current."""
    import time

    fake = FakeCore()

    def ready_status(c: TestClient, expected: str) -> str:
        deadline = time.monotonic() + 5
        status = c.get("/health/ready").json()["status"]
        while status != expected and time.monotonic() < deadline:
            time.sleep(0.05)
            status = c.get("/health/ready").json()["status"]
        return status

    with make_client(fake, static_dir, core_poll_interval_s=0.05) as c:
        assert ready_status(c, "ok") == "ok"          # no /api/v1/overview request made at any point
        fake.up = False
        assert ready_status(c, "degraded") == "degraded"
        fake.up = True
        assert ready_status(c, "ok") == "ok"
        types = [e["type"] for e in c.get("/api/v1/events?limit=50").json()["events"]]
        assert "core.unreachable" in types and "core.reachable" in types


def test_core_poll_can_be_disabled_and_is_bounded():
    assert DashboardSettings(core_poll_interval_s=0).core_poll_interval_s == 0
    assert DashboardSettings().core_poll_interval_s == 10.0
    with pytest.raises(ValueError):
        DashboardSettings(core_poll_interval_s=-1)
    with pytest.raises(ValueError):
        DashboardSettings(core_poll_interval_s=301)


# ---------------------------------------------------------------- CR-0003: Spanish (es-ES) presentation texts
ENGLISH_TECH = re.compile(r"\b(running|starting|registered|discovered|planned|implemented|HEALTHY|NOT_IMPLEMENTED|"
                          r"UNKNOWN|DEGRADED|health ok|registered via|core bootstrap|Observability)\b")


def test_event_messages_are_spanish_and_keep_technical_types(static_dir):
    fake = FakeCore()
    with make_client(fake, static_dir) as c:
        c.get("/api/v1/overview")
        fake.up = False
        c.get("/api/v1/overview")
        c.get("/api/v1/overview")  # CR-0005: unreachable after 2 consecutive failures
        fake.up = True
        c.get("/api/v1/overview")
        events = c.get("/api/v1/events?limit=200").json()["events"]
    assert all(validate("event", e) == [] for e in events)
    types = {e["type"] for e in events}
    assert {"module.lifecycle", "module.status_changed", "core.unreachable", "core.reachable"} <= types  # unchanged
    leaks = [e["message"] for e in events if ENGLISH_TECH.search(e["message"])]
    assert leaks == []
    messages = " | ".join(e["message"] for e in events)
    assert "Núcleo (M00): Descubierto → Registrado" in messages or "Núcleo (M00): Registrado → Arrancando" in messages
    assert "No implementado → Sin datos" in messages
    assert "El núcleo (M00) no está accesible" in messages and "vuelve a estar accesible" in messages


def test_overview_texts_are_spanish_but_technical_values_unchanged(static_dir):
    with make_client(FakeCore(), static_dir) as c:
        ov = c.get("/api/v1/overview").json()
    assert validate("overview", ov) == []
    inds = {i["key"]: i for i in ov["indicators"]}
    assert inds["queries_total"]["label"] == "Consultas al asistente (24 h)"
    assert inds["queries_total"]["detail"] == "Motor RAG (M07): no implementado"
    assert inds["queries_total"]["status"] == "NOT_IMPLEMENTED"      # contract value unchanged
    assert inds["guardrails"]["value"] == "FAIL_CLOSED"              # contract value unchanged (UI translates it)
    assert "Motor RAG (M07)" in inds["guardrails"]["detail"]
    assert ov["resources"]["platform"]["status"] == "UNAVAILABLE"  # no metrics collected in this test
    for m in ov["modules"]:
        assert not ENGLISH_TECH.search(m["detail"]), m["detail"]
    assert {m["visual_status"] for m in ov["modules"]} <= {"HEALTHY", "NOT_IMPLEMENTED", "DEGRADED", "PROCESSING"}


def test_backend_and_frontend_share_one_dictionary():
    from cdip_dashboard import i18n_es

    assert i18n_es.DICTIONARY_PATH == MODULE_DIR / "i18n" / "es-ES.json"
    source = (MODULE_DIR / "frontend/src/i18n/index.ts").read_text(encoding="utf-8")
    assert 'from "../../../i18n/es-ES.json"' in source
    d = i18n_es.dictionary()
    assert d["locale"] == "es-ES" and sorted(d["modules"]) == ["M00", "M01", "M02", "M03", "M04", "M05", "M07", "M14"]
    assert i18n_es.m00_text("timeout after 2.0s") == "tiempo de espera agotado (2.0 s)"
    assert i18n_es.m00_text("unexpected text") == "«unexpected text»"
    assert i18n_es.label("lifecycle", "brand_new") == "brand_new"  # unknown values are never hidden


def test_assistant_portal_url_is_loopback_only():
    assert DashboardSettings(assistant_portal_url="http://127.0.0.1:17002/").assistant_portal_url == "http://127.0.0.1:17002"
    for bad in ("http://evil.example.com:17002", "javascript:alert(1)", "http://user:pw@localhost:17002",
                "http://localhost:17002/x?y=1", "ftp://localhost"):
        with pytest.raises(ValueError):
            DashboardSettings(assistant_portal_url=bad)
