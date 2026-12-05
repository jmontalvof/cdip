"""Identity check through M14 introspection (CR-0007). M02 never stores or validates passwords itself.

Fail-closed: no token -> 401; M14 unreachable or misconfigured -> 503 (never an implicit identity).
Positive results are cached for a short time (default 15 s); revocations take effect within that window.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass

import httpx

CLIENT_KEEPALIVE_EXPIRY_S = 2.0


class IdentityUnavailable(Exception):
    pass


class Unauthenticated(Exception):
    pass


@dataclass(frozen=True)
class Principal:
    kind: str          # "user" | "service" | "test"
    subject: str       # "user:<uuid>" | "service:mNN"
    role: str          # ADMINISTRADOR | USUARIO | SERVICIO
    username: str = ""

    @property
    def is_service(self) -> bool:
        return self.kind == "service"


class Introspector:
    def __init__(self, base_url: str, service_token: str, timeout_s: float = 3.0, cache_ttl_s: float = 15.0,
                 transport: httpx.AsyncBaseTransport | None = None):
        self._url = base_url.rstrip("/") + "/api/v1/auth/introspect"
        self._token = service_token
        self._ttl = cache_ttl_s
        self._cache: dict[str, tuple[float, Principal]] = {}
        self._client = httpx.AsyncClient(timeout=timeout_s, trust_env=False, follow_redirects=False, transport=transport,
                                         limits=httpx.Limits(keepalive_expiry=CLIENT_KEEPALIVE_EXPIRY_S))

    async def aclose(self) -> None:
        await self._client.aclose()

    async def principal(self, token: str | None) -> Principal:
        if not token:
            raise Unauthenticated()
        key = hashlib.sha256(token.encode()).hexdigest()
        hit = self._cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        try:
            r = await self._client.post(self._url, json={"token": token}, headers={"Authorization": f"Bearer {self._token}"})
        except httpx.HTTPError as exc:
            raise IdentityUnavailable(type(exc).__name__) from exc
        if r.status_code != 200:
            raise IdentityUnavailable(f"HTTP {r.status_code}")
        data = r.json()
        if not data.get("active"):
            self._cache.pop(key, None)
            raise Unauthenticated()
        p = Principal(kind=data["kind"], subject=data["subject"], role=data["role"], username=data.get("username", ""))
        if len(self._cache) > 5000:
            self._cache.clear()
        self._cache[key] = (time.monotonic() + self._ttl, p)
        return p
