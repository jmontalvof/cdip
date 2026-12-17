"""Administration sessions and identity management for the panel (CR-0007, phase H).

- Only users with role ADMINISTRADOR may open a session in the panel. M01 starts the session in M14 with its own service
  identity and keeps the admin's opaque token in an HttpOnly + SameSite=Strict cookie (never visible to JavaScript).
- User management and the audit trail are called with the ADMIN's token, so M14 applies its own authorisation (and
  audits who did what). M01 never stores passwords.
- CSRF: state-changing requests need X-CDIP-Request and, when sent, a same-origin Origin.
"""

from __future__ import annotations

import re
from typing import Any

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response

from .config import DashboardSettings
from .iam_client import IdentityUnavailable, Introspector, Principal, Unauthenticated

CLIENT_KEEPALIVE_EXPIRY_S = 2.0
_INTERNAL = re.compile(r"\bM\d{2}\b|cdip-|https?://|asyncpg|postgres|traceback", re.I)
MESSAGES = {
    "unauthenticated": "Tu sesión no es válida o ha caducado. Inicia sesión de nuevo.",
    "admin_required": "Solo los administradores pueden acceder al panel de administración.",
    "csrf": "Petición rechazada por seguridad. Recarga la página e inténtalo de nuevo.",
    "identity_unavailable": "El servicio de identidad no está disponible. Inténtalo de nuevo en unos minutos.",
    "invalid_request": "La petición no es válida.",
    "internal_error": "Se ha producido un error interno.",
}


class AdminFailure(Exception):
    def __init__(self, status: int, code: str, message: str | None = None):
        super().__init__(code)
        self.status, self.code, self.message = status, code, message or MESSAGES.get(code, MESSAGES["internal_error"])


def error(request: Request, status: int, code: str, message: str | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message or MESSAGES.get(code, MESSAGES["internal_error"]),
                                   "correlation_id": getattr(request.state, "cid", "")}}, status)


class AdminGateway:
    def __init__(self, settings: DashboardSettings, transport: httpx.AsyncBaseTransport | None = None,
                 introspector: Introspector | None = None):
        self.s = settings
        self.client = httpx.AsyncClient(timeout=settings.http_timeout_s + 4, trust_env=False, follow_redirects=False,
                                        transport=transport, limits=httpx.Limits(keepalive_expiry=CLIENT_KEEPALIVE_EXPIRY_S))
        if introspector is None and settings.iam_url and settings.service_token:
            introspector = Introspector(settings.iam_url, settings.service_token.get_secret_value(), transport=transport)
        self.introspector = introspector
        self.counters = {"admin_logins_ok": 0, "admin_logins_denied": 0, "admin_actions": 0}

    async def aclose(self) -> None:
        await self.client.aclose()
        if self.introspector is not None:
            await self.introspector.aclose()

    # ------------------------------------------------------------------ helpers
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
            return re.sub(r"^https?://", "", origin) == request.headers.get("host", "")
        return True

    def _set_cookie(self, response: Response, token: str) -> None:
        response.set_cookie(self.s.session_cookie, token, max_age=12 * 3600, httponly=True, samesite="strict",
                            secure=self.s.cookie_secure, path="/")

    def clear_cookie(self, response: Response) -> None:
        response.delete_cookie(self.s.session_cookie, path="/", httponly=True, samesite="strict", secure=self.s.cookie_secure)

    def _auth(self, request: Request, tok: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {tok}", "X-Correlation-ID": request.state.cid}

    async def admin(self, request: Request) -> tuple[Principal, str]:
        """The caller must hold a live ADMINISTRADOR session (checked through M14 introspection, fail-closed)."""
        tok = self.token(request)
        if not tok:
            raise AdminFailure(401, "unauthenticated")
        if self.introspector is None:
            raise AdminFailure(503, "identity_unavailable")
        try:
            p = await self.introspector.principal(tok)
        except Unauthenticated as exc:
            raise AdminFailure(401, "unauthenticated") from exc
        except IdentityUnavailable as exc:
            raise AdminFailure(503, "identity_unavailable") from exc
        if p.is_service or p.role != "ADMINISTRADOR":
            raise AdminFailure(403, "admin_required")
        return p, tok

    def relay(self, request: Request, r: httpx.Response) -> JSONResponse:
        if r.status_code >= 500:
            return error(request, 503, "identity_unavailable")
        code, message, detail = "invalid_request", None, None
        try:
            e = r.json().get("error", {})
            code = str(e.get("code") or code)[:64]
            message = e.get("message") if isinstance(e.get("message"), str) and not _INTERNAL.search(e["message"]) else None
            d = e.get("detail")
            detail = d if isinstance(d, str) and not _INTERNAL.search(d) else None
        except (ValueError, AttributeError):
            pass
        if r.status_code == 401:
            code, message = "unauthenticated", None
        body: dict[str, Any] = {"code": code, "message": message or MESSAGES.get(code, MESSAGES["invalid_request"]),
                                "correlation_id": request.state.cid}
        if detail:
            body["detail"] = detail[:300]
        resp = JSONResponse({"error": body}, r.status_code)
        if r.status_code == 401:
            self.clear_cookie(resp)
        return resp

    # ------------------------------------------------------------------ session
    async def login(self, request: Request, username: str, password: str) -> Response:
        if not self.s.iam_url or self.s.service_token is None:
            return error(request, 503, "identity_unavailable")
        try:
            r = await self.client.post(f"{self.s.iam_url}/api/v1/auth/login",
                                       json={"username": username, "password": password, "client": "panel"},
                                       headers={"Authorization": f"Bearer {self.s.service_token.get_secret_value()}",
                                                "X-Correlation-ID": request.state.cid})
        except httpx.HTTPError:
            return error(request, 503, "identity_unavailable")
        if r.status_code != 200:
            self.counters["admin_logins_denied"] += 1
            return self.relay(request, r)
        data = r.json()
        user = data.get("user", {})
        if user.get("role") != "ADMINISTRADOR":
            # A valid non-admin user: close the session just opened and refuse (no cookie is set).
            try:
                await self.client.post(f"{self.s.iam_url}/api/v1/auth/logout", headers=self._auth(request, data["token"]))
            except httpx.HTTPError:
                pass
            self.counters["admin_logins_denied"] += 1
            return error(request, 403, "admin_required")
        self.counters["admin_logins_ok"] += 1
        resp = JSONResponse({"user": {k: user.get(k) for k in ("username", "display_name", "role")},
                             "expires_at": data.get("expires_at")})
        self._set_cookie(resp, data["token"])
        return resp

    async def logout(self, request: Request) -> Response:
        tok = self.token(request)
        if tok and self.s.iam_url:
            try:
                await self.client.post(f"{self.s.iam_url}/api/v1/auth/logout", headers=self._auth(request, tok))
            except httpx.HTTPError:
                pass
        resp = JSONResponse({"logged_out": True})
        self.clear_cookie(resp)
        return resp

    async def call_rag(self, request: Request, method: str, path: str, tok: str, timeout: float = 30, **kw) -> Response:
        """LLM provider administration in M07 («Motor de IA») with the admin's own token (M07 authorises and audits)."""
        if not self.s.rag_url:
            return error(request, 503, "rag_unavailable", "El motor de IA no está configurado en el panel.")
        try:
            r = await self.client.request(method, f"{self.s.rag_url}/api/v1/{path}", headers=self._auth(request, tok),
                                          timeout=timeout, **kw)
        except httpx.HTTPError:
            return error(request, 503, "rag_unavailable", "El motor de IA no responde.")
        if r.status_code >= 400:
            if r.status_code < 500:  # validation/confirmation messages of M07 are Spanish and safe to show
                try:
                    e = r.json().get("error", {})
                    if isinstance(e.get("message"), str) and not _INTERNAL.search(e["message"]):
                        return error(request, r.status_code, str(e.get("code") or "invalid_request")[:64], e["message"])
                except (ValueError, AttributeError):
                    pass
            return self.relay(request, r) if r.status_code < 500 else error(request, 503, "rag_unavailable", "El motor de IA no responde.")
        if method != "GET":
            self.counters["admin_actions"] += 1
        return JSONResponse(r.json(), r.status_code)

    async def call_storage(self, request: Request, method: str, tok: str, **kw) -> Response:
        """«Archivos y cargas»: storage settings of the repository with the admin's own token (M03 authorises and audits)."""
        unavailable = lambda: error(request, 503, "repository_unavailable", "El repositorio documental no responde.")
        if not self.s.repository_url:
            return error(request, 503, "repository_unavailable", "El repositorio documental no está configurado en el panel.")
        try:
            r = await self.client.request(method, f"{self.s.repository_url}/api/v1/admin/storage-settings",
                                          headers=self._auth(request, tok), **kw)
        except httpx.HTTPError:
            return unavailable()
        if r.status_code >= 500:
            return unavailable()
        if r.status_code >= 400:
            return self.relay(request, r)
        if method != "GET":
            self.counters["admin_actions"] += 1
        return JSONResponse(r.json(), r.status_code)

    async def call(self, request: Request, method: str, path: str, tok: str, **kw) -> Response:
        """Identity administration with the admin's own token (M14 authorises and audits)."""
        try:
            r = await self.client.request(method, f"{self.s.iam_url}/api/v1/{path}", headers=self._auth(request, tok), **kw)
        except httpx.HTTPError:
            return error(request, 503, "identity_unavailable")
        if r.status_code >= 400:
            return self.relay(request, r)
        if method != "GET":
            self.counters["admin_actions"] += 1
        return JSONResponse(r.json(), r.status_code)
