"""LLM provider adapters of M07 (provider-independent generation). Embeddings are NOT here: they belong to M05.

Every adapter exposes the same interface:
    chat(model, messages, max_tokens, temperature) -> async iterator of text pieces
    models() -> list[str] | None      (None: the provider does not allow listing)
    aclose()

Providers: Ollama (local, default), OpenAI, Azure OpenAI, Anthropic, AWS Bedrock (Converse API, SigV4 signed with the
standard library), Google Gemini and any OpenAI-compatible endpoint. No SDKs: plain HTTPS with httpx.

Network policy (anti-SSRF): Ollama only on CDIP hosts; external providers only over HTTPS to hosts that resolve to public
addresses; an OpenAI-compatible endpoint may also be a CDIP internal host (then it is not "external").
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import ipaddress
import json
import socket
from typing import Any, AsyncIterator
from urllib.parse import quote, urlsplit

import httpx

from .clients import UpstreamUnavailable

CLIENT_KEEPALIVE_EXPIRY_S = 2.0

# provider id -> (label, default endpoint, credential fields, extra fields, can list models)
PROVIDERS: dict[str, dict[str, Any]] = {
    "ollama": {"label": "Ollama (local)", "endpoint": "http://cdip-ollama:11434", "credentials": [], "extra": [], "list": True},
    "openai": {"label": "OpenAI", "endpoint": "https://api.openai.com/v1", "credentials": ["api_key"], "extra": [], "list": True},
    "azure_openai": {"label": "Azure OpenAI", "endpoint": "", "credentials": ["api_key"], "extra": ["api_version"], "list": False},
    "anthropic": {"label": "Anthropic", "endpoint": "https://api.anthropic.com", "credentials": ["api_key"], "extra": [], "list": True},
    "bedrock": {"label": "AWS Bedrock", "endpoint": "", "credentials": ["access_key_id", "secret_access_key", "session_token"],
                "extra": ["region"], "list": True},
    "gemini": {"label": "Google Gemini", "endpoint": "https://generativelanguage.googleapis.com", "credentials": ["api_key"],
               "extra": [], "list": True},
    "openai_compatible": {"label": "Compatible con OpenAI", "endpoint": "", "credentials": ["api_key"], "extra": [], "list": True},
}
REQUIRED_CREDENTIALS = {"openai": ["api_key"], "azure_openai": ["api_key"], "anthropic": ["api_key"],
                        "bedrock": ["access_key_id", "secret_access_key"], "gemini": ["api_key"]}


class PolicyError(ValueError):
    """Configuration refused by the network/security policy (message in Spanish)."""


def _cdip_host(host: str) -> bool:
    return host.startswith("cdip-") or host in ("127.0.0.1", "localhost")


def _public(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


def endpoint_for(provider: str, endpoint: str | None, extra: dict[str, str]) -> str:
    if provider == "bedrock":
        region = extra.get("region") or ""
        if not region or not all(c.isalnum() or c == "-" for c in region):
            raise PolicyError("Indica una región de AWS válida (por ejemplo, eu-west-1).")
        return endpoint or f"https://bedrock-runtime.{region}.amazonaws.com"
    return (endpoint or PROVIDERS[provider]["endpoint"]).rstrip("/")


def check_endpoint(provider: str, endpoint: str, resolve: bool = True) -> bool:
    """Validate the endpoint and return True when it is EXTERNAL (outside the CDIP host)."""
    if provider not in PROVIDERS:
        raise PolicyError("Proveedor no admitido.")
    parts = urlsplit(endpoint)
    host = parts.hostname or ""
    if not endpoint or parts.scheme not in ("http", "https") or parts.username or parts.password or not host:
        raise PolicyError("El endpoint no es una URL válida.")
    if parts.query or parts.fragment:
        raise PolicyError("El endpoint no puede incluir parámetros ni fragmentos.")
    if provider == "ollama":
        if not _cdip_host(host):
            raise PolicyError("Ollama solo se admite como servicio local de la plataforma.")
        return False
    if provider == "openai_compatible" and _cdip_host(host):
        return False  # a model server inside CDIP (internal network): not external
    if parts.scheme != "https":
        raise PolicyError("Los proveedores externos solo se admiten por HTTPS.")
    try:
        ipaddress.ip_address(host)
        is_ip = True
    except ValueError:
        is_ip = False
    if is_ip:
        raise PolicyError("Usa el nombre DNS del proveedor, no una dirección IP.")
    if resolve and not _public(host):
        raise PolicyError("El endpoint no resuelve a una dirección pública (se bloquean redes internas y metadatos).")
    return True


def _client(timeout_s: float, transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(timeout_s, connect=10.0), trust_env=False, follow_redirects=False,
                             transport=transport, limits=httpx.Limits(keepalive_expiry=CLIENT_KEEPALIVE_EXPIRY_S))


def _fail(r: httpx.Response) -> UpstreamUnavailable:
    detail = f"HTTP {r.status_code}"
    try:
        body = r.json()
        msg = (body.get("error") or {}).get("message") if isinstance(body.get("error"), dict) else body.get("error") or body.get("message")
        if isinstance(msg, str):
            detail += f": {msg[:160]}"
    except (ValueError, AttributeError):
        pass
    return UpstreamUnavailable("llm", detail)


def _split_system(messages: list[dict]) -> tuple[str, list[dict]]:
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    return system, [m for m in messages if m["role"] != "system"]


async def _sse(r: httpx.Response) -> AsyncIterator[dict]:
    async for line in r.aiter_lines():
        if line.startswith("data:"):
            data = line[5:].strip()
            if data and data != "[DONE]":
                try:
                    yield json.loads(data)
                except ValueError:
                    continue


class Provider:
    kind = "base"

    def __init__(self, endpoint: str, credentials: dict[str, str], extra: dict[str, str], timeout_s: float,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.endpoint, self.credentials, self.extra = endpoint.rstrip("/"), credentials, extra
        self.client = _client(timeout_s, transport)

    async def aclose(self) -> None:
        await self.client.aclose()

    async def models(self) -> list[str] | None:
        return None

    async def chat(self, model: str, messages: list[dict], max_tokens: int, temperature: float) -> AsyncIterator[str]:
        raise NotImplementedError
        yield ""  # pragma: no cover


class OllamaProvider(Provider):
    kind = "ollama"

    EMBEDDING_FAMILIES = {"bert", "nomic-bert", "xlm-roberta", "jina-bert"}

    async def models(self) -> list[str] | None:
        """Chat models only: embedding models (e.g. bge-m3, used by M05) are not generation models."""
        try:
            r = await self.client.get(self.endpoint + "/api/tags", timeout=5)
            out = []
            for m in r.json().get("models", []):
                fams = set((m.get("details") or {}).get("families") or []) | {(m.get("details") or {}).get("family")}
                if fams & self.EMBEDDING_FAMILIES or "embed" in m["name"]:
                    continue
                out.append(m["name"])
            return sorted(out)
        except (httpx.HTTPError, ValueError, KeyError):
            return []

    async def chat(self, model, messages, max_tokens, temperature):
        body = {"model": model, "messages": messages, "stream": True, "keep_alive": "30m",
                "options": {"num_thread": int(self.extra.get("threads", 8)), "num_ctx": int(self.extra.get("ctx", 8192)),
                            "num_predict": max_tokens, "temperature": temperature, "seed": 7}}
        try:
            async with self.client.stream("POST", self.endpoint + "/api/chat", json=body) as r:
                if r.status_code != 200:
                    await r.aread()
                    raise _fail(r)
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


class OpenAIProvider(Provider):
    """OpenAI and any OpenAI-compatible endpoint (/chat/completions with SSE, /models)."""
    kind = "openai"

    def _headers(self) -> dict[str, str]:
        key = self.credentials.get("api_key")
        return {"Authorization": f"Bearer {key}"} if key else {}

    def _url(self, path: str, model: str | None = None) -> str:
        return self.endpoint + path

    async def models(self):
        try:
            r = await self.client.get(self._url("/models"), headers=self._headers())
        except httpx.HTTPError as exc:
            raise UpstreamUnavailable("llm", type(exc).__name__) from exc
        if r.status_code != 200:
            raise _fail(r)
        return sorted(m["id"] for m in r.json().get("data", []))

    def _body(self, model, messages, max_tokens, temperature):
        return {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature, "stream": True}

    async def chat(self, model, messages, max_tokens, temperature):
        try:
            async with self.client.stream("POST", self._url("/chat/completions", model), headers=self._headers(),
                                          json=self._body(model, messages, max_tokens, temperature)) as r:
                if r.status_code != 200:
                    await r.aread()
                    raise _fail(r)
                async for ev in _sse(r):
                    for ch in ev.get("choices", []):
                        piece = (ch.get("delta") or {}).get("content")
                        if piece:
                            yield piece
        except httpx.HTTPError as exc:
            raise UpstreamUnavailable("llm", type(exc).__name__) from exc


class AzureOpenAIProvider(OpenAIProvider):
    """Azure OpenAI: the model is the DEPLOYMENT name; api-key header; api-version query parameter."""
    kind = "azure_openai"

    def _headers(self):
        return {"api-key": self.credentials.get("api_key", "")}

    def _url(self, path, model=None):
        ver = quote(self.extra.get("api_version") or "2024-10-21", safe="-")
        return f"{self.endpoint}/openai/deployments/{quote(model or '', safe='')}{path}?api-version={ver}"

    def _body(self, model, messages, max_tokens, temperature):
        return {"messages": messages, "max_tokens": max_tokens, "temperature": temperature, "stream": True}

    async def models(self):
        return None  # deployments are not listable with a data-plane key


class AnthropicProvider(Provider):
    kind = "anthropic"

    def _headers(self):
        return {"x-api-key": self.credentials.get("api_key", ""), "anthropic-version": "2023-06-01"}

    async def models(self):
        try:
            r = await self.client.get(self.endpoint + "/v1/models", headers=self._headers())
        except httpx.HTTPError as exc:
            raise UpstreamUnavailable("llm", type(exc).__name__) from exc
        if r.status_code != 200:
            raise _fail(r)
        return sorted(m["id"] for m in r.json().get("data", []))

    async def chat(self, model, messages, max_tokens, temperature):
        system, rest = _split_system(messages)
        body = {"model": model, "max_tokens": max_tokens, "temperature": temperature, "stream": True, "messages": rest}
        if system:
            body["system"] = system
        try:
            async with self.client.stream("POST", self.endpoint + "/v1/messages", headers=self._headers(), json=body) as r:
                if r.status_code != 200:
                    await r.aread()
                    raise _fail(r)
                async for ev in _sse(r):
                    if ev.get("type") == "content_block_delta":
                        piece = (ev.get("delta") or {}).get("text")
                        if piece:
                            yield piece
                    elif ev.get("type") == "error":
                        raise UpstreamUnavailable("llm", str(ev.get("error"))[:200])
        except httpx.HTTPError as exc:
            raise UpstreamUnavailable("llm", type(exc).__name__) from exc


class GeminiProvider(Provider):
    kind = "gemini"

    def _headers(self):
        return {"x-goog-api-key": self.credentials.get("api_key", "")}

    async def models(self):
        try:
            r = await self.client.get(self.endpoint + "/v1beta/models", headers=self._headers(), params={"pageSize": 200})
        except httpx.HTTPError as exc:
            raise UpstreamUnavailable("llm", type(exc).__name__) from exc
        if r.status_code != 200:
            raise _fail(r)
        return sorted(m["name"].removeprefix("models/") for m in r.json().get("models", [])
                      if "generateContent" in m.get("supportedGenerationMethods", []))

    async def chat(self, model, messages, max_tokens, temperature):
        system, rest = _split_system(messages)
        body: dict[str, Any] = {
            "contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]} for m in rest],
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temperature}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        url = f"{self.endpoint}/v1beta/models/{quote(model, safe='.-_')}:streamGenerateContent"
        try:
            async with self.client.stream("POST", url, params={"alt": "sse"}, headers=self._headers(), json=body) as r:
                if r.status_code != 200:
                    await r.aread()
                    raise _fail(r)
                async for ev in _sse(r):
                    for cand in ev.get("candidates", []):
                        for part in (cand.get("content") or {}).get("parts", []):
                            if part.get("text"):
                                yield part["text"]
        except httpx.HTTPError as exc:
            raise UpstreamUnavailable("llm", type(exc).__name__) from exc


# ---------------------------------------------------------------- AWS Signature Version 4 (standard library only)
def sigv4_headers(method: str, url: str, body: bytes, region: str, service: str, access_key: str, secret_key: str,
                  session_token: str | None = None, now: _dt.datetime | None = None) -> dict[str, str]:
    now = now or _dt.datetime.now(_dt.timezone.utc)
    amz_date, date = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    parts = urlsplit(url)
    canonical_uri = quote(parts.path or "/", safe="/-_.~%")
    query = "&".join(sorted(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in
                            (p.split("=", 1) if "=" in p else (p, "") for p in parts.query.split("&") if p)))
    payload_hash = hashlib.sha256(body).hexdigest()
    headers = {"host": parts.netloc, "x-amz-date": amz_date}
    if session_token:
        headers["x-amz-security-token"] = session_token
    signed = ";".join(sorted(headers))
    canonical = "\n".join([method, canonical_uri, query, "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)), signed, payload_hash])
    scope = f"{date}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = f"AWS4{secret_key}".encode()
    for part in (date, region, service, "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    out = {k: v for k, v in headers.items() if k != "host"}
    out["Authorization"] = f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed}, Signature={signature}"
    return out


class BedrockProvider(Provider):
    """AWS Bedrock Converse API (non-streaming: the answer arrives in one piece). Models listed through the control plane."""
    kind = "bedrock"

    def _signed(self, method: str, url: str, body: bytes, service: str = "bedrock") -> dict[str, str]:
        c = self.credentials
        return sigv4_headers(method, url, body, self.extra.get("region", ""), service, c.get("access_key_id", ""),
                             c.get("secret_access_key", ""), c.get("session_token") or None)

    async def models(self):
        region = self.extra.get("region", "")
        url = f"https://bedrock.{region}.amazonaws.com/foundation-models?byOutputModality=TEXT"
        try:
            r = await self.client.get(url, headers=self._signed("GET", url, b""))
        except httpx.HTTPError as exc:
            raise UpstreamUnavailable("llm", type(exc).__name__) from exc
        if r.status_code != 200:
            raise _fail(r)
        return sorted(m["modelId"] for m in r.json().get("modelSummaries", []))

    async def chat(self, model, messages, max_tokens, temperature):
        system, rest = _split_system(messages)
        body: dict[str, Any] = {"messages": [{"role": m["role"], "content": [{"text": m["content"]}]} for m in rest],
                                "inferenceConfig": {"maxTokens": max_tokens, "temperature": temperature}}
        if system:
            body["system"] = [{"text": system}]
        raw = json.dumps(body).encode()
        url = f"{self.endpoint}/model/{quote(model, safe='')}/converse"
        headers = {**self._signed("POST", url, raw), "content-type": "application/json"}
        try:
            r = await self.client.post(url, content=raw, headers=headers)
        except httpx.HTTPError as exc:
            raise UpstreamUnavailable("llm", type(exc).__name__) from exc
        if r.status_code != 200:
            raise _fail(r)
        for part in r.json().get("output", {}).get("message", {}).get("content", []):
            if part.get("text"):
                yield part["text"]


ADAPTERS = {"ollama": OllamaProvider, "openai": OpenAIProvider, "openai_compatible": OpenAIProvider,
            "azure_openai": AzureOpenAIProvider, "anthropic": AnthropicProvider, "gemini": GeminiProvider,
            "bedrock": BedrockProvider}


def build(provider: str, endpoint: str, credentials: dict[str, str], extra: dict[str, str], timeout_s: float,
          transport: httpx.AsyncBaseTransport | None = None) -> Provider:
    return ADAPTERS[provider](endpoint, credentials, extra, timeout_s, transport)


def missing_credentials(provider: str, credentials: dict[str, str]) -> list[str]:
    return [k for k in REQUIRED_CREDENTIALS.get(provider, []) if not credentials.get(k)]
