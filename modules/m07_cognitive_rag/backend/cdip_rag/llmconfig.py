"""Provider-independent LLM configuration of M07 (administered from M01 → «Motor de IA»).

- Versions persisted in cdip_m07.llm_configs; exactly one is active. Ollama (local) is the default and the bootstrap.
- Credentials are encrypted at rest (Fernet, key derived from the Docker secret CDIP_M07_LLM_KEY_FILE) and never leave
  M07: the API only says which credential fields are configured.
- «Probar conexión» performs a REAL inference with the fast and the precise model and measures latency. Missing
  credentials give `pending_validation` (no call is made, nothing is simulated).
- Activation: validate → real test → swap the in-memory provider (no restart) → persist. If anything fails, the
  previous configuration stays active (it is never replaced by an untested one). «Restaurar» reactivates the previous
  version after testing it again.
- Sending document content to an EXTERNAL provider requires an explicit confirmation, recorded with who and when.
- Every test, activation, failure and rollback is recorded locally and audited in M14 (never with secrets).
- The embedding model (M05) is not part of this configuration: changing the LLM never re-indexes documents.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import time
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import providers as P
from .clients import UpstreamUnavailable
from .config import RagSettings
from .db import Database

log = logging.getLogger("cdip.rag")
MODEL_RE = r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}$"
CRED_KEYS = {"api_key", "access_key_id", "secret_access_key", "session_token"}
TEST_MESSAGES = [{"role": "system", "content": "Eres un comprobador de conexión. Responde en español."},
                 {"role": "user", "content": "Responde únicamente con la palabra OK."}]


class LlmConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["ollama", "openai", "azure_openai", "anthropic", "bedrock", "gemini", "openai_compatible"]
    endpoint: str | None = Field(default=None, max_length=500)
    fast_model: str = Field(pattern=MODEL_RE)
    precise_model: str = Field(pattern=MODEL_RE)
    temperature: float = Field(default=0.1, ge=0, le=1)
    max_tokens: int = Field(default=700, ge=16, le=8192)
    timeout_s: float = Field(default=120, ge=5, le=1800)
    extra: dict[str, str] = Field(default_factory=dict)
    credentials: dict[str, str] = Field(default_factory=dict)

    @field_validator("extra")
    @classmethod
    def _extra(cls, v: dict[str, str]) -> dict[str, str]:
        if set(v) - {"api_version", "region"} or any(len(x) > 64 for x in v.values()):
            raise ValueError("extra fields not allowed")
        return {k: x.strip() for k, x in v.items() if x.strip()}

    @field_validator("credentials")
    @classmethod
    def _creds(cls, v: dict[str, str]) -> dict[str, str]:
        if set(v) - CRED_KEYS or any(len(x) > 4096 for x in v.values()):
            raise ValueError("credential fields not allowed")
        return {k: x.strip() for k, x in v.items() if x.strip()}


class LlmError(Exception):
    def __init__(self, status: int, code: str, message: str, detail: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.detail = status, code, message, detail or {}


class Vault:
    """Fernet encryption of provider credentials; the key comes from a Docker secret, never from the database."""

    def __init__(self, secret: str | None):
        self._f = None
        if secret:
            from cryptography.fernet import Fernet
            self._f = Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))

    @property
    def available(self) -> bool:
        return self._f is not None

    def seal(self, creds: dict[str, str]) -> str | None:
        if not creds:
            return None
        if self._f is None:
            raise LlmError(503, "vault_unavailable", "Falta el secreto de cifrado de credenciales; no se pueden guardar claves.")
        return self._f.encrypt(json.dumps(creds).encode()).decode()

    def open(self, token: str | None) -> dict[str, str]:
        if not token:
            return {}
        if self._f is None:
            raise LlmError(503, "vault_unavailable", "Falta el secreto de cifrado de credenciales.")
        return json.loads(self._f.decrypt(token.encode()))


def bootstrap(settings: RagSettings) -> dict[str, Any]:
    models = settings.models
    fast = next((m for m in models if m != settings.default_model), settings.default_model)
    return {"id": None, "provider": "ollama", "endpoint": (settings.ollama_url or "http://cdip-ollama:11434").rstrip("/"),
            "fast_model": fast, "precise_model": settings.default_model, "temperature": settings.temperature,
            "max_tokens": settings.max_answer_tokens, "timeout_s": settings.llm_timeout_s, "extra": {},
            "credentials_enc": None, "external": False, "status": "active", "created_by": "sistema (configuración inicial)",
            "created_at": None, "external_confirmed_by": None, "external_confirmed_at": None, "test_result": {}}


class LlmManager:
    def __init__(self, settings: RagSettings, db: Database, transport: httpx.AsyncBaseTransport | None = None,
                 resolve: bool = True):
        self.s, self.db, self.transport, self.resolve = settings, db, transport, resolve
        secret = settings.llm_key.get_secret_value() if settings.llm_key else None
        self.vault = Vault(secret)
        self.cfg = bootstrap(settings)
        self.provider: P.Provider = self._build(self.cfg, {})
        self.loaded = False
        self._lock = asyncio.Lock()
        self.available_models: set[str] = set()

    # ------------------------------------------------------------------ helpers
    def _ollama_extra(self) -> dict[str, str]:
        return {"threads": str(self.s.llm_threads), "ctx": str(self.s.llm_ctx)}

    def _build(self, cfg: dict[str, Any], creds: dict[str, str]) -> P.Provider:
        extra = dict(cfg.get("extra") or {})
        if cfg["provider"] == "ollama":
            extra.update(self._ollama_extra())
        return P.build(cfg["provider"], cfg["endpoint"], creds, extra, float(cfg["timeout_s"]), self.transport)

    @property
    def fast(self) -> str:
        return self.cfg["fast_model"]

    @property
    def precise(self) -> str:
        return self.cfg["precise_model"]

    @property
    def models(self) -> list[str]:
        return list(dict.fromkeys([self.precise, self.fast]))

    @property
    def temperature(self) -> float:
        return round(float(self.cfg["temperature"]), 3)

    @property
    def max_tokens(self) -> int:
        return int(self.cfg["max_tokens"])

    @property
    def external(self) -> bool:
        return bool(self.cfg["external"])

    def public(self, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = cfg or self.cfg
        try:
            configured = sorted(self.vault.open(cfg.get("credentials_enc")).keys())
        except Exception:
            configured = ["(no legibles)"]
        iso = lambda v: v.isoformat().replace("+00:00", "Z") if hasattr(v, "isoformat") else v  # noqa: E731
        return {"id": cfg.get("id"), "provider": cfg["provider"], "provider_label": P.PROVIDERS[cfg["provider"]]["label"],
                "endpoint": cfg["endpoint"], "fast_model": cfg["fast_model"], "precise_model": cfg["precise_model"],
                "temperature": round(float(cfg["temperature"]), 3), "max_tokens": int(cfg["max_tokens"]),
                "timeout_s": round(float(cfg["timeout_s"]), 1),
                "extra": dict(cfg.get("extra") or {}), "credentials_configured": configured, "external": bool(cfg["external"]),
                "external_confirmed_by": cfg.get("external_confirmed_by"), "external_confirmed_at": iso(cfg.get("external_confirmed_at")),
                "status": cfg["status"], "created_by": cfg.get("created_by"), "created_at": iso(cfg.get("created_at")),
                "test_result": cfg.get("test_result") or {}}

    @staticmethod
    def _row(r: Any) -> dict[str, Any]:
        d = dict(r)
        for k in ("extra", "test_result"):
            if isinstance(d.get(k), str):
                d[k] = json.loads(d[k])
        return d

    # ------------------------------------------------------------------ load
    async def load(self) -> None:
        """Load the active version (creating the Ollama bootstrap row the first time)."""
        async with self.db.tx() as conn:
            r = await conn.fetchrow("SELECT * FROM llm_configs WHERE status = 'active'")
            if r is None:
                b = bootstrap(self.s)
                r = await conn.fetchrow(
                    "INSERT INTO llm_configs (created_by, provider, endpoint, fast_model, precise_model, temperature, max_tokens, "
                    "timeout_s, extra, status, test_result) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'{}','active','{}') RETURNING *",
                    b["created_by"], b["provider"], b["endpoint"], b["fast_model"], b["precise_model"], b["temperature"],
                    b["max_tokens"], b["timeout_s"])
                await conn.execute("INSERT INTO llm_config_events (actor, action, outcome, config_id, detail) VALUES ($1,$2,$3,$4,$5)",
                                   "sistema", "llm.config.bootstrap", "ok", r["id"], json.dumps({"provider": "ollama"}))
        cfg = self._row(r)
        try:
            creds = self.vault.open(cfg.get("credentials_enc"))
            provider = self._build(cfg, creds)
        except Exception:
            log.exception("active LLM configuration %s cannot be built; local Ollama stays in use", cfg["id"])
            return
        old, self.provider, self.cfg, self.loaded = self.provider, provider, cfg, True
        if old is not provider:
            await old.aclose()

    # ------------------------------------------------------------------ candidates
    async def _stored_credentials(self, provider: str) -> dict[str, str]:
        if not P.PROVIDERS[provider]["credentials"]:
            return {}
        if self.cfg["provider"] == provider and self.cfg.get("credentials_enc"):
            return self.vault.open(self.cfg["credentials_enc"])
        async with self.db.acquire() as conn:
            enc = await conn.fetchval("SELECT credentials_enc FROM llm_configs WHERE provider = $1 AND credentials_enc IS NOT NULL "
                                      "AND status IN ('active', 'superseded', 'rolled_back') ORDER BY id DESC LIMIT 1", provider)
        return self.vault.open(enc)

    async def _candidate(self, body: LlmConfigIn) -> tuple[dict[str, Any], dict[str, str]]:
        try:
            endpoint = P.endpoint_for(body.provider, body.endpoint, body.extra)
            if body.provider == "azure_openai" and not body.endpoint:
                raise P.PolicyError("Indica el endpoint de tu recurso de Azure OpenAI (https://<recurso>.openai.azure.com).")
            if body.provider == "openai_compatible" and not body.endpoint:
                raise P.PolicyError("Indica el endpoint compatible con OpenAI (por ejemplo, https://servidor/v1).")
            external = await asyncio.to_thread(P.check_endpoint, body.provider, endpoint, self.resolve)
        except P.PolicyError as exc:
            raise LlmError(422, "invalid_endpoint", str(exc)) from exc
        creds = {**(await self._stored_credentials(body.provider)), **body.credentials}
        cfg = {"provider": body.provider, "endpoint": endpoint, "fast_model": body.fast_model, "precise_model": body.precise_model,
               "temperature": body.temperature, "max_tokens": body.max_tokens, "timeout_s": body.timeout_s, "extra": body.extra,
               "external": external}
        return cfg, creds

    async def _probe(self, cfg: dict[str, Any], creds: dict[str, str]) -> dict[str, Any]:
        """REAL inference with each model; nothing is simulated."""
        missing = P.missing_credentials(cfg["provider"], creds)
        if missing:
            return {"status": "pending_validation", "message": "Faltan credenciales (" + ", ".join(missing) +
                    "): pendiente de validación. No se ha realizado ninguna llamada.", "models": [], "tested_at": _now()}
        prov = self._build(cfg, creds)
        results = []
        try:
            listed = None
            if cfg["provider"] == "ollama":
                listed = await prov.models()
            for model in dict.fromkeys([cfg["precise_model"], cfg["fast_model"]]):
                role = "precise" if model == cfg["precise_model"] else "fast"
                if listed is not None and model not in listed:
                    results.append({"model": model, "role": role, "ok": False, "error": "el modelo no está disponible en el servidor local"})
                    continue
                t0 = time.monotonic()
                first, text = None, ""
                try:
                    async for piece in prov.chat(model, TEST_MESSAGES, 16, 0.0):
                        if first is None:
                            first = time.monotonic()
                        text += piece
                        if len(text) > 200:
                            break
                    total = time.monotonic() - t0
                    ok = bool(text.strip())
                    results.append({"model": model, "role": role, "ok": ok, "latency_ms": int(total * 1000),
                                    "first_token_ms": int(((first or time.monotonic()) - t0) * 1000), "sample": text.strip()[:60],
                                    **({} if ok else {"error": "respuesta vacía"})})
                except UpstreamUnavailable as exc:
                    results.append({"model": model, "role": role, "ok": False, "latency_ms": int((time.monotonic() - t0) * 1000),
                                    "error": (exc.detail or "sin respuesta")[:200]})
        finally:
            await prov.aclose()
        ok = all(r["ok"] for r in results)
        return {"status": "ok" if ok else "error", "models": results, "tested_at": _now(),
                "message": "Conexión verificada con inferencia real." if ok else "La prueba de conexión ha fallado."}

    # ------------------------------------------------------------------ public operations
    async def test(self, body: LlmConfigIn, actor: str, cid: str) -> dict[str, Any]:
        cfg, creds = await self._candidate(body)
        result = await self._probe(cfg, creds)
        result["external"] = cfg["external"]
        await self._event(actor, "llm.config.test", result["status"], None, _audit_detail(cfg, result), cid)
        return result

    async def list_models(self, body: LlmConfigIn) -> dict[str, Any]:
        cfg, creds = await self._candidate(body)
        if not P.PROVIDERS[cfg["provider"]]["list"]:
            return {"listable": False, "models": [], "message": "Este proveedor no permite listar modelos: escribe el nombre del despliegue."}
        missing = P.missing_credentials(cfg["provider"], creds)
        if missing:
            return {"listable": True, "models": [], "status": "pending_validation",
                    "message": "Faltan credenciales: pendiente de validación."}
        prov = self._build(cfg, creds)
        try:
            models = await prov.models()
        except UpstreamUnavailable as exc:
            return {"listable": True, "models": [], "status": "error", "message": f"El proveedor no responde: {exc.detail}"[:240]}
        finally:
            await prov.aclose()
        return {"listable": True, "models": models or [], "status": "ok"}

    async def activate(self, body: LlmConfigIn, actor: str, confirm_external: bool, cid: str) -> dict[str, Any]:
        async with self._lock:
            cfg, creds = await self._candidate(body)
            if cfg["external"] and not confirm_external:
                raise LlmError(409, "external_confirmation_required",
                               "Este proveedor es externo: el contenido de los documentos se enviará fuera de la plataforma. "
                               "Confirma explícitamente antes de activarlo.")
            result = await self._probe(cfg, creds)
            enc = self.vault.seal(creds) if creds else None
            if result["status"] != "ok":
                async with self.db.tx() as conn:
                    rid = await conn.fetchval(
                        "INSERT INTO llm_configs (created_by, provider, endpoint, fast_model, precise_model, temperature, max_tokens, "
                        "timeout_s, extra, credentials_enc, external, status, test_result) "
                        "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,'failed',$12) RETURNING id",
                        actor, cfg["provider"], cfg["endpoint"], cfg["fast_model"], cfg["precise_model"], cfg["temperature"],
                        cfg["max_tokens"], cfg["timeout_s"], json.dumps(cfg["extra"]), enc, cfg["external"], json.dumps(result))
                await self._event(actor, "llm.config.activate", "error" if result["status"] == "error" else "pending_validation",
                                  rid, _audit_detail(cfg, result), cid)
                return {"activated": False, "result": result, "active": self.public(),
                        "message": "No se ha activado: " + result["message"] + " Se mantiene la configuración anterior."}
            new_provider = self._build(cfg, creds)
            async with self.db.tx() as conn:
                prev_id = await conn.fetchval("UPDATE llm_configs SET status = 'superseded' WHERE status = 'active' RETURNING id")
                r = await conn.fetchrow(
                    "INSERT INTO llm_configs (created_by, provider, endpoint, fast_model, precise_model, temperature, max_tokens, "
                    "timeout_s, extra, credentials_enc, external, external_confirmed_by, external_confirmed_at, status, test_result) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,CASE WHEN $11 THEN now() END,'active',$13) RETURNING *",
                    actor, cfg["provider"], cfg["endpoint"], cfg["fast_model"], cfg["precise_model"], cfg["temperature"],
                    cfg["max_tokens"], cfg["timeout_s"], json.dumps(cfg["extra"]), enc, cfg["external"],
                    actor if cfg["external"] else None, json.dumps(result))
            old = self.provider
            self.provider, self.cfg = new_provider, self._row(r)  # hot swap: no restart; in-flight answers finish on the old one
            asyncio.get_running_loop().call_later(float(old.client.timeout.read or 900) + 30, lambda: asyncio.ensure_future(old.aclose()))
            await self._event(actor, "llm.config.activate", "ok", r["id"], {**_audit_detail(cfg, result), "previous_id": prev_id}, cid)
            return {"activated": True, "result": result, "active": self.public(), "message": "Configuración activada sin reiniciar."}

    async def rollback(self, actor: str, cid: str) -> dict[str, Any]:
        async with self._lock:
            async with self.db.acquire() as conn:
                prev = await conn.fetchrow("SELECT * FROM llm_configs WHERE status = 'superseded' ORDER BY id DESC LIMIT 1")
            if prev is None:
                raise LlmError(409, "no_previous", "No hay una configuración anterior que restaurar.")
            cfg = self._row(prev)
            creds = self.vault.open(cfg.get("credentials_enc"))
            result = await self._probe(cfg, creds)
            if result["status"] != "ok":
                await self._event(actor, "llm.config.rollback", "error", cfg["id"], _audit_detail(cfg, result), cid)
                return {"restored": False, "result": result, "active": self.public(),
                        "message": "La configuración anterior no responde; se mantiene la actual."}
            new_provider = self._build(cfg, creds)
            async with self.db.tx() as conn:
                cur = await conn.fetchval("UPDATE llm_configs SET status = 'rolled_back' WHERE status = 'active' RETURNING id")
                r = await conn.fetchrow("UPDATE llm_configs SET status = 'active', test_result = $2 WHERE id = $1 RETURNING *",
                                        cfg["id"], json.dumps(result))
            old = self.provider
            self.provider, self.cfg = new_provider, self._row(r)
            asyncio.get_running_loop().call_later(float(old.client.timeout.read or 900) + 30, lambda: asyncio.ensure_future(old.aclose()))
            await self._event(actor, "llm.config.rollback", "ok", cfg["id"], {**_audit_detail(cfg, result), "replaced_id": cur}, cid)
            return {"restored": True, "result": result, "active": self.public(), "message": "Configuración anterior restaurada."}

    async def history(self, limit: int = 20) -> dict[str, Any]:
        async with self.db.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM llm_configs ORDER BY id DESC LIMIT $1", limit)
            events = await conn.fetch("SELECT * FROM llm_config_events ORDER BY seq DESC LIMIT $1", limit * 3)
        return {"configs": [self.public(self._row(r)) for r in rows],
                "events": [{"seq": e["seq"], "at": e["at"].isoformat().replace("+00:00", "Z"), "actor": e["actor"], "action": e["action"],
                            "outcome": e["outcome"], "config_id": e["config_id"],
                            "detail": json.loads(e["detail"]) if isinstance(e["detail"], str) else e["detail"]} for e in events]}

    # ------------------------------------------------------------------ audit
    async def _event(self, actor: str, action: str, outcome: str, config_id: int | None, detail: dict, cid: str) -> None:
        try:
            async with self.db.acquire() as conn:
                await conn.execute("INSERT INTO llm_config_events (actor, action, outcome, config_id, detail) VALUES ($1,$2,$3,$4,$5)",
                                   actor, action, outcome, config_id, json.dumps(detail))
        except Exception:
            log.exception("cannot record LLM configuration event")
        if self.s.iam_url and self.s.service_token:
            try:
                async with httpx.AsyncClient(timeout=5, trust_env=False, transport=self.transport) as c:
                    await c.post(f"{self.s.iam_url}/api/v1/audit", headers={"Authorization": f"Bearer {self.s.service_token.get_secret_value()}",
                                                                          "X-Correlation-ID": cid},
                                 json={"actor": actor, "action": action, "outcome": "ok" if outcome == "ok" else
                                       ("denied" if outcome == "denied" else "error"),
                                       "target": f"llm:{detail.get('provider')}", "detail": detail})
            except httpx.HTTPError:
                log.warning("M14 audit unavailable for %s", action)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _audit_detail(cfg: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Never contains credentials or document content."""
    return {"provider": cfg["provider"], "endpoint": cfg["endpoint"], "fast_model": cfg["fast_model"],
            "precise_model": cfg["precise_model"], "external": cfg["external"], "status": result.get("status"),
            "latency_ms": {m["model"]: m.get("latency_ms") for m in result.get("models", [])}}
