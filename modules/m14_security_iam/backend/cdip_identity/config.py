"""M14 configuration (CDIP_M14_* environment variables). Fail-closed validation."""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Literal, Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

ENV_PREFIX = "CDIP_M14_"
MODULE_DIR = Path(__file__).resolve().parents[2]
_SECRET_FILES = {"registration_token_file": "registration_token", "db_password_file": "db_password",
                 "admin_initial_password_file": "admin_initial_password"}


class ConfigError(ValueError):
    pass


def _cdip_host(host: str) -> bool:
    return host.startswith("cdip-") or host in ("127.0.0.1", "localhost")


class IdentitySettings(BaseModel):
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
    public_base_url: str = "http://cdip-m14:8000"
    registration_token: SecretStr | None = None
    db_host: str = "127.0.0.1"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = Field(default="cdip_m14", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    db_user: str = Field(default="cdip_m14_app", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    db_password: SecretStr | None = None
    db_connect_timeout_s: float = Field(default=3.0, gt=0, le=30)
    db_command_timeout_s: float = Field(default=10.0, gt=0, le=120)
    db_pool_max: int = Field(default=5, ge=1, le=20)
    db_retry_interval_s: float = Field(default=5.0, gt=0, le=300)
    # ---- identity policy (configurable)
    admin_username: str = Field(default="admin", pattern=r"^[a-z][a-z0-9._-]{2,31}$")
    admin_initial_password: SecretStr | None = None
    session_ttl_s: int = Field(default=12 * 3600, ge=300, le=7 * 86400)
    session_idle_s: int = Field(default=2 * 3600, ge=60, le=86400)
    max_failed_logins: int = Field(default=5, ge=3, le=20)
    lockout_s: int = Field(default=900, ge=60, le=86400)
    min_password_length: int = Field(default=10, ge=8, le=128)
    # Directory with one file per module: cdip_service_token_<mNN> (Docker secrets). Service identities.
    service_identities_dir: Path = Path("/run/secrets")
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

    @model_validator(mode="after")
    def _policy(self) -> "IdentitySettings":
        if not ipaddress.ip_address(self.bind_host).is_loopback and not self.allow_non_loopback_bind:
            raise ValueError("non-loopback bind_host requires allow_non_loopback_bind=true (container only)")
        if self.self_register and self.registration_token is None:
            raise ValueError("self_register requires a registration token")
        if self.session_idle_s > self.session_ttl_s:
            raise ValueError("session_idle_s cannot exceed session_ttl_s")
        if self.admin_initial_password is not None and len(self.admin_initial_password.get_secret_value()) < self.min_password_length:
            raise ValueError("admin_initial_password is shorter than min_password_length")
        return self

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "IdentitySettings":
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
