"""Provider-independent LLM layer of M07: adapters (wire format of every provider), SigV4, network policy, credential
vault and the real-test logic. HTTP peers are MockTransports here; real inference against local Ollama is in
tests_integration. External providers are NEVER reported as validated without a real call."""

from __future__ import annotations

import asyncio
import datetime as dt
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from cdip_rag import providers as P
from cdip_rag.app import create_app
from cdip_rag.config import RagSettings
from cdip_rag.llmconfig import LlmConfigIn, LlmManager, Vault

from test_m07_unit import ADMIN, SERVICE, USER, introspector, settings


def run(coro):
    return asyncio.run(coro)


async def collect(gen):
    return [x async for x in gen]


# ------------------------------------------------------------------ network policy
@pytest.mark.parametrize("provider,url,msg", [
    ("ollama", "https://api.example.com", "local"),
    ("openai", "http://api.openai.com/v1", "HTTPS"),
    ("openai_compatible", "https://169.254.169.254/v1", "dirección IP"),
    ("openai", "https://localhost:8443/v1", "pública"),
    ("anthropic", "ftp://api.anthropic.com", "URL"),
    ("openai", "https://user:pw@api.openai.com/v1", "URL"),
])
def test_endpoint_policy_refuses(provider, url, msg):
    with pytest.raises(P.PolicyError) as e:
        P.check_endpoint(provider, url, resolve=True)
    assert msg in str(e.value)


def test_endpoint_policy_internal_and_external():
    assert P.check_endpoint("ollama", "http://cdip-ollama:11434") is False
    assert P.check_endpoint("openai_compatible", "http://cdip-llm:8000/v1") is False  # inside CDIP: not external
    assert P.check_endpoint("openai", "https://api.openai.com/v1", resolve=False) is True
    assert P.endpoint_for("bedrock", None, {"region": "eu-west-1"}) == "https://bedrock-runtime.eu-west-1.amazonaws.com"
    with pytest.raises(P.PolicyError):
        P.endpoint_for("bedrock", None, {"region": "eu-west-1; rm"})


# ------------------------------------------------------------------ SigV4 (official AWS test-suite vector "get-vanilla")
def test_sigv4_matches_the_aws_reference_vector():
    h = P.sigv4_headers("GET", "https://example.amazonaws.com/", b"", "us-east-1", "service", "AKIDEXAMPLE",
                        "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY", now=dt.datetime(2015, 8, 30, 12, 36, tzinfo=dt.timezone.utc))
    assert h["Authorization"] == ("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
                                  "SignedHeaders=host;x-amz-date, Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31")


# ------------------------------------------------------------------ adapters: wire formats
MSGS = [{"role": "system", "content": "Sistema"}, {"role": "user", "content": "Hola"}]


def sse(*events) -> bytes:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode() + b"data: [DONE]\n\n"


def test_openai_and_compatible():
    seen = {}

    def h(req):
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers.get("authorization"), json.loads(req.content or b"{}")
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "gpt-b"}, {"id": "gpt-a"}]})
        return httpx.Response(200, content=sse({"choices": [{"delta": {"content": "O"}}]}, {"choices": [{"delta": {"content": "K"}}]}))
    p = P.build("openai", "https://api.openai.com/v1", {"api_key": "sk-x"}, {}, 30, httpx.MockTransport(h))
    assert run(collect(p.chat("gpt-a", MSGS, 10, 0.1))) == ["O", "K"]
    assert seen["url"] == "https://api.openai.com/v1/chat/completions" and seen["auth"] == "Bearer sk-x"
    assert seen["body"]["max_tokens"] == 10 and seen["body"]["stream"] is True
    assert run(p.models()) == ["gpt-a", "gpt-b"]


def test_azure_uses_deployment_api_key_and_version():
    seen = {}

    def h(req):
        seen["url"], seen["key"], seen["body"] = str(req.url), req.headers.get("api-key"), json.loads(req.content)
        return httpx.Response(200, content=sse({"choices": [{"delta": {"content": "OK"}}]}))
    p = P.build("azure_openai", "https://res.openai.azure.com", {"api_key": "k"}, {"api_version": "2024-10-21"}, 30, httpx.MockTransport(h))
    assert run(collect(p.chat("mi-despliegue", MSGS, 5, 0))) == ["OK"]
    assert seen["url"] == "https://res.openai.azure.com/openai/deployments/mi-despliegue/chat/completions?api-version=2024-10-21"
    assert seen["key"] == "k" and "model" not in seen["body"]
    assert run(p.models()) is None  # not listable


def test_anthropic_system_and_stream():
    seen = {}

    def h(req):
        seen["h"], seen["body"] = req.headers, json.loads(req.content)
        return httpx.Response(200, content=sse({"type": "message_start"}, {"type": "content_block_delta", "delta": {"text": "OK"}}))
    p = P.build("anthropic", "https://api.anthropic.com", {"api_key": "a"}, {}, 30, httpx.MockTransport(h))
    assert run(collect(p.chat("claude-x", MSGS, 5, 0))) == ["OK"]
    assert seen["h"]["x-api-key"] == "a" and seen["h"]["anthropic-version"] == "2023-06-01"
    assert seen["body"]["system"] == "Sistema" and seen["body"]["messages"] == [{"role": "user", "content": "Hola"}]


def test_gemini_format():
    seen = {}

    def h(req):
        seen["url"], seen["key"], seen["body"] = str(req.url), req.headers.get("x-goog-api-key"), json.loads(req.content)
        return httpx.Response(200, content=sse({"candidates": [{"content": {"parts": [{"text": "OK"}]}}]}))
    p = P.build("gemini", "https://generativelanguage.googleapis.com", {"api_key": "g"}, {}, 30, httpx.MockTransport(h))
    assert run(collect(p.chat("gemini-x", MSGS, 5, 0))) == ["OK"]
    assert "models/gemini-x:streamGenerateContent?alt=sse" in seen["url"] and seen["key"] == "g"
    assert seen["body"]["systemInstruction"]["parts"][0]["text"] == "Sistema"


def test_bedrock_converse_is_signed():
    seen = {}

    def h(req):
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers.get("authorization"), json.loads(req.content)
        return httpx.Response(200, json={"output": {"message": {"content": [{"text": "OK"}]}}})
    p = P.build("bedrock", "https://bedrock-runtime.eu-west-1.amazonaws.com", {"access_key_id": "AK", "secret_access_key": "SK"},
                {"region": "eu-west-1"}, 30, httpx.MockTransport(h))
    assert run(collect(p.chat("anthropic.claude-v", MSGS, 5, 0))) == ["OK"]
    assert seen["url"].endswith("/model/anthropic.claude-v/converse")
    assert seen["auth"].startswith("AWS4-HMAC-SHA256 Credential=AK/") and "/eu-west-1/bedrock/aws4_request" in seen["auth"]
    assert seen["body"]["system"] == [{"text": "Sistema"}]


def test_provider_errors_are_reported_not_hidden():
    p = P.build("openai", "https://api.openai.com/v1", {"api_key": "bad"}, {}, 30,
                httpx.MockTransport(lambda r: httpx.Response(401, json={"error": {"message": "Incorrect API key"}})))
    with pytest.raises(P.UpstreamUnavailable) as e:
        run(collect(p.chat("gpt", MSGS, 5, 0)))
    assert "401" in e.value.detail and "Incorrect API key" in e.value.detail


# ------------------------------------------------------------------ vault and manager (no database needed)
def test_vault_encrypts_and_needs_its_key():
    v = Vault("k" * 40)
    token = v.seal({"api_key": "sk-secreto"})
    assert "sk-secreto" not in token and v.open(token) == {"api_key": "sk-secreto"}
    with pytest.raises(Exception):
        Vault("otra-clave-" * 4).open(token)
    with pytest.raises(Exception):
        Vault(None).seal({"api_key": "x"})


def test_missing_credentials_are_pending_validation_and_nothing_is_called():
    calls = []
    m = LlmManager(settings(llm_key="k" * 40, ollama_url="http://cdip-ollama:11434"), None,
                   transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(500)), resolve=False)
    cfg = {"provider": "anthropic", "endpoint": "https://api.anthropic.com", "fast_model": "a", "precise_model": "b",
           "temperature": 0.1, "max_tokens": 100, "timeout_s": 30, "extra": {}, "external": True}
    res = run(m._probe(cfg, {}))
    assert res["status"] == "pending_validation" and "pendiente de validación" in res["message"] and calls == []


def test_real_probe_logic_with_local_runtime_protocol():
    def h(req):
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen2.5:7b"}]})
        body = json.loads(req.content)
        return httpx.Response(200, content=(json.dumps({"message": {"content": "OK"}}) + "\n" +
                                            json.dumps({"done": True, "message": {"content": ""}}) + "\n").encode()) \
            if body["model"] == "qwen2.5:7b" else httpx.Response(404, json={"error": "model not found"})
    m = LlmManager(settings(ollama_url="http://cdip-ollama:11434"), None, transport=httpx.MockTransport(h), resolve=False)
    cfg = {"provider": "ollama", "endpoint": "http://cdip-ollama:11434", "fast_model": "qwen2.5:7b", "precise_model": "qwen2.5:7b",
           "temperature": 0.1, "max_tokens": 100, "timeout_s": 30, "extra": {}, "external": False}
    ok = run(m._probe(cfg, {}))
    assert ok["status"] == "ok" and ok["models"][0]["sample"] == "OK" and ok["models"][0]["latency_ms"] >= 0
    bad = run(m._probe({**cfg, "fast_model": "no-existe"}, {}))
    assert bad["status"] == "error" and any("no está disponible" in r.get("error", "") for r in bad["models"])


def test_public_view_never_contains_credentials():
    m = LlmManager(settings(llm_key="k" * 40, ollama_url="http://cdip-ollama:11434"), None, resolve=False)
    cfg = {**m.cfg, "provider": "openai", "credentials_enc": m.vault.seal({"api_key": "sk-muy-secreta"})}
    view = m.public(cfg)
    assert view["credentials_configured"] == ["api_key"] and "sk-muy-secreta" not in json.dumps(view)


def test_config_input_is_strict():
    with pytest.raises(Exception):
        LlmConfigIn(provider="openai", fast_model="a", precise_model="b", credentials={"password": "x"})
    with pytest.raises(Exception):
        LlmConfigIn(provider="hack", fast_model="a", precise_model="b")
    with pytest.raises(Exception):
        LlmConfigIn(provider="openai", fast_model="a b", precise_model="b")
    with pytest.raises(Exception):
        LlmConfigIn(provider="openai", fast_model="a", precise_model="b", temperature=3)


# ------------------------------------------------------------------ admin API authorisation
def test_llm_admin_api_is_for_administrators_only():
    s = settings(ollama_url="http://cdip-ollama:11434")
    with TestClient(create_app(s, introspector=introspector())) as c:
        body = {"provider": "ollama", "fast_model": "qwen2.5:1.5b", "precise_model": "qwen2.5:7b"}
        assert c.get("/api/v1/llm/config").status_code == 401
        assert c.get("/api/v1/llm/config", headers={"Authorization": f"Bearer {USER}"}).status_code == 403
        assert c.get("/api/v1/llm/config", headers={"Authorization": f"Bearer {SERVICE}"}).status_code == 403
        assert c.post("/api/v1/llm/activate", json=body, headers={"Authorization": f"Bearer {USER}"}).status_code == 403
        r = c.get("/api/v1/llm/config", headers={"Authorization": f"Bearer {ADMIN}"})
        assert r.status_code == 200
        cfg = r.json()
        assert cfg["active"]["provider"] == "ollama" and cfg["embeddings"]["managed_by"] == "M05"
        assert {p["id"] for p in cfg["providers"]} == set(P.PROVIDERS)
        models = c.get("/api/v1/models", headers={"Authorization": f"Bearer {USER}"}).json()
        assert models["default"] == "qwen2.5:7b" and [i["label"] for i in models["items"]] == ["Preciso (qwen2.5:7b)", "Rápido (qwen2.5:1.5b)"]


def test_settings_llm_key_validation():
    with pytest.raises(Exception):
        RagSettings(environment="test", llm_key="corta")


def test_responses_follow_the_published_contracts():
    from pathlib import Path
    from jsonschema import Draft202012Validator
    root = Path(__file__).resolve().parents[1] / "contracts/rag/v1"
    cfg_v = Draft202012Validator(json.loads((root / "llm-config.schema.json").read_text()))
    test_v = Draft202012Validator(json.loads((root / "llm-test.schema.json").read_text()))
    m = LlmManager(settings(llm_key="k" * 40, ollama_url="http://cdip-ollama:11434"), None, resolve=False)
    assert list(cfg_v.iter_errors(m.public())) == []
    pending = run(m._probe({**m.cfg, "provider": "openai", "endpoint": "https://api.openai.com/v1", "external": True}, {}))
    assert list(test_v.iter_errors(pending)) == []

    def h(req):
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen2.5:7b"}, {"name": "qwen2.5:1.5b"}]})
        return httpx.Response(200, content=b'{"message": {"content": "OK"}}\n{"done": true}\n')
    m2 = LlmManager(settings(ollama_url="http://cdip-ollama:11434"), None, transport=httpx.MockTransport(h), resolve=False)
    ok = run(m2._probe(m2.cfg, {}))
    assert ok["status"] == "ok" and list(test_v.iter_errors(ok)) == []


def test_ollama_lists_chat_models_only_never_the_embedding_model():
    tags = {"models": [{"name": "qwen2.5:7b", "details": {"family": "qwen2", "families": ["qwen2"]}},
                       {"name": "bge-m3:latest", "details": {"family": "bert", "families": ["bert"]}},
                       {"name": "nomic-embed-text", "details": {"family": "nomic-bert"}}]}
    p = P.build("ollama", "http://cdip-ollama:11434", {}, {}, 30, httpx.MockTransport(lambda r: httpx.Response(200, json=tags)))
    assert run(p.models()) == ["qwen2.5:7b"]
