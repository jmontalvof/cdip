"""Read-only client of the document repository (M03) with M04's service identity.

Only public M03 API v1 + contracts documents.*@1.1.0 are used: lifecycle events (pull), document metadata and
version content. Downloads are verified against the version's SHA-256 while streaming; a mismatch is an error and
the partial file is removed. M04 never writes to M03.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import httpx

CLIENT_KEEPALIVE_EXPIRY_S = 2.0


class RepositoryUnavailable(Exception):
    """Transient: M03 unreachable or answering 5xx (the job is retried)."""


class RepositoryRejected(Exception):
    """Permanent: the document/version does not exist anymore or cannot be read (no retry)."""


class IntegrityMismatch(Exception):
    pass


class RepositoryClient:
    def __init__(self, base_url: str, service_token: str, timeout_s: float = 30.0,
                 transport: httpx.AsyncBaseTransport | None = None):
        self._base = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {service_token}", "Accept": "application/json"}
        self._client = httpx.AsyncClient(timeout=timeout_s, trust_env=False, follow_redirects=False, transport=transport,
                                         limits=httpx.Limits(keepalive_expiry=CLIENT_KEEPALIVE_EXPIRY_S))

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, **params) -> Any:
        try:
            r = await self._client.get(self._base + path, headers=self._headers, params=params or None)
        except httpx.HTTPError as exc:
            raise RepositoryUnavailable(type(exc).__name__) from exc
        if r.status_code >= 500 or r.status_code in (401, 429):
            raise RepositoryUnavailable(f"HTTP {r.status_code}")
        if r.status_code >= 400:
            raise RepositoryRejected(f"HTTP {r.status_code}")
        return r.json()

    async def events(self, after: int, limit: int = 200) -> dict:
        return await self._get("/api/v1/events", after=after, limit=limit)

    async def document(self, document_id: str) -> dict:
        return await self._get(f"/api/v1/documents/{document_id}")

    async def versions(self, document_id: str) -> list[dict]:
        return (await self._get(f"/api/v1/documents/{document_id}/versions"))["items"]

    async def download(self, document_id: str, version: int, sha256: str, dest: Path) -> int:
        digest, size = hashlib.sha256(), 0
        try:
            async with self._client.stream("GET", f"{self._base}/api/v1/documents/{document_id}/versions/{version}/content",
                                           headers=self._headers) as r:
                if r.status_code >= 500 or r.status_code == 401:
                    raise RepositoryUnavailable(f"HTTP {r.status_code}")
                if r.status_code >= 400:
                    raise RepositoryRejected(f"HTTP {r.status_code}")
                with open(dest, "wb") as fh:
                    async for chunk in r.aiter_bytes():
                        digest.update(chunk)
                        size += len(chunk)
                        fh.write(chunk)
        except httpx.HTTPError as exc:
            dest.unlink(missing_ok=True)
            raise RepositoryUnavailable(type(exc).__name__) from exc
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        if digest.hexdigest() != sha256:
            dest.unlink(missing_ok=True)
            raise IntegrityMismatch(f"sha256 {digest.hexdigest()[:12]}… != {sha256[:12]}…")
        return size
