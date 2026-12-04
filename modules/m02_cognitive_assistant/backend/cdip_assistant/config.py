"""M02 configuration (CDIP_M02_* environment variables). Fail-closed validation."""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Literal, Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

ENV_PREFIX = "CDIP_M02_"
MODULE_DIR = Path(__file__).resolve().parents[2]


class ConfigError(ValueError):
    pass


class AssistantSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    environment: Literal["dev", "test", "prod"] = "dev"
    bind_host: str = "127.0.0.1"
    allow_non_loopback_bind: bool = False
    port: int = Field(default=8000, ge=1024, le=65535)
    core_url: str = "http://127.0.0.1:17000"
    core_timeout_s: float = Field(default=2.0, gt=0, le=10)
    cache_ttl_s: float = Field(default=2.0, ge=0, le=60)
    self_register: bool = False
    registration_interval_s: float = Field(default=30.0, ge=1, le=3600)
    # Background availability refresh: readiness does not depend on end-user traffic. 0 disables it (unit tests).
    core_poll_interval_s: float = Field(default=10.0, ge=0, le=300)
    # Document uploads stay disabled until M14 (IAM) exists: hard-coded policy for this phase, not configurable.
    public_base_url: str = "http://cdip-m02:8000"
    registration_token: SecretStr | None = None
    static_dir: Path = MODULE_DIR / "frontend" / "dist"
    module_dir: Path = MODULE_DIR
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @field_validator("bind_host")
    @classmethod
    def _ip(cls, v: str) -> str:
        ipaddress.ip_address(v)
        return v

    @field_validator("core_url", "public_base_url")
    @classmethod
    def _cdip_url(cls, v: str) -> str:
        """SSRF guard: M02 may only talk to CDIP services or loopback."""
        parts = urlsplit(v)
        host = parts.hostname or ""
        if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.path not in ("", "/"):
            raise ValueError(f"invalid service URL {v!r}")
        if not (host.startswith("cdip-") or host in ("127.0.0.1", "localhost")):
            raise ValueError(f"URL host must be a CDIP service or loopback: {host!r}")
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
    def _policy(self) -> "AssistantSettings":
        if not ipaddress.ip_address(self.bind_host).is_loopback and not self.allow_non_loopback_bind:
            raise ValueError("non-loopback bind_host requires allow_non_loopback_bind=true (container only)")
        if self.self_register and self.registration_token is None:
            raise ValueError("self_register requires a registration token (CDIP_M02_REGISTRATION_TOKEN_FILE)")
        return self

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "AssistantSettings":
        env = os.environ if env is None else env
        data: dict[str, object] = {}
        for key, value in env.items():
            if not key.startswith(ENV_PREFIX):
                continue
            field = key[len(ENV_PREFIX):].lower()
            if field == "registration_token_file":
                continue
            if field not in cls.model_fields:
                raise ConfigError(f"unknown configuration variable {key}")
            data[field] = value
        token_file = env.get(ENV_PREFIX + "REGISTRATION_TOKEN_FILE")
        if token_file and "registration_token" not in data:
            data["registration_token"] = Path(token_file).read_text(encoding="utf-8").strip()
        try:
            return cls(**data)
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
