"""Backend-for-frontend of the portal: configuration, session cookie, CSRF, allow-listed proxy with the USER's token,
error hygiene, streaming, and the editor API flow (open → edit → validate → confirm → new version) against an
in-memory fake of the repository and identity services. The PDFs are real; only the HTTP peers are simulated here
(the deployed chain is exercised by the E2E suite)."""

from __future__ import annotations

import base64
import json
import secrets
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from cdip_assistant.app import create_app
from cdip_assistant.config import AssistantSettings, ConfigError
from cdip_assistant.core_client import CoreClient
from m02_fake_core import FakeCore
from m02_pdf_fixtures import png_bytes, rich_pdf, signed_pdf

SVC = secrets.token_urlsafe(32)
DOC = "0193a2b4-0000-7000-8000-000000000001"
DOC2 = "0193a2b4-0000-7000-8000-000000000002"
SIGNED = "0193a2b4-0000-7000-8000-000000000003"
USERS = {"tok-ana-000000000000000000": ("user:ana", "ana", "USUARIO"), "tok-luis-00000000000000000": ("user:luis", "luis", "USUARIO")}
CSRF = {"X-CDIP-Request": "1"}


class Upstreams:
    """Fake identity (M14), repository (M03), extraction (M04), index (M05) and assistant (M07) peers."""

    def __init__(self, tmp: Path):
        self.calls: list[httpx.Request] = []
        self.files = {DOC: rich_pdf(tmp / "a.pdf").read_bytes(), DOC2: rich_pdf(tmp / "b.pdf", 2, "Otro").read_bytes()}
        self.files[SIGNED] = signed_pdf(tmp / "a.pdf", tmp / "s.pdf").read_bytes()
        self.versions: dict[str, list[dict]] = {k: [{"version": 1, "original_filename": "a.pdf"}] for k in self.files}
        self.uploads: list[dict] = []

    def who(self, req: httpx.Request):
        return USERS.get(req.headers.get("authorization", "")[7:])

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        host, path = req.url.host, req.url.path
        if host == "cdip-m14":
            if path == "/api/v1/auth/login":
                assert req.headers["authorization"] == f"Bearer {SVC}"  # service identity, only for login
                body = json.loads(req.content)
                if body == {"username": "ana", "password": "Correcta123", "client": "portal"}:
                    return httpx.Response(200, json={"token": "tok-ana-000000000000000000", "expires_at": "2026-12-05T22:00:00Z",
                                                     "user": {"username": "ana", "display_name": "Ana", "role": "USUARIO", "id": "x"}})
                return httpx.Response(401, json={"error": {"code": "invalid_credentials", "message": "Usuario o contraseña incorrectos."}})
            if path == "/api/v1/auth/introspect":
                tok = json.loads(req.content)["token"]
                u = USERS.get(tok)
                return httpx.Response(200, json={"active": True, "kind": "user", "subject": u[0], "username": u[1], "role": u[2]}
                                      if u else {"active": False})
            if path == "/api/v1/users/me":
                u = self.who(req)
                return httpx.Response(200, json={"user_id": "x", "username": u[1], "display_name": "Ana", "role": u[2],
                                                 "expires_at": "z"}) if u else httpx.Response(401, json={})
            if path == "/api/v1/auth/logout":
                return httpx.Response(200, json={"logged_out": True})
        if not self.who(req):
            return httpx.Response(401, json={"error": {"code": "unauthenticated", "message": "x"}})
        if host == "cdip-m03":
            parts = path.split("/")
            if path == "/api/v1/documents" and req.method == "GET":
                return httpx.Response(200, json={"items": [], "next_cursor": None})
            if path == "/api/v1/documents" and req.method == "POST":
                meta = json.loads(base64.urlsafe_b64decode(req.headers["x-cdip-metadata"] + "=="))
                self.uploads.append({"kind": "document", "meta": meta, "size": len(req.content)})
                return httpx.Response(201, json={"id": DOC2, "title": meta["title"], "current_version": 1})
            if len(parts) >= 5 and parts[4] in self.files:
                doc = parts[4]
                if self.who(req)[0] != "user:ana":
                    return httpx.Response(404, json={"error": {"code": "not_found", "message": "No existe."}})
                if len(parts) == 5:
                    return httpx.Response(200, json={"id": doc, "title": "Contrato", "current_version": len(self.versions[doc])})
                if parts[5:] == ["versions"] and req.method == "GET":
                    return httpx.Response(200, json={"items": self.versions[doc]})
                if parts[5:] == ["versions"] and req.method == "POST":
                    vm = json.loads(base64.urlsafe_b64decode(req.headers["x-cdip-version-metadata"] + "=="))
                    self.uploads.append({"kind": "version", "meta": vm, "sha": req.headers.get("x-content-sha256"), "size": len(req.content)})
                    self.versions[doc].append({"version": len(self.versions[doc]) + 1, "original_filename": "a.pdf"})
                    return httpx.Response(201, json={"id": doc, "current_version": len(self.versions[doc])})
                if parts[5] == "versions" and parts[-1] == "content":
                    return httpx.Response(200, content=self.files[doc], headers={"content-type": "application/pdf",
                                                                                 "content-disposition": "attachment", "x-cdip-sha256": "abc"})
            if path.endswith("/boom"):
                return httpx.Response(500)
        if host == "cdip-m07":
            if path == "/api/v1/models":
                return httpx.Response(200, json={"default": "qwen2.5:7b", "items": []})
            if path.endswith("/messages"):
                body = b'{"type":"accepted"}\n{"type":"token","text":"Hola"}\n{"type":"done","message":{}}\n'
                return httpx.Response(200, content=body, headers={"content-type": "application/x-ndjson"})
            if path == "/api/v1/compare/diff":
                return httpx.Response(422, json={"error": {"code": "document_not_ready",
                                                           "message": "Documento no listo", "detail": "asyncpg error at cdip-pg:5432"}})
            if path == "/api/v1/conversations":
                return httpx.Response(503, json={"error": {"code": "database_unavailable", "message": "cdip-pg caído"}})
        if host == "cdip-m04" and path == "/api/v1/jobs":
            return httpx.Response(200, json={"items": [{"version": 1, "status": "done", "progress": 100, "stage": "completado",
                                                                "pages_done": 4, "pages_total": 4}]})
        if host == "cdip-m05":
            if path == "/api/v1/jobs":
                return httpx.Response(200, json={"items": [{"version": 1, "status": "done", "progress": 100, "chunks_done": 6, "chunks_total": 6}]})
            if path.startswith("/api/v1/documents/"):
                return httpx.Response(200, json={"active_version": 1, "latest_version": 1})
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "No existe."}})


@pytest.fixture
def env(tmp_path):
    up = Upstreams(tmp_path)
    (tmp_path / "static").mkdir()
    (tmp_path / "static" / "index.html").write_text("<!doctype html><title>CDIP</title>")
    settings = AssistantSettings(environment="test", static_dir=tmp_path / "static", cache_ttl_s=0, core_poll_interval_s=0,
                                 iam_url="http://cdip-m14:8000", repository_url="http://cdip-m03:8000",
                                 docintel_url="http://cdip-m04:8000", vectors_url="http://cdip-m05:8000",
                                 rag_url="http://cdip-m07:8000", service_token=SVC, editor_dir=tmp_path / "editor")
    transport = httpx.MockTransport(up.handle)
    app = create_app(settings, client=CoreClient(settings.core_url, 1.0, None, transport=FakeCore().transport()), transport=transport)
    with TestClient(app, base_url="http://127.0.0.1:17002") as c:
        yield c, up


def login(c, user="ana"):
    tok = next(k for k, v in USERS.items() if v[1] == user)
    c.cookies.set("cdip_session", tok)


# ------------------------------------------------------------------ configuration
@pytest.mark.parametrize("env_vars", [
    {"CDIP_M02_REPOSITORY_URL": "https://evil.example.com"},
    {"CDIP_M02_IAM_URL": "http://cdip-m14:8000"},  # without service token
    {"CDIP_M02_ENVIRONMENT": "prod"},  # prod requires every module URL
    {"CDIP_M02_RAG_URL": "http://cdip-m07:8000/x"},
    {"CDIP_M02_SERVICE_TOKEN_FILE": "/nonexistent"},
])
def test_configuration_is_fail_closed(env_vars):
    with pytest.raises(ConfigError):
        AssistantSettings.from_env(env_vars)


def test_service_token_from_secret_file(tmp_path):
    f = tmp_path / "tok"
    f.write_text(SVC + "\n")
    s = AssistantSettings.from_env({"CDIP_M02_IAM_URL": "http://cdip-m14:8000", "CDIP_M02_SERVICE_TOKEN_FILE": str(f)})
    assert s.service_token.get_secret_value() == SVC and SVC not in repr(s)


# ------------------------------------------------------------------ session and CSRF
def test_login_sets_httponly_strict_cookie_and_never_returns_the_token(env):
    c, up = env
    r = c.post("/api/v2/session/login", json={"username": "ana", "password": "Correcta123"}, headers=CSRF)
    assert r.status_code == 200 and r.json()["user"]["username"] == "ana"
    assert "tok-ana" not in r.text
    cookie = r.headers["set-cookie"]
    assert "cdip_session=tok-ana" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie.replace("Strict", "strict")
    assert c.get("/api/v2/session").json()["user"]["role"] == "USUARIO"
    r = c.post("/api/v2/session/logout", headers=CSRF)
    assert r.status_code == 200 and 'cdip_session=""' in r.headers["set-cookie"]


def test_bad_credentials_and_no_session(env):
    c, _ = env
    r = c.post("/api/v2/session/login", json={"username": "ana", "password": "mala"}, headers=CSRF)
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthenticated" and "set-cookie" not in r.headers
    assert c.get("/api/v2/session").status_code == 401
    assert c.get("/api/v2/files/documents").status_code == 401
    assert c.post("/api/v2/editor/sessions", json={"document_id": DOC}, headers=CSRF).status_code == 401


def test_csrf_header_and_same_origin_are_required_for_changes(env):
    c, _ = env
    login(c)
    assert c.post("/api/v2/session/login", json={"username": "ana", "password": "Correcta123"}).status_code == 403
    assert c.post("/api/v2/assistant/conversations/" + DOC + "/messages", json={"content": "x"}).status_code == 403
    r = c.post("/api/v2/assistant/conversations/" + DOC + "/messages", json={"content": "x"},
               headers={**CSRF, "Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"
    assert c.post("/api/v1/portal").status_code == 405  # the public API stays read-only


# ------------------------------------------------------------------ proxy
def test_proxy_forwards_the_users_token_never_the_service_token(env):
    c, up = env
    login(c)
    assert c.get("/api/v2/files/documents").status_code == 200
    req = up.calls[-1]
    assert req.url.host == "cdip-m03" and req.url.path == "/api/v1/documents"
    assert req.headers["authorization"] == "Bearer tok-ana-000000000000000000" and SVC not in str(req.headers)


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/v2/files/stats"), ("GET", "/api/v2/files/events"), ("GET", "/api/v2/content/events"),
    ("POST", "/api/v2/search/reindex"), ("GET", "/api/v2/assistant/stats"), ("GET", "/api/v2/nope/documents"),
    ("GET", "/api/v2/files/documents/../../admin"), ("GET", "/api/v2/files/consistency"),
])
def test_proxy_allow_list(env, method, path):
    c, up = env
    login(c)
    n = len(up.calls)
    assert c.request(method, path, headers=CSRF).status_code == 404
    assert len(up.calls) == n  # nothing reached a module


def test_upstream_errors_never_leak_internal_details(env):
    c, _ = env
    login(c)
    r = c.post("/api/v2/assistant/compare/diff", json={"a": {}, "b": {}}, headers=CSRF)
    assert r.status_code == 422 and r.json()["error"]["code"] == "document_not_ready" and "cdip-pg" not in r.text
    r = c.get("/api/v2/assistant/conversations")
    assert r.status_code == 503 and r.json()["error"]["code"] == "service_unavailable" and "cdip-" not in r.text


def test_chat_stream_is_passed_through_as_ndjson(env):
    c, _ = env
    login(c)
    r = c.post(f"/api/v2/assistant/conversations/{DOC}/messages", json={"content": "hola"}, headers=CSRF)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    assert [json.loads(x)["type"] for x in r.text.splitlines()] == ["accepted", "token", "done"]


def test_upload_is_streamed_with_its_metadata(env):
    c, up = env
    login(c)
    meta = base64.urlsafe_b64encode(json.dumps({"title": "Nuevo", "original_filename": "n.pdf"}).encode()).decode().rstrip("=")
    r = c.post("/api/v2/files/documents", content=up.files[DOC], headers={**CSRF, "Content-Type": "application/pdf", "X-CDIP-Metadata": meta})
    assert r.status_code == 201 and up.uploads[-1] == {"kind": "document", "meta": {"title": "Nuevo", "original_filename": "n.pdf"},
                                                        "size": len(up.files[DOC])}


def test_download_keeps_integrity_headers(env):
    c, up = env
    login(c)
    r = c.get(f"/api/v2/files/documents/{DOC}/versions/1/content")
    assert r.status_code == 200 and r.content == up.files[DOC] and r.headers["x-cdip-sha256"] == "abc"


def test_processing_status_is_aggregated(env):
    c, _ = env
    login(c)
    p = c.get(f"/api/v2/documents/{DOC}/processing").json()
    assert p["status"] == "ready" and p["searchable_version"] == 1 and p["stages"]["extraction"]["status"] == "done"
    # real progress of each stage: pages extracted and fragments indexed
    assert (p["stages"]["extraction"]["done"], p["stages"]["extraction"]["total"]) == (4, 4)
    assert (p["stages"]["index"]["done"], p["stages"]["index"]["total"]) == (6, 6)


# ------------------------------------------------------------------ editor API
def test_editor_full_flow_creates_a_validated_new_version(env):
    c, up = env
    login(c)
    s = c.post("/api/v2/editor/sessions", json={"document_id": DOC}, headers=CSRF)
    assert s.status_code == 201, s.text
    sess = s.json()
    sid = sess["id"]
    assert sess["pages"] == 4 and sess["analysis"]["editable"] and not sess["modified"]
    assert c.get(f"/api/v2/editor/sessions/{sid}/draft.pdf").content[:5] == b"%PDF-"
    # commit before any change or without confirmation is refused
    assert c.post(f"/api/v2/editor/sessions/{sid}/commit", json={"confirm": True}, headers=CSRF).status_code == 409
    ops = [{"op": "rotate", "pages": [2], "angle": 90},
           {"op": "highlight", "page": 1, "rects": [[72, 756, 300, 775]], "comment": "ok"},
           {"op": "add_image", "page": 1, "rect": [300, 300, 360, 340], "image_base64": base64.b64encode(png_bytes()).decode()},
           {"op": "merge", "document_id": DOC2, "at": 5}]
    for op in ops:
        r = c.post(f"/api/v2/editor/sessions/{sid}/operations", json=op, headers=CSRF)
        assert r.status_code == 200, r.text
    assert r.json()["pages"] == 6 and len(r.json()["history"]) == 4 and r.json()["can_undo"]
    r = c.post(f"/api/v2/editor/sessions/{sid}/undo", headers=CSRF)
    assert r.json()["pages"] == 4 and len(r.json()["history"]) == 3
    rep = c.post(f"/api/v2/editor/sessions/{sid}/validate", headers=CSRF).json()
    assert rep["passed"], rep
    assert c.post(f"/api/v2/editor/sessions/{sid}/commit", json={"description": "x"}, headers=CSRF).status_code == 422
    r = c.post(f"/api/v2/editor/sessions/{sid}/commit", json={"description": "Giro y resaltado", "confirm": True}, headers=CSRF)
    assert r.status_code == 201, r.text
    saved = up.uploads[-1]
    assert saved["kind"] == "version" and saved["meta"]["change_description"] == "Giro y resaltado"
    assert saved["meta"]["validation"]["passed"] is True and saved["meta"]["validation"]["source"] == "editor"
    assert len(saved["sha"]) == 64
    assert c.get(f"/api/v2/editor/sessions/{sid}").status_code == 404  # the working copy is gone


def test_editor_sessions_are_private_and_refusals_are_explained(env):
    c, _ = env
    login(c)
    sid = c.post("/api/v2/editor/sessions", json={"document_id": DOC}, headers=CSRF).json()["id"]
    r = c.post(f"/api/v2/editor/sessions/{sid}/operations", json={"op": "replace_text", "page": 1, "search": "inexistente",
                                                                  "replacement": "x"}, headers=CSRF)
    assert r.status_code == 422 and "No se ha encontrado" in r.json()["error"]["message"]
    r = c.post(f"/api/v2/editor/sessions/{sid}/operations", json={"op": "delete", "pages": [1, 2, 3, 4]}, headers=CSRF)
    assert r.status_code == 422
    login(c, "luis")  # another user cannot see or touch it
    assert c.get(f"/api/v2/editor/sessions/{sid}").status_code == 404
    assert c.get(f"/api/v2/editor/sessions/{sid}/draft.pdf").status_code == 404
    assert c.post("/api/v2/editor/sessions", json={"document_id": DOC}, headers=CSRF).status_code == 404  # not his document
    login(c)
    r = c.post("/api/v2/editor/sessions", json={"document_id": SIGNED}, headers=CSRF)
    assert r.status_code == 201 and not r.json()["analysis"]["editable"] and "firma" in r.json()["analysis"]["reason"]
    r = c.post(f"/api/v2/editor/sessions/{r.json()['id']}/operations", json={"op": "rotate", "pages": [1], "angle": 90}, headers=CSRF)
    assert r.status_code == 409


def test_editor_split_creates_new_documents(env):
    c, up = env
    login(c)
    sid = c.post("/api/v2/editor/sessions", json={"document_id": DOC}, headers=CSRF).json()["id"]
    r = c.post(f"/api/v2/editor/sessions/{sid}/split", json={"ranges": [[1, 2], [3, 4]]}, headers=CSRF)
    assert r.status_code == 201, r.text
    docs = [u for u in up.uploads if u["kind"] == "document"]
    assert [d["meta"]["title"] for d in docs] == ["Contrato (págs. 1-2)", "Contrato (págs. 3-4)"]
    assert c.post(f"/api/v2/editor/sessions/{sid}/split", json={"ranges": [[3, 9]]}, headers=CSRF).status_code == 422


def test_editor_session_limit_per_user(env):
    c, _ = env
    login(c)
    for _ in range(3):
        assert c.post("/api/v2/editor/sessions", json={"document_id": DOC}, headers=CSRF).status_code == 201
    r = c.post("/api/v2/editor/sessions", json={"document_id": DOC}, headers=CSRF)
    assert r.status_code == 429 and "demasiadas" in r.json()["error"]["message"]


def test_resumable_upload_routes_stream_blocks_with_offset_and_csrf(env):
    """CR-0009: PUT blocks go through with Upload-Offset and the user's token; without the CSRF header they are refused."""
    c, up = env
    login(c)
    sid = "3f2b1c4d-1111-4222-8333-944455556666"
    n = len(up.calls)
    headers = {"X-CDIP-Request": "1", "Upload-Offset": "0", "Content-Type": "application/octet-stream"}
    r = c.put(f"/api/v2/files/uploads/{sid}", content=b"x" * 1024, headers=headers)
    assert r.status_code != 403 and len(up.calls) == n + 1
    sent = up.calls[-1]
    assert sent.method == "PUT" and sent.url.path == f"/api/v1/uploads/{sid}" and sent.headers["upload-offset"] == "0"
    assert sent.headers["authorization"].startswith("Bearer ")
    r = c.put(f"/api/v2/files/uploads/{sid}", content=b"x", headers={"Upload-Offset": "0"})
    assert r.status_code == 403 and len(up.calls) == n + 1
    assert c.put(f"/api/v2/files/documents/{sid}", content=b"x", headers=headers).status_code == 404  # not in the allow-list
