"""Provider-independent LLM configuration with REAL PostgreSQL (cdip_m07) and the REAL local runtime (cdip-ollama):
bootstrap, real connection test with latency, hot activation without restart, failed activation keeping the previous
configuration, rollback, persistence across a new manager (restart), encrypted credentials, external-provider
confirmation and pending validation without credentials. No external provider is ever reported as working."""

from __future__ import annotations

import asyncio
import json

import pytest

from cdip_rag.db import Database
from cdip_rag.llmconfig import LlmConfigIn, LlmError, LlmManager
from cdip_rag.service import RagService
from test_m07_integration import OLLAMA, settings

KEY = "clave-de-cifrado-de-pruebas-" + "z" * 20


@pytest.fixture()
def env():
    s = settings(ollama_url=OLLAMA, llm_key=KEY)
    loop = asyncio.new_event_loop()
    db = Database(s)
    assert loop.run_until_complete(db.connect()), db.last_error

    async def clean():
        async with db.tx() as c:
            await c.execute("TRUNCATE llm_config_events, llm_configs RESTART IDENTITY CASCADE")
    loop.run_until_complete(clean())
    m = LlmManager(s, db)
    loop.run_until_complete(m.load())
    yield {"s": s, "db": db, "m": m, "run": loop.run_until_complete}
    loop.run_until_complete(m.provider.aclose())
    loop.run_until_complete(db.close())
    loop.close()


def cfg(**kw) -> LlmConfigIn:
    base = {"provider": "ollama", "fast_model": "qwen2.5:1.5b", "precise_model": "qwen2.5:7b", "temperature": 0.1,
            "max_tokens": 300, "timeout_s": 600}
    base.update(kw)
    return LlmConfigIn(**base)


def test_bootstrap_is_local_ollama(env):
    m = env["m"]
    assert m.cfg["provider"] == "ollama" and m.cfg["status"] == "active" and m.precise == "qwen2.5:7b" and m.fast == "qwen2.5:1.5b"


def test_real_connection_test_measures_latency(env):
    res = env["run"](env["m"].test(cfg(), "user:admin", "req-it"))
    assert res["status"] == "ok", res
    assert {r["model"] for r in res["models"]} == {"qwen2.5:7b", "qwen2.5:1.5b"}
    assert all(r["ok"] and r["latency_ms"] > 0 and r["first_token_ms"] > 0 and r["sample"] for r in res["models"])


def test_hot_activation_failed_activation_rollback_and_persistence(env):
    m, run = env["m"], env["run"]
    first_id = m.cfg["id"]
    # activate a different configuration (fast and precise = 1.5b) without restarting
    out = run(m.activate(cfg(precise_model="qwen2.5:1.5b", max_tokens=200), "user:admin", False, "req-it"))
    assert out["activated"] and m.precise == "qwen2.5:1.5b" and m.max_tokens == 200
    svc = RagService(env["s"], env["db"], None, None, None, m)
    assert svc.default_model == "qwen2.5:1.5b" and svc.models == ["qwen2.5:1.5b"]
    pieces = run(_collect(svc.gen.chat("qwen2.5:1.5b", [{"role": "user", "content": "Di hola"}], 8, 0)))
    assert "".join(pieces).strip()  # the swapped provider really answers
    active_id = m.cfg["id"]
    # a failing activation (model not installed) keeps the active configuration
    bad = run(m.activate(cfg(precise_model="modelo-inexistente:1b"), "user:admin", False, "req-it"))
    assert not bad["activated"] and "Se mantiene la configuración anterior" in bad["message"] and m.cfg["id"] == active_id
    # rollback to the previous (bootstrap) version, tested again before activation
    rb = run(m.rollback("user:admin", "req-it"))
    assert rb["restored"] and m.cfg["id"] == first_id and m.precise == "qwen2.5:7b"
    # persistence: a new manager (restart of M07) loads the same active version
    m2 = LlmManager(env["s"], env["db"])
    run(m2.load())
    assert m2.cfg["id"] == first_id and m2.precise == "qwen2.5:7b"
    run(m2.provider.aclose())
    hist = run(m.history(20))
    statuses = {c["id"]: c["status"] for c in hist["configs"]}
    assert statuses[first_id] == "active" and statuses[active_id] == "rolled_back" and "failed" in statuses.values()
    actions = [(e["action"], e["outcome"]) for e in hist["events"]]
    assert ("llm.config.activate", "ok") in actions and ("llm.config.activate", "error") in actions and ("llm.config.rollback", "ok") in actions


def test_external_provider_needs_credentials_and_confirmation(env):
    m, run = env["m"], env["run"]
    m.resolve = False  # the isolated test network has no DNS for public hosts (policy itself: unit tests)
    body = cfg(provider="anthropic", fast_model="claude-haiku", precise_model="claude-sonnet")
    res = run(m.test(body, "user:admin", "req-it"))
    assert res["status"] == "pending_validation" and res["external"] is True  # nothing simulated, no call made
    with pytest.raises(LlmError) as e:
        run(m.activate(body, "user:admin", False, "req-it"))
    assert e.value.code == "external_confirmation_required"
    out = run(m.activate(body, "user:admin", True, "req-it"))
    assert not out["activated"] and out["result"]["status"] == "pending_validation" and m.cfg["provider"] == "ollama"


def test_credentials_are_encrypted_at_rest(env):
    m, run = env["m"], env["run"]
    m.resolve = False
    body = cfg(provider="openai", fast_model="gpt-x", precise_model="gpt-y", credentials={"api_key": "sk-integracion-secreta"})
    out = run(m.activate(body, "user:admin", True, "req-it"))  # the provider is not reachable from the test network: fails
    assert not out["activated"]

    async def raw():
        async with env["db"].acquire() as c:
            return await c.fetchrow("SELECT credentials_enc, row_to_json(l)::text AS j FROM llm_configs l WHERE provider = 'openai'")
    r = run(raw())
    assert r["credentials_enc"] and "sk-integracion-secreta" not in r["j"]
    assert m.vault.open(r["credentials_enc"]) == {"api_key": "sk-integracion-secreta"}
    hist = json.dumps(run(m.history(10)))
    assert "sk-integracion-secreta" not in hist


async def _collect(gen):
    return [x async for x in gen]
