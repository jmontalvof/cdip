"""HTTP clients of M05: read-only sources (M03 lifecycle events, M04 docintel events and chunks) with M05's service
identity, and the local embedding runtime (cdip-ollama, ADR-023). Only published API v1 / contracts are used."""

from __future__ import annotations

import math
from typing import Any

import httpx

CLIENT_KEEPALIVE_EXPIRY_S = 2.0


class SourceUnavailable(Exception):
    """Transient: the source is unreachable or answers 5xx/401/429 (retried)."""


class SourceRejected(Exception):
    """Permanent: the resource does not exist anymore (no retry)."""


class EmbeddingUnavailable(Exception):
    """Transient: the inference runtime is down, overloaded or the model is missing."""


def _client(timeout_s: float, transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout_s, trust_env=False, follow_redirects=False, transport=transport,
                             limits=httpx.Limits(keepalive_expiry=CLIENT_KEEPALIVE_EXPIRY_S))


class SourceClient:
    """GET-only client of another CDIP module with M05's service token."""

    def __init__(self, base_url: str, service_token: str, timeout_s: float = 30.0,
                 transport: httpx.AsyncBaseTransport | None = None):
        self._base = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {service_token}", "Accept": "application/json"}
        self._client = _client(timeout_s, transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get(self, path: str, **params) -> Any:
        try:
            r = await self._client.get(self._base + path, headers=self._headers, params=params or None)
        except httpx.HTTPError as exc:
            raise SourceUnavailable(type(exc).__name__) from exc
        if r.status_code >= 500 or r.status_code in (401, 429):
            raise SourceUnavailable(f"HTTP {r.status_code}")
        if r.status_code >= 400:
            raise SourceRejected(f"HTTP {r.status_code}")
        return r.json()

    async def events(self, after: int, limit: int = 200) -> dict:
        return await self.get("/api/v1/events", after=after, limit=limit)

    async def chunks(self, document_id: str, version: int, offset: int, limit: int) -> dict:
        """One block of fragments: {"items": [...], "total": n}."""
        return await self.get(f"/api/v1/documents/{document_id}/versions/{version}/chunks", offset=offset, limit=limit)


class Embedder:
    """bge-m3 through Ollama's /api/embed. Vectors are L2-normalised and their dimension is checked."""

    def __init__(self, base_url: str, model: str, dim: int, threads: int = 4, timeout_s: float = 300.0,
                 transport: httpx.AsyncBaseTransport | None = None):
        self._base, self.model, self.dim, self.threads = base_url.rstrip("/"), model, dim, threads
        self._client = _client(timeout_s, transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def available(self) -> bool:
        try:
            r = await self._client.get(self._base + "/api/tags", timeout=5)
            names = {m["name"] for m in r.json().get("models", [])}
        except (httpx.HTTPError, ValueError, KeyError):
            return False
        return self.model in names or f"{self.model}:latest" in names

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            r = await self._client.post(self._base + "/api/embed", json={
                "model": self.model, "input": texts, "truncate": True, "keep_alive": "30m",
                "options": {"num_thread": self.threads}})
        except httpx.HTTPError as exc:
            raise EmbeddingUnavailable(type(exc).__name__) from exc
        if r.status_code != 200:
            raise EmbeddingUnavailable(f"HTTP {r.status_code}")
        vectors = r.json().get("embeddings") or []
        if len(vectors) != len(texts) or any(len(v) != self.dim for v in vectors):
            raise EmbeddingUnavailable("respuesta de embeddings con tamaño inesperado")
        out = []
        for v in vectors:
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out
