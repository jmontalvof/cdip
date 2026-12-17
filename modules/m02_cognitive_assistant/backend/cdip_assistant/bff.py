"""Backend-for-frontend of the portal (CR-0007, phase G).

- The browser talks ONLY to M02 (same origin, strict CSP). It never receives module names, internal URLs or tokens.
- Sessions: M02 starts the session in M14 with its service identity and keeps the user's opaque M14 token in an
  HttpOnly + SameSite=Strict cookie. Every call to a module carries the USER's token, so each module applies its own
  authorisation (owner scope, roles). M02 never widens a user's rights.
- CSRF: state-changing requests need the custom header X-CDIP-Request (not sendable cross-site without CORS, which is
  never enabled) and, when the browser sends Origin, a same-origin Origin.
- Proxy: explicit allow-list of (service alias, method, path pattern). Aliases are neutral ("files", "content",
  "search", "assistant"). Request and response bodies are streamed (uploads, downloads and the NDJSON chat stream).
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, AsyncIterator

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .config import AssistantSettings

log = logging.getLogger("cdip.assistant")
CLIENT_KEEPALIVE_EXPIRY_S = 2.0
UUID = r"[0-9a-fA-F-]{36}"

MESSAGES = {
    "unauthenticated": "Tu sesión no es válida o ha caducado. Inicia sesión de nuevo.",
    "csrf": "Petición rechazada por seguridad. Recarga la página e inténtalo de nuevo.",
    "not_found": "El recurso solicitado no existe.",
    "forbidden": "No tienes permiso para realizar esta operación.",
    "service_unavailable": "El servicio no está disponible en este momento. Inténtalo de nuevo en unos minutos.",
    "identity_unavailable": "El servicio de identidad no está disponible. Inténtalo de nuevo en unos minutos.",
    "invalid_request": "La petición no es válida.",
    "too_large": "La petición es demasiado grande.",
    "internal_error": "Se ha producido un error interno.",
}

# alias -> upstream (settings attribute); (method, pattern) allow-list per alias. Patterns match the path AFTER
# /api/v2/<alias>/ and map 1:1 to /api/v1/<path> of the module.
ALIASES = {"files": "repository_url", "content": "docintel_url", "search": "vectors_url", "assistant": "rag_url"}
ROUTES: dict[str, list[tuple[str, re.Pattern[str]]]] = {
    "files": [(m, re.compile(p)) for m, p in [
        ("GET", r"config"), ("GET", r"documents"), ("POST", r"documents"),
        ("GET", rf"documents/{UUID}"), ("PATCH", rf"documents/{UUID}"), ("DELETE", rf"documents/{UUID}"),
        ("GET", rf"documents/{UUID}/versions"), ("POST", rf"documents/{UUID}/versions"),
        ("GET", rf"documents/{UUID}/versions/\d{{1,6}}/content"), ("POST", rf"documents/{UUID}/versions/\d{{1,6}}/restore"),
        ("GET", rf"documents/{UUID}/integrity"), ("POST", rf"documents/{UUID}/(archive|restore)"),
        # resumable uploads (CR-0009)
        ("GET", r"uploads"), ("POST", r"uploads"), ("GET", rf"uploads/{UUID}"), ("PUT", rf"uploads/{UUID}"),
        ("DELETE", rf"uploads/{UUID}"), ("POST", rf"uploads/{UUID}/complete")]],
    "content": [(m, re.compile(p)) for m, p in [
        ("GET", r"jobs"), ("POST", rf"jobs/{UUID}/\d{{1,6}}/(retry|cancel)"),
        ("GET", rf"documents/{UUID}/versions/\d{{1,6}}(/pages|/chunks|/tables|/datasets)?"),
        ("GET", rf"documents/{UUID}/versions/\d{{1,6}}/datasets/\d{{1,4}}/rows")]],
    "search": [(m, re.compile(p)) for m, p in [
        ("POST", r"search"), ("GET", r"jobs"), ("GET", rf"documents/{UUID}"), ("POST", rf"documents/{UUID}/reindex"),
        ("POST", rf"jobs/{UUID}/\d{{1,6}}/cancel")]],
    "assistant": [(m, re.compile(p)) for m, p in [
        ("GET", r"models"), ("GET", r"conversations"), ("POST", r"conversations"),
        ("GET", rf"conversations/{UUID}"), ("PATCH", rf"conversations/{UUID}"), ("DELETE", rf"conversations/{UUID}"),
        ("POST", rf"conversations/{UUID}/messages"), ("POST", r"compare/diff"), ("POST", r"assist/rewrite")]],
}
UPLOAD_ROUTES = (re.compile(r"documents"), re.compile(rf"documents/{UUID}/versions"))
FORWARD_REQ = ("content-type", "content-length", "accept", "x-cdip-metadata", "x-cdip-version-metadata", "x-content-sha256",
               "upload-offset")
FORWARD_RESP = ("content-type", "content-length", "content-disposition", "etag", "x-cdip-sha256", "x-cdip-content-reused",
                "upload-offset")
MAX_JSON_BODY = 1 * 1024 * 1024
_INTERNAL = re.compile(r"\bM\d{2}\b|cdip-|https?://|asyncpg|postgres|ollama|traceback", re.I)


def error(request: Request, status: int, code: str, message: str | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message or MESSAGES.get(code, MESSAGES["internal_error"]),
                                   "correlation_id": getattr(request.state, "cid", "")}}, status)


class Gateway:
    def __init__(self, settings: AssistantSettings, transport: httpx.AsyncBaseTransport | None = None):
        self.s = settings
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(settings.http_timeout_s, connect=5.0), trust_env=False,
                                        follow_redirects=False, transport=transport,
                                        limits=httpx.Limits(max_connections=64, keepalive_expiry=CLIENT_KEEPALIVE_EXPIRY_S))
        self.counters = {"logins_ok": 0, "logins_denied": 0, "proxied": 0, "upstream_errors": 0}

    async def aclose(self) -> None:
        await self.client.aclose()

    # ------------------------------------------------------------------ session
    def token(self, request: Request) -> str | None:
        tok = request.cookies.get(self.s.session_cookie)
        return tok if tok and re.fullmatch(r"[A-Za-z0-9_\-.~]{16,256}", tok) else None

    @staticmethod
    def csrf_ok(request: Request) -> bool:
        if request.method in ("GET", "HEAD"):
            return True
        if request.headers.get("x-cdip-request") != "1":
            return False
        origin = request.headers.get("origin")
        if origin and origin != "null":
            host = request.headers.get("host", "")
            return re.sub(r"^https?://", "", origin) == host
        return True

    def set_cookie(self, response: Response, token: str, max_age: int) -> None:
        response.set_cookie(self.s.session_cookie, token, max_age=max_age, httponly=True, samesite="strict",
                            secure=self.s.cookie_secure, path="/")

    def clear_cookie(self, response: Response) -> None:
        response.delete_cookie(self.s.session_cookie, path="/", httponly=True, samesite="strict", secure=self.s.cookie_secure)

    async def login(self, request: Request, username: str, password: str) -> Response:
        if not self.s.iam_url or self.s.service_token is None:
            return error(request, 503, "identity_unavailable")
        try:
            r = await self.client.post(f"{self.s.iam_url}/api/v1/auth/login",
                                       json={"username": username, "password": password, "client": "portal"},
                                       headers={"Authorization": f"Bearer {self.s.service_token.get_secret_value()}",
                                                "X-Correlation-ID": request.state.cid})
        except httpx.HTTPError:
            return error(request, 503, "identity_unavailable")
        if r.status_code != 200:
            self.counters["logins_denied"] += 1
            return self._relay_error(request, r)
        data = r.json()
        self.counters["logins_ok"] += 1
        u = data.get("user", {})
        resp = JSONResponse({"user": {"username": u.get("username"), "display_name": u.get("display_name"),
                                      "role": u.get("role")}, "expires_at": data.get("expires_at")})
        self.set_cookie(resp, data["token"], 12 * 3600)
        return resp

    async def logout(self, request: Request) -> Response:
        tok = self.token(request)
        if tok and self.s.iam_url:
            try:
                await self.client.post(f"{self.s.iam_url}/api/v1/auth/logout", headers=self._auth(request, tok))
            except httpx.HTTPError:
                pass  # the cookie is removed anyway
        resp = JSONResponse({"logged_out": True})
        self.clear_cookie(resp)
        return resp

    async def me(self, request: Request) -> Response:
        tok = self.token(request)
        if not tok:
            return error(request, 401, "unauthenticated")
        if not self.s.iam_url:
            return error(request, 503, "identity_unavailable")
        try:
            r = await self.client.get(f"{self.s.iam_url}/api/v1/users/me", headers=self._auth(request, tok))
        except httpx.HTTPError:
            return error(request, 503, "identity_unavailable")
        if r.status_code != 200:
            resp = self._relay_error(request, r)
            if r.status_code == 401:
                self.clear_cookie(resp)
            return resp
        d = r.json()
        return JSONResponse({"user": {k: d.get(k) for k in ("username", "display_name", "role")},
                             "expires_at": d.get("expires_at")})

    async def change_password(self, request: Request, body: dict[str, Any]) -> Response:
        tok = self.token(request)
        if not tok:
            return error(request, 401, "unauthenticated")
        try:
            r = await self.client.post(f"{self.s.iam_url}/api/v1/users/me/password", json=body, headers=self._auth(request, tok))
        except httpx.HTTPError:
            return error(request, 503, "identity_unavailable")
        if r.status_code != 200:
            return self._relay_error(request, r)
        return JSONResponse({"changed": True})

    def _auth(self, request: Request, tok: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {tok}", "X-Correlation-ID": request.state.cid}

    # ------------------------------------------------------------------ JSON calls on behalf of the user
    async def call(self, request: Request, alias: str, method: str, path: str, **kw) -> httpx.Response:
        base = getattr(self.s, ALIASES[alias])
        if not base:
            raise UpstreamDown()
        tok = self.token(request)
        if not tok:
            raise NoSession()
        try:
            return await self.client.request(method, f"{base}/api/v1/{path}", headers=self._auth(request, tok), **kw)
        except httpx.HTTPError as exc:
            raise UpstreamDown() from exc

    # ------------------------------------------------------------------ streaming proxy
    def allowed(self, alias: str, method: str, path: str) -> bool:
        return any(m == method and rx.fullmatch(path) for m, rx in ROUTES.get(alias, []))

    async def proxy(self, request: Request, alias: str, path: str) -> Response:
        if alias not in ALIASES or not self.allowed(alias, request.method, path):
            return error(request, 404, "not_found")
        base = getattr(self.s, ALIASES[alias])
        if not base:
            return error(request, 503, "service_unavailable")
        tok = self.token(request)
        if not tok:
            return error(request, 401, "unauthenticated")
        headers = {k: v for k, v in request.headers.items() if k.lower() in FORWARD_REQ}
        headers.update(self._auth(request, tok))
        # file bodies are streamed, never buffered: single-request uploads and resumable blocks
        upload = alias == "files" and (
            (request.method == "PUT" and path.startswith("uploads/"))
            or (request.method == "POST" and any(rx.fullmatch(path) for rx in UPLOAD_ROUTES)
                and not request.headers.get("content-type", "").startswith("application/json")))
        content: Any = None
        if request.method in ("POST", "PATCH", "PUT"):
            if upload:
                content = request.stream()
            else:
                body = await request.body()
                if len(body) > MAX_JSON_BODY:
                    return error(request, 413, "too_large")
                content = body
        timeout = self.s.http_timeout_s
        if upload or (alias == "files" and path.endswith("/complete")):   # hashing + validation of a large file
            timeout = self.s.upload_timeout_s
        if upload:
            timeout = self.s.upload_timeout_s
        elif alias == "assistant" and path.endswith("/messages"):
            timeout = self.s.chat_timeout_s
        req = self.client.build_request(request.method, f"{base}/api/v1/{path}", params=request.query_params,
                                        headers=headers, content=content,
                                        timeout=httpx.Timeout(timeout, connect=5.0))
        try:
            upstream = await self.client.send(req, stream=True)
        except httpx.HTTPError:
            self.counters["upstream_errors"] += 1
            return error(request, 503, "service_unavailable")
        self.counters["proxied"] += 1
        if upstream.status_code >= 400:
            try:
                await upstream.aread()
            finally:
                await upstream.aclose()
            resp = self._relay_error(request, upstream)
            if upstream.status_code == 401:
                self.clear_cookie(resp)
            return resp
        out_headers = {k: v for k, v in upstream.headers.items() if k.lower() in FORWARD_RESP}
        if "content-encoding" in upstream.headers:  # bodies are relayed decoded
            out_headers.pop("content-length", None)
        if upstream.headers.get("content-type", "").startswith("application/x-ndjson"):
            out_headers["X-Accel-Buffering"] = "no"

        async def body() -> AsyncIterator[bytes]:
            try:
                async for chunk in upstream.aiter_bytes():
                    yield chunk
            finally:
                await upstream.aclose()
        return StreamingResponse(body(), status_code=upstream.status_code, headers=out_headers)

    def _relay_error(self, request: Request, r: httpx.Response) -> JSONResponse:
        """Upstream errors keep their (Spanish) user message and code; internal details never reach the browser."""
        status = r.status_code
        if status >= 500 or status in (502, 503, 504):
            self.counters["upstream_errors"] += 1
            code = "service_unavailable" if status in (502, 503, 504) else "internal_error"
            msg = None
            try:
                e = r.json().get("error", {})
                if e.get("code") in ("database_unavailable", "identity_unavailable", "storage_unavailable"):
                    code = "service_unavailable"
            except (ValueError, AttributeError):
                pass
            return error(request, 503 if code == "service_unavailable" else 500, code, msg)
        code, message, detail = "invalid_request", None, None
        try:
            e = r.json().get("error", {})
            if isinstance(e, dict):
                code = str(e.get("code") or code)[:64]
                message = e.get("message") if isinstance(e.get("message"), str) else None
                d = e.get("detail")
                detail = d if isinstance(d, str) and not _INTERNAL.search(d) else None
        except (ValueError, AttributeError):
            pass
        if status == 401:
            code, message = "unauthenticated", None
        if message and _INTERNAL.search(message):
            message = None
        body = {"code": code, "message": message or MESSAGES.get(code, MESSAGES["invalid_request"]),
                "correlation_id": request.state.cid}
        if detail:
            body["detail"] = detail[:300]
        return JSONResponse({"error": body}, status)

    # ------------------------------------------------------------------ processing status (aggregated)
    async def processing(self, request: Request, doc_id: str) -> dict[str, Any]:
        """Where a document is in the pipeline: stored → text extraction → search index → ready (active version).

        Real progress of each stage: pages extracted (M04 job) and fragments indexed (M05 job) for the CURRENT version."""
        r = await self.call(request, "files", "GET", f"documents/{doc_id}")
        if r.status_code != 200:
            raise UpstreamStatus(r)
        doc = r.json()
        current = doc.get("current_version")
        out: dict[str, Any] = {"document_id": doc_id, "version": current, "stages": {}}
        try:
            j = await self.call(request, "content", "GET", "jobs", params={"document_id": doc_id, "limit": 20})
            jobs = [x for x in j.json().get("items", []) if x.get("version") == current] if j.status_code == 200 else []
            ex = jobs[0] if jobs else None
            out["stages"]["extraction"] = {"status": ex["status"] if ex else "pending", "progress": ex["progress"] if ex else 0,
                                           "stage": ex.get("stage") if ex else None,
                                           "done": ex.get("pages_done") if ex else None, "total": ex.get("pages_total") if ex else None}
        except UpstreamDown:
            out["stages"]["extraction"] = {"status": "unavailable", "progress": 0}
        try:
            v = await self.call(request, "search", "GET", f"documents/{doc_id}")
            vj = await self.call(request, "search", "GET", "jobs", params={"document_id": doc_id, "limit": 20})
            vd = v.json() if v.status_code == 200 else {}
            vjobs = [x for x in vj.json().get("items", []) if x.get("version") == current] if vj.status_code == 200 else []
            job = vjobs[0] if vjobs else None
            ready = vd.get("active_version") == current and current is not None
            out["stages"]["index"] = {"status": "done" if ready else (job["status"] if job else "pending"),
                                      "progress": 100 if ready else (job["progress"] if job else 0),
                                      "done": job.get("chunks_done") if job else None, "total": job.get("chunks_total") if job else None,
                                      "active_version": vd.get("active_version")}
        except UpstreamDown:
            out["stages"]["index"] = {"status": "unavailable", "progress": 0}
        ex_status = out["stages"]["extraction"]["status"]
        ix = out["stages"]["index"]
        if ix["status"] == "done":
            out["status"] = "ready"
        elif "cancelled" in (ex_status, ix["status"]):
            out["status"] = "cancelled"
        elif "error" in (ex_status, ix["status"]):
            out["status"] = "error"
        elif ex_status == "done":
            out["status"] = "indexing"
        else:
            out["status"] = "processing"
        out["searchable_version"] = ix.get("active_version")
        return out


class UpstreamDown(Exception):
    pass


class NoSession(Exception):
    pass


class UpstreamStatus(Exception):
    def __init__(self, response: httpx.Response):
        super().__init__(response.status_code)
        self.response = response


def ndjson(events: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events)
