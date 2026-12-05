"""M07 configuration (CDIP_M07_* environment variables). Fail-closed validation."""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Literal, Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

ENV_PREFIX = "CDIP_M07_"
MODULE_DIR = Path(__file__).resolve().parents[2]
_SECRET_FILES = {"registration_token_file": "registration_token", "db_password_file": "db_password", "llm_key_file": "llm_key",
                 "service_token_file": "service_token"}


class ConfigError(ValueError):
    pass


def _cdip_host(host: str) -> bool:
    return host.startswith("cdip-") or host in ("127.0.0.1", "localhost")


class RagSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    environment: Literal["dev", "test", "prod"] = "dev"
    bind_host: str = "127.0.0.1"
    allow_non_loopback_bind: bool = False
    port: int = Field(default=8000, ge=1024, le=65535)
    core_url: str = "http://127.0.0.1:17000"
    core_timeout_s: float = Field(default=2.0, gt=0, le=10)
    self_register: bool = False
    registration_interval_s: float = Field(default=30.0, ge=1, le=3600)
    core_poll_interval_s: float = Field(default=10.0, ge=0, le=300)
    public_base_url: str = "http://cdip-m07:8000"
    registration_token: SecretStr | None = None
    db_host: str = "127.0.0.1"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = Field(default="cdip_m07", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    db_user: str = Field(default="cdip_m07_app", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    db_password: SecretStr | None = None
    db_connect_timeout_s: float = Field(default=3.0, gt=0, le=30)
    db_command_timeout_s: float = Field(default=10.0, gt=0, le=120)
    db_pool_max: int = Field(default=5, ge=1, le=20)
    db_retry_interval_s: float = Field(default=5.0, gt=0, le=300)
    # ---- identity (M14), document sources (M03 metadata, M04 text, M05 search) and local runtime (cdip-ollama, ADR-023)
    iam_url: str | None = None
    repository_url: str | None = None
    service_token: SecretStr | None = None
    iam_cache_ttl_s: float = Field(default=15.0, ge=0, le=120)
    http_timeout_s: float = Field(default=30.0, gt=0, le=600)
    docintel_url: str | None = None
    vectors_url: str | None = None
    ollama_url: str | None = None
    # Key that encrypts LLM provider credentials at rest (Docker secret; ≥ 32 chars). Without it only providers without
    # credentials (local Ollama, internal OpenAI-compatible servers) can be activated.
    llm_key: SecretStr | None = None
    # ---- generation (local models only; CPU-bound, bounded for the shared host)
    default_model: str = Field(default="qwen2.5:7b", pattern=r"^[a-z0-9][a-z0-9._:-]{0,63}$")
    allowed_models: str = Field(default="qwen2.5:7b,qwen2.5:1.5b", pattern=r"^[a-z0-9][a-z0-9._:-]{0,63}(,[a-z0-9][a-z0-9._:-]{0,63})*$")
    llm_threads: int = Field(default=8, ge=1, le=16)
    llm_ctx: int = Field(default=8192, ge=2048, le=32768)
    llm_timeout_s: float = Field(default=900.0, gt=0, le=3600)
    max_answer_tokens: int = Field(default=700, ge=64, le=4096)
    temperature: float = Field(default=0.1, ge=0, le=1)
    max_concurrent_generations: int = Field(default=2, ge=1, le=4)
    # ---- retrieval and grounding
    top_k: int = Field(default=6, ge=1, le=20)
    context_chars: int = Field(default=6000, ge=1000, le=40000)
    min_semantic_score: float = Field(default=0.45, ge=0, le=1)
    history_turns: int = Field(default=4, ge=0, le=20)
    probe_interval_s: float = Field(default=15.0, ge=0, le=300)
    module_dir: Path = MODULE_DIR
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @field_validator("bind_host")
    @classmethod
    def _ip(cls, v: str) -> str:
        ipaddress.ip_address(v)
        return v

    @field_validator("db_host")
    @classmethod
    def _db_host(cls, v: str) -> str:
        if not _cdip_host(v):
            raise ValueError(f"db_host must be a CDIP service or loopback: {v!r}")
        return v

    @field_validator("core_url", "public_base_url")
    @classmethod
    def _cdip_url(cls, v: str) -> str:
        parts = urlsplit(v)
        if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.path not in ("", "/"):
            raise ValueError(f"invalid service URL {v!r}")
        if not _cdip_host(parts.hostname or ""):
            raise ValueError(f"URL host must be a CDIP service or loopback: {parts.hostname!r}")
        return v.rstrip("/")

    @field_validator("registration_token")
    @classmethod
    def _token(cls, v: SecretStr | None) -> SecretStr | None:
        if v is None or v.get_secret_value() == "":
            return None
        if len(v.get_secret_value()) < 32:
            raise ValueError("registration_token must be at least 32 characters")
        return v

    @field_validator("iam_url", "repository_url", "docintel_url", "vectors_url", "ollama_url")
    @classmethod
    def _service_url(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        parts = urlsplit(v)
        if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.path not in ("", "/") \
                or not _cdip_host(parts.hostname or ""):
            raise ValueError(f"service URL must be a CDIP service or loopback: {v!r}")
        return v.rstrip("/")

    @field_validator("llm_key")
    @classmethod
    def _llm_key(cls, v: SecretStr | None) -> SecretStr | None:
        if v is None or v.get_secret_value() == "":
            return None
        if len(v.get_secret_value()) < 32:
            raise ValueError("llm_key must be at least 32 characters")
        return v

    @model_validator(mode="after")
    def _policy(self) -> "RagSettings":
        if not ipaddress.ip_address(self.bind_host).is_loopback and not self.allow_non_loopback_bind:
            raise ValueError("non-loopback bind_host requires allow_non_loopback_bind=true (container only)")
        if self.self_register and self.registration_token is None:
            raise ValueError("self_register requires a registration token")
        if (self.iam_url or self.repository_url or self.docintel_url or self.vectors_url) and \
                (self.service_token is None or len(self.service_token.get_secret_value()) < 32):
            raise ValueError("module URLs require a service token of at least 32 characters")
        if self.default_model not in self.models:
            raise ValueError("default_model must be one of allowed_models")
        return self

    @property
    def models(self) -> list[str]:
        return self.allowed_models.split(",")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "RagSettings":
        env = os.environ if env is None else env
        data: dict[str, object] = {}
        files: dict[str, str] = {}
        for key, value in env.items():
            if not key.startswith(ENV_PREFIX):
                continue
            field = key[len(ENV_PREFIX):].lower()
            if field in _SECRET_FILES:
                files[_SECRET_FILES[field]] = value
                continue
            if field not in cls.model_fields:
                raise ConfigError(f"unknown configuration variable {key}")
            data[field] = value
        for field, path in files.items():
            if field not in data:
                data[field] = Path(path).read_text(encoding="utf-8").strip()
        try:
            return cls(**data)
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
