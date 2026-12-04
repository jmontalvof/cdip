"""M05 configuration (CDIP_M05_* environment variables). Fail-closed validation."""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Literal, Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

ENV_PREFIX = "CDIP_M05_"
MODULE_DIR = Path(__file__).resolve().parents[2]
_SECRET_FILES = {"registration_token_file": "registration_token", "db_password_file": "db_password",
                 "service_token_file": "service_token"}


class ConfigError(ValueError):
    pass


def _cdip_host(host: str) -> bool:
    return host.startswith("cdip-") or host in ("127.0.0.1", "localhost")


class VectorSettings(BaseModel):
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
    public_base_url: str = "http://cdip-m05:8000"
    registration_token: SecretStr | None = None
    db_host: str = "127.0.0.1"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = Field(default="cdip_m05", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    db_user: str = Field(default="cdip_m05_app", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    db_password: SecretStr | None = None
    db_connect_timeout_s: float = Field(default=3.0, gt=0, le=30)
    db_command_timeout_s: float = Field(default=10.0, gt=0, le=120)
    db_pool_max: int = Field(default=5, ge=1, le=20)
    db_retry_interval_s: float = Field(default=5.0, gt=0, le=300)
    # ---- identity (M14), sources (M03 lifecycle, M04 chunks) and local inference runtime (cdip-ollama, ADR-023)
    iam_url: str | None = None
    repository_url: str | None = None
    service_token: SecretStr | None = None
    iam_cache_ttl_s: float = Field(default=15.0, ge=0, le=120)
    http_timeout_s: float = Field(default=30.0, gt=0, le=600)
    docintel_url: str | None = None
    ollama_url: str | None = None
    # ---- indexing (bounded for the shared host)
    embed_model: str = Field(default="bge-m3", pattern=r"^[a-z0-9][a-z0-9._:-]{0,63}$")
    embed_dim: int = Field(default=1024, ge=64, le=4096)
    embed_batch: int = Field(default=16, ge=1, le=64)
    embed_threads: int = Field(default=4, ge=1, le=16)
    embed_timeout_s: float = Field(default=300.0, gt=0, le=3600)
    event_poll_interval_s: float = Field(default=3.0, ge=0, le=300)
    job_poll_interval_s: float = Field(default=2.0, gt=0, le=60)
    max_attempts: int = Field(default=4, ge=1, le=10)
    retry_backoff_s: float = Field(default=20.0, ge=0, le=3600)
    keep_old_versions: bool = False
    # ---- search
    search_max_limit: int = Field(default=50, ge=1, le=200)
    rrf_k: int = Field(default=60, ge=1, le=1000)
    text_search_config: Literal["spanish", "english", "simple"] = "spanish"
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

    @field_validator("iam_url", "repository_url", "docintel_url", "ollama_url")
    @classmethod
    def _service_url(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        parts = urlsplit(v)
        if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.path not in ("", "/") \
                or not _cdip_host(parts.hostname or ""):
            raise ValueError(f"service URL must be a CDIP service or loopback: {v!r}")
        return v.rstrip("/")

    @model_validator(mode="after")
    def _policy(self) -> "VectorSettings":
        if not ipaddress.ip_address(self.bind_host).is_loopback and not self.allow_non_loopback_bind:
            raise ValueError("non-loopback bind_host requires allow_non_loopback_bind=true (container only)")
        if self.self_register and self.registration_token is None:
            raise ValueError("self_register requires a registration token")
        if (self.iam_url or self.repository_url or self.docintel_url) and \
                (self.service_token is None or len(self.service_token.get_secret_value()) < 32):
            raise ValueError("iam_url/repository_url/docintel_url require a service token of at least 32 characters")
        return self

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "VectorSettings":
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
