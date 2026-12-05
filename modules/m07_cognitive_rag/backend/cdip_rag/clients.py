"""HTTP clients of M07. Calls to M03/M04/M05 FORWARD THE END USER'S TOKEN, so each module applies the user's own
scope (a user can never reach another user's documents through M07). Generation uses the local runtime cdip-ollama."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

import httpx

CLIENT_KEEPALIVE_EXPIRY_S = 2.0


class UpstreamUnavailable(Exception):
    def __init__(self, service: str, detail: str = ""):
        super().__init__(f"{service}: {detail}")
        self.service = service
        self.detail = detail


class UpstreamNotFound(Exception):
    pass


class UpstreamDenied(Exception):
    pass


def _client(timeout_s: float, transport=None) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout_s, trust_env=False, follow_redirects=False, transport=transport,
                             limits=httpx.Limits(keepalive_expiry=CLIENT_KEEPALIVE_EXPIRY_S))


class ModuleClient:
    """Client of one CDIP module acting on behalf of the caller (Authorization header forwarded verbatim)."""

    def __init__(self, name: str, base_url: str, timeout_s: float = 60.0, transport=None):
        self.name, self._base = name, base_url.rstrip("/")
        self._client = _client(timeout_s, transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def request(self, method: str, path: str, token: str, **kw) -> Any:
        try:
            r = await self._client.request(method, self._base + path, headers={"Authorization": f"Bearer {token}",
                                                                                "Accept": "application/json"}, **kw)
        except httpx.HTTPError as exc:
            raise UpstreamUnavailable(self.name, type(exc).__name__) from exc
        if r.status_code >= 500 or r.status_code == 429:
            raise UpstreamUnavailable(self.name, f"HTTP {r.status_code}")
        if r.status_code in (401, 403):
            raise UpstreamDenied(f"{self.name} HTTP {r.status_code}")
        if r.status_code == 404:
            raise UpstreamNotFound(f"{self.name} HTTP 404")
        if r.status_code >= 400:
            raise UpstreamUnavailable(self.name, f"HTTP {r.status_code}")
        return r.json()


class LLM:
    """Ollama /api/chat (streaming NDJSON) with explicit thread and context limits."""

    def __init__(self, base_url: str, threads: int, ctx: int, timeout_s: float, transport=None):
        self._base, self.threads, self.ctx = base_url.rstrip("/"), threads, ctx
        self._client = _client(timeout_s, transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def models(self) -> set[str]:
        try:
            r = await self._client.get(self._base + "/api/tags", timeout=5)
            return {m["name"] for m in r.json().get("models", [])}
        except (httpx.HTTPError, ValueError, KeyError):
            return set()

    async def chat(self, model: str, messages: list[dict], max_tokens: int, temperature: float) -> AsyncIterator[str]:
        body = {"model": model, "messages": messages, "stream": True, "keep_alive": "30m",
                "options": {"num_thread": self.threads, "num_ctx": self.ctx, "num_predict": max_tokens,
                            "temperature": temperature, "seed": 7}}
        try:
            async with self._client.stream("POST", self._base + "/api/chat", json=body) as r:
                if r.status_code != 200:
                    raise UpstreamUnavailable("llm", f"HTTP {r.status_code}")
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    data = json.loads(line)
                    if data.get("error"):
                        raise UpstreamUnavailable("llm", str(data["error"])[:200])
                    piece = data.get("message", {}).get("content", "")
                    if piece:
                        yield piece
                    if data.get("done"):
                        return
        except httpx.HTTPError as exc:
            raise UpstreamUnavailable("llm", type(exc).__name__) from exc
