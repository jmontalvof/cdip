"""M01 administration (CR-0007, phase H): admin-only sessions, CSRF, user management and audit through M14 with the
ADMIN's token, and REAL metrics (module stats, module /metrics, host /proc). The HTTP peers are in-memory fakes; the
deployed chain is exercised by the E2E suite."""

from __future__ import annotations

import json
import secrets
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from cdip_dashboard.app import create_app
from cdip_dashboard.config import ConfigError, DashboardSettings
from cdip_dashboard.core_client import CoreClient
from cdip_dashboard.metrics import HostReader, parse_prometheus, process_view
from m01_fake_core import FakeCore

MODULE_DIR = Path(__file__).resolve().parents[1]
SVC = secrets.token_urlsafe(32)
ADMIN_TOK, USER_TOK = "tok-admin-0000000000000000", "tok-user-00000000000000000"
CSRF = {"X-CDIP-Request": "1"}
OVERVIEW = json.loads((MODULE_DIR / "contracts/dashboard/v2/overview.schema.json").read_text())


class Peers:
    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.down: set[str] = set()

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        host, path = req.url.host, req.url.path
        if host in self.down:
            raise httpx.ConnectError("down", request=req)
        auth = req.headers.get("authorization", "")
        if host == "cdip-m14":
            if path == "/api/v1/auth/login":
                assert auth == f"Bearer {SVC}"
                body = json.loads(req.content)
                who = {("admin", "Admin12345"): (ADMIN_TOK, "ADMINISTRADOR"), ("ana", "Usuario123"): (USER_TOK, "USUARIO")}
                hit = who.get((body["username"], body["password"]))
                if not hit:
                    return httpx.Response(401, json={"error": {"code": "invalid_credentials", "message": "Usuario o contraseña incorrectos."}})
                return httpx.Response(200, json={"token": hit[0], "expires_at": "z", "user": {"username": body["username"],
                                                                                                "display_name": "X", "role": hit[1]}})
            if path == "/api/v1/auth/introspect":
                tok = json.loads(req.content)["token"]
                role = {ADMIN_TOK: "ADMINISTRADOR", USER_TOK: "USUARIO"}.get(tok)
                return httpx.Response(200, json={"active": True, "kind": "user", "subject": f"user:{tok[:8]}", "role": role}
                                      if role else {"active": False})
            if path == "/api/v1/auth/logout":
                return httpx.Response(200, json={"logged_out": True})
            if auth != f"Bearer {ADMIN_TOK}" and path != "/api/v1/stats":
                return httpx.Response(403, json={"error": {"code": "forbidden", "message": "Sin permiso."}})
            if path == "/api/v1/users/me":
                return httpx.Response(200, json={"user_id": "u", "username": "admin", "display_name": "Admin", "role": "ADMINISTRADOR", "expires_at": "z"})
            if path == "/api/v1/users" and req.method == "GET":
                return httpx.Response(200, json={"items": [{"id": "0193a2b4-0000-7000-8000-000000000009", "username": "ana", "role": "USUARIO"}]})
            if path == "/api/v1/users" and req.method == "POST":
                return httpx.Response(201, json={"id": "0193a2b4-0000-7000-8000-00000000000a", **json.loads(req.content)})
            if path.startswith("/api/v1/users/") and req.method == "PATCH":
                if json.loads(req.content).get("role") == "SUPERUSUARIO":
                    return httpx.Response(422, json={"error": {"code": "invalid_request", "message": "Rol no válido", "detail": "asyncpg at cdip-pg"}})
                return httpx.Response(200, json={"id": path.rsplit("/", 1)[1], **json.loads(req.content)})
            if path == "/api/v1/audit":
                return httpx.Response(200, json={"items": [{"seq": 1, "action": "auth.login", "outcome": "ok"}]})
        if host == "cdip-m03" and path == "/api/v1/admin/storage-settings":
            if auth != f"Bearer {ADMIN_TOK}":
                return httpx.Response(403, json={"error": {"code": "forbidden", "message": "Sin permiso."}})
            if req.method == "PUT" and json.loads(req.content).get("storage_quota_bytes", 0) <= 0:
                return httpx.Response(422, json={"error": {"code": "invalid_settings",
                                                           "message": "La configuración de almacenamiento no es válida."}})
            return httpx.Response(200, json={"revision": 1 if req.method == "PUT" else 0})
        if host == "cdip-m07" and path.startswith("/api/v1/llm/"):
            if auth != f"Bearer {ADMIN_TOK}":
                return httpx.Response(403, json={"error": {"code": "forbidden", "message": "Sin permiso."}})
            if path.endswith("/config"):
                return httpx.Response(200, json={"active": {"provider": "ollama"}, "providers": [], "vault_available": True})
            if path.endswith("/activate"):
                body = json.loads(req.content)
                if body["provider"] != "ollama" and not body.get("confirm_external"):
                    return httpx.Response(409, json={"error": {"code": "external_confirmation_required",
                                                               "message": "Este proveedor es externo: confirma explícitamente."}})
                return httpx.Response(200, json={"activated": True, "message": "Configuración activada sin reiniciar."})
            if path.endswith("/rollback"):
                return httpx.Response(200, json={"restored": True})
            return httpx.Response(200, json={"status": "ok", "models": []})
        if path == "/api/v1/stats":
            assert auth == f"Bearer {SVC}"  # M01's own service identity
            return httpx.Response(200, json={
                "cdip-m03": {"documents": {"stored": 7}, "stored_bytes": 3145728},
                "cdip-m04": {"pages": 120, "jobs": {"queued": 2}},
                "cdip-m05": {"chunks": 340, "searches_24h": 12},
                "cdip-m07": {"queries_24h": 9, "avg_latency_ms_24h": 15500},
                "cdip-m14": {"active_sessions": 3, "denied_last_24h": 1}}[host])
        return httpx.Response(404)


@pytest.fixture
def proc(tmp_path):
    d = tmp_path / "proc"
    d.mkdir()
    (d / "loadavg").write_text("1.50 1.20 0.90 2/300 1234\n")
    (d / "meminfo").write_text("MemTotal:       16000000 kB\nMemFree: 1 kB\nMemAvailable:    4000000 kB\n")
    (d / "uptime").write_text("3600.5 1000.0\n")
    (d / "stat").write_text("cpu  100 0 100 800 0 0 0 0 0 0\n")
    return d


@pytest.fixture
def env(tmp_path, proc):
    peers = Peers()
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html><title>CDIP</title>")
    s = DashboardSettings(environment="test", static_dir=static, cache_ttl_s=0, core_poll_interval_s=0, metrics_poll_interval_s=0,
                          iam_url="http://cdip-m14:8000", repository_url="http://cdip-m03:8000", docintel_url="http://cdip-m04:8000",
                          vectors_url="http://cdip-m05:8000", rag_url="http://cdip-m07:8000", service_token=SVC, proc_dir=proc)
    fake = FakeCore()
    for entry in fake.catalog:  # the 8 modules implemented, as on the deployed platform
        entry["status"] = "implemented"
    app = create_app(s, client=CoreClient(s.core_url, 1.0, None, transport=fake.transport()), transport=httpx.MockTransport(peers.handle))
    with TestClient(app, base_url="http://127.0.0.1:17001") as c:
        yield c, peers


def admin(c):
    c.cookies.set("cdip_admin_session", ADMIN_TOK)


# ------------------------------------------------------------------ configuration
@pytest.mark.parametrize("env_vars", [{"CDIP_M01_REPOSITORY_URL": "http://cdip-m03:8000"},  # no service token
                                      {"CDIP_M01_IAM_URL": "https://evil.example"},
                                      {"CDIP_M01_SERVICE_TOKEN_FILE": "/nonexistent"}])
def test_configuration_is_fail_closed(env_vars):
    with pytest.raises(ConfigError):
        DashboardSettings.from_env(env_vars)


# ------------------------------------------------------------------ sessions
def test_only_administrators_can_sign_in(env):
    c, _ = env
    r = c.post("/api/v2/session/login", json={"username": "ana", "password": "Usuario123"}, headers=CSRF)
    assert r.status_code == 403 and r.json()["error"]["code"] == "admin_required" and "set-cookie" not in r.headers
    r = c.post("/api/v2/session/login", json={"username": "admin", "password": "mala"}, headers=CSRF)
    assert r.status_code == 401
    r = c.post("/api/v2/session/login", json={"username": "admin", "password": "Admin12345"}, headers=CSRF)
    assert r.status_code == 200 and ADMIN_TOK not in r.text
    assert "HttpOnly" in r.headers["set-cookie"] and "samesite=strict" in r.headers["set-cookie"].lower()
    assert c.get("/api/v2/session").json()["role"] == "ADMINISTRADOR"


def test_admin_api_requires_an_admin_session_and_csrf(env):
    c, _ = env
    assert c.get("/api/v2/admin/metrics").status_code == 401
    c.cookies.set("cdip_admin_session", USER_TOK)
    assert c.get("/api/v2/admin/users").status_code == 403
    admin(c)
    assert c.post("/api/v2/admin/users", json={"username": "x"}).status_code == 403  # no CSRF header
    r = c.post("/api/v2/admin/users", json={"username": "x"}, headers={**CSRF, "Origin": "http://evil.example"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"
    assert c.post("/api/v1/overview").status_code == 405  # public API stays read-only


# ------------------------------------------------------------------ users and audit (admin's own token)
def test_user_management_uses_the_admins_token(env):
    c, peers = env
    admin(c)
    assert c.get("/api/v2/admin/users").json()["items"][0]["username"] == "ana"
    r = c.post("/api/v2/admin/users", json={"username": "luis", "display_name": "Luis", "role": "USUARIO", "password": "Clave12345"}, headers=CSRF)
    assert r.status_code == 201
    req = peers.calls[-1]
    assert req.headers["authorization"] == f"Bearer {ADMIN_TOK}" and SVC not in str(req.headers)
    r = c.patch("/api/v2/admin/users/0193a2b4-0000-7000-8000-000000000009", json={"active": False}, headers=CSRF)
    assert r.status_code == 200 and r.json()["active"] is False
    r = c.patch("/api/v2/admin/users/0193a2b4-0000-7000-8000-000000000009", json={"role": "SUPERUSUARIO"}, headers=CSRF)
    assert r.status_code == 422 and "cdip-pg" not in r.text  # no internal details
    assert c.patch("/api/v2/admin/users/no-es-un-id", json={}, headers=CSRF).status_code == 404
    assert c.get("/api/v2/admin/audit?limit=5").json()["items"][0]["action"] == "auth.login"


# ------------------------------------------------------------------ real metrics
def test_metrics_are_real_and_feed_the_indicators(env):
    c, _ = env
    admin(c)
    m = c.get("/api/v2/admin/metrics").json()
    assert m["stats"]["M03"]["status"] == "ok" and m["stats"]["M03"]["data"]["documents"]["stored"] == 7
    assert m["host"]["load"] == {"1m": 1.5, "5m": 1.2, "15m": 0.9}
    assert m["host"]["memory"]["used_percent"] == 75.0 and m["host"]["uptime_s"] == 3600
    ov = c.get("/api/v1/overview").json()
    assert list(Draft202012Validator(OVERVIEW).iter_errors(ov)) == []
    inds = {i["key"]: i for i in ov["indicators"]}
    assert (inds["documents_stored"]["value"], inds["documents_stored"]["status"]) == (7, "AVAILABLE")
    assert (inds["storage_used"]["value"], inds["storage_used"]["unit"]) == (3.0, "MiB")
    assert inds["answer_latency"]["value"] == 15.5 and inds["active_sessions"]["value"] == 3
    assert inds["host_memory"]["value"] == 75.0 and inds["host_load"]["value"] == 1.5
    assert ov["resources"]["platform"]["status"] == "AVAILABLE"


def test_a_failing_source_is_unavailable_and_never_estimated(env):
    c, peers = env
    admin(c)
    peers.down.add("cdip-m05")
    m = c.get("/api/v2/admin/metrics").json()
    assert m["stats"]["M05"]["status"] == "unavailable" and m["stats"]["M03"]["status"] == "ok"  # fault isolation
    inds = {i["key"]: i for i in c.get("/api/v1/overview").json()["indicators"]}
    assert inds["chunks_indexed"]["status"] == "UNAVAILABLE" and inds["chunks_indexed"]["value"] is None
    assert inds["documents_stored"]["status"] == "AVAILABLE"


def test_prometheus_parsing_and_process_view():
    text = ('# TYPE x counter\ncdip_m03_http_requests_total{path="/a",status="200"} 5\n'
            'cdip_m03_http_requests_total{path="/b",status="404"} 2\ncdip_m03_process_max_rss_bytes 1048576\n'
            'cdip_m03_uptime_seconds 42\ngarbage line\n')
    m = parse_prometheus(text)
    assert m["cdip_m03_http_requests_total"] == 7
    assert process_view("M03", m) == {"rss_bytes": 1048576, "uptime_s": 42, "http_requests_total": 7}
    assert process_view("M00", {}) == {"rss_bytes": None, "uptime_s": None, "http_requests_total": None}


def test_host_reader_handles_missing_files(tmp_path):
    snap = HostReader(tmp_path / "nothing", tmp_path).snapshot()
    assert snap["load"] is None and snap["memory"] is None and snap["disk"]["total_bytes"] > 0


# ------------------------------------------------------------------ «Motor de IA» (LLM provider administration in M07)
def test_ai_provider_admin_is_proxied_with_the_admins_token(env):
    c, peers = env
    assert c.get("/api/v2/admin/ai/config").status_code == 401
    c.cookies.set("cdip_admin_session", USER_TOK)
    assert c.get("/api/v2/admin/ai/config").status_code == 403
    admin(c)
    assert c.get("/api/v2/admin/ai/config").json()["active"]["provider"] == "ollama"
    assert peers.calls[-1].headers["authorization"] == f"Bearer {ADMIN_TOK}" and peers.calls[-1].url.host == "cdip-m07"
    body = {"provider": "openai", "fast_model": "a", "precise_model": "b"}
    assert c.post("/api/v2/admin/ai/activate", json=body).status_code == 403  # CSRF
    r = c.post("/api/v2/admin/ai/activate", json=body, headers=CSRF)
    assert r.status_code == 409 and "externo" in r.json()["error"]["message"]
    assert c.post("/api/v2/admin/ai/activate", json={**body, "confirm_external": True}, headers=CSRF).json()["activated"] is True
    assert c.post("/api/v2/admin/ai/rollback", headers=CSRF).json()["restored"] is True
    assert c.post("/api/v2/admin/ai/test", json={"provider": "ollama", "fast_model": "a", "precise_model": "b"}, headers=CSRF).status_code == 200
    assert c.post("/api/v2/admin/ai/delete-all", json={}, headers=CSRF).status_code == 404  # allow-list


def test_storage_settings_are_admin_only_proxied_with_the_admins_token(env):
    """CR-0009: «Archivos y cargas» reads and writes the repository settings; M03 authorises and audits."""
    c, peers = env
    assert c.get("/api/v2/admin/storage").status_code == 401
    c.cookies.set("cdip_admin_session", USER_TOK)
    assert c.get("/api/v2/admin/storage").status_code == 403
    admin(c)
    assert c.get("/api/v2/admin/storage").json() == {"revision": 0}
    assert peers.calls[-1].url.host == "cdip-m03" and peers.calls[-1].headers["authorization"] == f"Bearer {ADMIN_TOK}"
    assert c.put("/api/v2/admin/storage", json={"storage_quota_bytes": 5}).status_code == 403  # CSRF
    assert c.put("/api/v2/admin/storage", json={"storage_quota_bytes": 5}, headers=CSRF).json() == {"revision": 1}
    r = c.put("/api/v2/admin/storage", json={"storage_quota_bytes": 0}, headers=CSRF)
    assert r.status_code == 422 and "no es válida" in r.json()["error"]["message"]
