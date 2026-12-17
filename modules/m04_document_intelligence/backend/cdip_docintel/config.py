"""M04 configuration (CDIP_M04_* environment variables). Fail-closed validation."""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Literal, Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

ENV_PREFIX = "CDIP_M04_"
MODULE_DIR = Path(__file__).resolve().parents[2]
_SECRET_FILES = {"registration_token_file": "registration_token", "db_password_file": "db_password",
                 "service_token_file": "service_token"}


class ConfigError(ValueError):
    pass


def _cdip_host(host: str) -> bool:
    return host.startswith("cdip-") or host in ("127.0.0.1", "localhost")


class DocintelSettings(BaseModel):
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
    public_base_url: str = "http://cdip-m04:8000"
    registration_token: SecretStr | None = None
    db_host: str = "127.0.0.1"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = Field(default="cdip_m04", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    db_user: str = Field(default="cdip_m04_app", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    db_password: SecretStr | None = None
    db_connect_timeout_s: float = Field(default=3.0, gt=0, le=30)
    db_command_timeout_s: float = Field(default=10.0, gt=0, le=120)
    db_pool_max: int = Field(default=5, ge=1, le=20)
    db_retry_interval_s: float = Field(default=5.0, gt=0, le=300)
    # ---- identity (M14) and source repository (M03): service identity of M04
    iam_url: str | None = None
    repository_url: str | None = None
    service_token: SecretStr | None = None
    iam_cache_ttl_s: float = Field(default=15.0, ge=0, le=120)
    http_timeout_s: float = Field(default=30.0, gt=0, le=600)
    # ---- processing (bounded for the shared host)
    work_dir: Path = Path("/var/lib/cdip-m04/work")
    event_poll_interval_s: float = Field(default=3.0, ge=0, le=300)
    job_poll_interval_s: float = Field(default=2.0, gt=0, le=60)
    job_concurrency: int = Field(default=1, ge=1, le=4)
    max_attempts: int = Field(default=3, ge=1, le=10)
    retry_backoff_s: float = Field(default=20.0, ge=0, le=3600)
    max_pages: int = Field(default=0, ge=0)          # CR-0009: 0 = no fixed limit (bounded by time and memory)
    min_text_chars: int = Field(default=25, ge=0, le=1000)
    ocr_enabled: bool = True
    ocr_lang: str = Field(default="spa+eng", pattern=r"^[a-z]{3}(\+[a-z]{3})*$")
    ocr_dpi: int = Field(default=200, ge=72, le=400)
    ocr_page_timeout_s: float = Field(default=120.0, gt=0, le=1800)
    worker_memory_mib: int = Field(default=1536, ge=256, le=8192)
    worker_timeout_s: float = Field(default=3600.0, gt=0, le=86400)
    worker_seconds_per_mib: float = Field(default=20.0, ge=0, le=600)   # extra time for large files (OCR is slow)
    data_dir: Path = Path("/var/lib/cdip-m04/data")   # Parquet datasets (derived data, own volume)
    min_free_bytes: int = Field(default=2 * 1024 * 1024 * 1024, ge=0)   # free space kept on the work volume
    query_timeout_s: float = Field(default=30.0, gt=0, le=600)
    query_memory_mib: int = Field(default=256, ge=64, le=4096)
    chunk_chars: int = Field(default=900, ge=200, le=4000)
    chunk_overlap: int = Field(default=150, ge=0, le=1000)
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

    @field_validator("iam_url", "repository_url")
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
    def _policy(self) -> "DocintelSettings":
        if not ipaddress.ip_address(self.bind_host).is_loopback and not self.allow_non_loopback_bind:
            raise ValueError("non-loopback bind_host requires allow_non_loopback_bind=true (container only)")
        if self.self_register and self.registration_token is None:
            raise ValueError("self_register requires a registration token")
        if (self.iam_url or self.repository_url) and (self.service_token is None or len(self.service_token.get_secret_value()) < 32):
            raise ValueError("iam_url/repository_url require a service token of at least 32 characters")
        if self.chunk_overlap >= self.chunk_chars:
            raise ValueError("chunk_overlap must be smaller than chunk_chars")
        return self

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "DocintelSettings":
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
