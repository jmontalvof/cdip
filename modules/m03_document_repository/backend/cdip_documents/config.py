"""M03 configuration (CDIP_M03_* environment variables). Fail-closed validation.

All storage limits are configurable (retention, maximum document size, quota, free-space floor); the write
policy is not (see policy.py). CR-0009 (ADR-028): there is no fixed maximum document size (0 = no fixed limit); the
values below are only the INITIAL storage settings, which an administrator then edits at runtime (storage_settings
table, from M01).
"""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Literal, Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from . import GiB, MiB

ENV_PREFIX = "CDIP_M03_"
MODULE_DIR = Path(__file__).resolve().parents[2]
_SECRET_FILES = {"registration_token_file": "registration_token", "db_password_file": "db_password",
                 "service_token_file": "service_token"}


class ConfigError(ValueError):
    pass


def _cdip_host(host: str) -> bool:
    return host.startswith("cdip-") or host in ("127.0.0.1", "localhost")


class DocumentsSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    environment: Literal["dev", "test", "prod"] = "dev"
    bind_host: str = "127.0.0.1"
    allow_non_loopback_bind: bool = False
    port: int = Field(default=8000, ge=1024, le=65535)
    # ---- M00 integration
    core_url: str = "http://127.0.0.1:17000"
    core_timeout_s: float = Field(default=2.0, gt=0, le=10)
    self_register: bool = False
    registration_interval_s: float = Field(default=30.0, ge=1, le=3600)
    core_poll_interval_s: float = Field(default=10.0, ge=0, le=300)
    public_base_url: str = "http://cdip-m03:8000"
    registration_token: SecretStr | None = None
    # ---- identity (M14, CR-0007): writes require a user authenticated by M14; without it they stay blocked
    iam_url: str | None = None
    service_token: SecretStr | None = None
    iam_timeout_s: float = Field(default=3.0, gt=0, le=10)
    iam_cache_ttl_s: float = Field(default=15.0, ge=0, le=120)
    # ---- own PostgreSQL (cdip-m03-db, schema cdip_m03)
    db_host: str = "127.0.0.1"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = Field(default="cdip_m03", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    db_user: str = Field(default="cdip_m03_app", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    db_password: SecretStr | None = None
    db_connect_timeout_s: float = Field(default=3.0, gt=0, le=30)
    db_command_timeout_s: float = Field(default=10.0, gt=0, le=120)
    db_pool_max: int = Field(default=5, ge=1, le=20)
    db_retry_interval_s: float = Field(default=5.0, gt=0, le=300)
    # ---- own content-addressed volume
    blob_root: Path = Path("/var/lib/cdip-m03/blobs")
    # ---- initial storage settings (CR-0009: no fixed size limit; quotas, free space and resources bound uploads)
    max_document_bytes: int = Field(default=0, ge=0)          # 0 = no fixed limit per file
    storage_quota_bytes: int = Field(default=20 * GiB, ge=1 * MiB)
    user_quota_bytes: int = Field(default=0, ge=0)            # 0 = no per-user quota (the global quota applies)
    min_free_bytes: int = Field(default=10 * GiB, ge=0)
    upload_chunk_bytes: int = Field(default=8 * MiB, ge=256 * 1024, le=64 * MiB)
    upload_session_ttl_h: float = Field(default=24.0, gt=0, le=720)
    max_parallel_uploads: int = Field(default=4, ge=1, le=32)
    zip_max_ratio: float = Field(default=200.0, ge=10, le=10000)
    zip_max_entries: int = Field(default=100000, ge=100, le=10000000)
    retention_days: float = Field(default=30.0, gt=0, le=3650)
    # ---- background tasks (0 disables)
    purge_interval_s: float = Field(default=3600.0, ge=0)
    verify_interval_s: float = Field(default=86400.0, ge=0)
    verify_rate_mib_s: float = Field(default=20.0, gt=0, le=1024)
    reconcile_interval_s: float = Field(default=900.0, ge=0)
    reconcile_grace_s: float = Field(default=300.0, ge=0)
    # ---- PDF validation sandbox (subprocess limits)
    pdf_check_timeout_s: float = Field(default=20.0, gt=0, le=300)
    pdf_check_memory_mib: int = Field(default=192, ge=96, le=4096)
    pdf_check_cpu_s: int = Field(default=15, ge=1, le=300)
    # At most this many validation subprocesses run at once (others wait their turn; the timeout starts when they run)
    pdf_check_concurrency: int = Field(default=2, ge=1, le=16)
    # Large files get proportionally more time: timeout and CPU grow by this many seconds per MiB
    check_seconds_per_mib: float = Field(default=0.1, ge=0, le=10)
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

    @field_validator("iam_url")
    @classmethod
    def _iam_url(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        parts = urlsplit(v)
        if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.path not in ("", "/") \
                or not _cdip_host(parts.hostname or ""):
            raise ValueError(f"iam_url must be a CDIP service or loopback URL: {v!r}")
        return v.rstrip("/")

    @field_validator("core_url", "public_base_url")
    @classmethod
    def _cdip_url(cls, v: str) -> str:
        """SSRF guard: M03 may only talk to CDIP services or loopback."""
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

    @model_validator(mode="after")
    def _policy(self) -> "DocumentsSettings":
        if not ipaddress.ip_address(self.bind_host).is_loopback and not self.allow_non_loopback_bind:
            raise ValueError("non-loopback bind_host requires allow_non_loopback_bind=true (container only)")
        if self.self_register and self.registration_token is None:
            raise ValueError("self_register requires a registration token (CDIP_M03_REGISTRATION_TOKEN_FILE)")
        if self.iam_url and (self.service_token is None or len(self.service_token.get_secret_value()) < 32):
            raise ValueError("iam_url requires a service token of at least 32 characters (CDIP_M03_SERVICE_TOKEN_FILE)")
        if self.max_document_bytes and self.max_document_bytes > self.storage_quota_bytes:
            raise ValueError("max_document_bytes cannot exceed storage_quota_bytes")
        return self

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "DocumentsSettings":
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
