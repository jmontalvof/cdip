"""Client for M00 Core HTTP API v1 (the only source of platform information for M14).

Anti-corruption layer: size-limited, JSON-parsed responses; any failure becomes CoreUnavailable.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx

MAX_RESPONSE_BYTES = 1_048_576
# Idle pooled connections expire before M00's server-side keep-alive (uvicorn default 5 s), avoiding the
# stale-connection race (ReadError/RemoteProtocolError) diagnosed in M01.
CLIENT_KEEPALIVE_EXPIRY_S = 2.0


class CoreUnavailable(Exception):
    """M00 could not be reached or answered with an unusable response."""


class CoreRejected(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class CoreClient:
    def __init__(self, base_url: str, timeout_s: float, token: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None):
        self._base = base_url
        self._timeout = timeout_s
        self._token = token
        self._client = httpx.AsyncClient(follow_redirects=False, trust_env=False, transport=transport,
                                         limits=httpx.Limits(keepalive_expiry=CLIENT_KEEPALIVE_EXPIRY_S))

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, correlation_id: str | None = None,
                       body: Any = None, auth: bool = False) -> tuple[int, Any]:
        headers = {"X-Correlation-ID": correlation_id or f"m14-{uuid.uuid4()}", "Accept": "application/json"}
        if auth:
            if not self._token:
                raise CoreRejected(403, "no registration token configured in M14")
            headers["Authorization"] = f"Bearer {self._token}"
        try:
            async with self._client.stream(method, self._base + path, headers=headers, json=body,
                                           timeout=self._timeout) as resp:
                raw = b""
                async for chunk in resp.aiter_bytes():
                    raw += chunk
                    if len(raw) > MAX_RESPONSE_BYTES:
                        raise CoreUnavailable("response too large")
                status = resp.status_code
        except httpx.HTTPError as exc:
            raise CoreUnavailable(type(exc).__name__) from exc
        if status == 204 or not raw:
            return status, None
        try:
            return status, json.loads(raw)
        except ValueError as exc:
            raise CoreUnavailable("non-JSON response") from exc

    async def get(self, path: str, correlation_id: str | None = None) -> Any:
        status, data = await self._request("GET", path, correlation_id)
        if status == 404:
            return None
        if status >= 400:
            raise CoreUnavailable(f"HTTP {status} on {path}")
        if not isinstance(data, dict):
            raise CoreUnavailable(f"unexpected payload shape on {path}")
        return data

    async def post(self, path: str, body: Any, correlation_id: str | None = None) -> Any:
        status, data = await self._request("POST", path, correlation_id, body=body, auth=True)
        if status >= 400:
            detail = data.get("detail") if isinstance(data, dict) else data
            raise CoreRejected(status, detail[:400] if isinstance(detail, str) else json.dumps(detail)[:400])
        return data

