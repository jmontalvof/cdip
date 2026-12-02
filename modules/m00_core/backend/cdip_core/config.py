"""Minimal central configuration for M00.

Configuration is read only from ``CDIP_CORE_*`` environment variables. Secrets are
held in ``SecretStr`` and never rendered. Validation is deterministic and fails closed.
"""

from __future__ import annotations

import ipaddress
import os
import re
from pathlib import Path
from typing import Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

ENV_PREFIX = "CDIP_CORE_"
RESOURCE_PREFIX = "cdip-"
# Prefixes of resources that belong to other platforms on the same host.
FOREIGN_PREFIXES: tuple[str, ...] = ("aris", "cdr", "cop", "ccd", "langfuse", "jenkins", "open-webui", "mcp-", "langserver")
CDIP_PORT_RANGE = range(17000, 17100)
WEAK_SECRETS = frozenset({"changeme", "change-me", "secret", "password", "admin", "token", "test", "default", "cdip"})
_HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")

_DEFAULT_ROOT = Path(__file__).resolve().parents[3]  # .../modules


class ConfigError(ValueError):
    """Raised when configuration is unsafe or invalid."""


def assert_owned_resource_name(name: str) -> str:
    """Return ``name`` if it is a CDIP-owned resource name, otherwise raise.

    Used for containers, networks, volumes, buckets and service hosts.
    """
    if not isinstance(name, str) or not name.startswith(RESOURCE_PREFIX):
        raise ConfigError(f"resource name must start with '{RESOURCE_PREFIX}': {name!r}")
    lowered = name.lower()
    for foreign in FOREIGN_PREFIXES:
        if lowered.startswith(foreign):
            raise ConfigError(f"resource name collides with a foreign platform prefix: {name!r}")
    if not _HOST_RE.match(name):
        raise ConfigError(f"invalid resource name: {name!r}")
    return name


class CoreSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    environment: Literal["dev", "test", "prod"] = "dev"
    bind_host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1024, le=65535)
    allow_non_loopback_bind: bool = False
    modules_dir: Path = _DEFAULT_ROOT
    catalog_file: Path = _DEFAULT_ROOT / "m00_core" / "config" / "module_catalog.yaml"
    core_dir: Path = _DEFAULT_ROOT / "m00_core"
    probe_timeout_s: float = Field(default=2.0, gt=0, le=30)
    health_cache_ttl_s: float = Field(default=2.0, ge=0, le=300)
    breaker_failure_threshold: int = Field(default=3, ge=1, le=100)
    breaker_reset_s: float = Field(default=30.0, gt=0, le=3600)
    registration_token: SecretStr | None = None
    probe_allowed_hosts: tuple[str, ...] = ()
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    max_manifest_bytes: int = Field(default=65536, ge=1024, le=1048576)

    @field_validator("bind_host")
    @classmethod
    def _valid_host(cls, v: str) -> str:
        try:
            ipaddress.ip_address(v)
        except ValueError as exc:
            raise ValueError(f"bind_host must be an IP address, got {v!r}") from exc
        return v

    @field_validator("registration_token")
    @classmethod
    def _strong_token(cls, v: SecretStr | None) -> SecretStr | None:
        if v is None:
            return None
        raw = v.get_secret_value()
        if raw == "":
            return None
        if raw.strip().lower() in WEAK_SECRETS or len(raw) < 32:
            raise ValueError("registration_token must be at least 32 characters and not a well-known value")
        if len(set(raw)) < 10:
            raise ValueError("registration_token has too little entropy")
        return v

    @field_validator("probe_allowed_hosts")
    @classmethod
    def _owned_hosts(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        for host in v:
            if host in ("127.0.0.1", "localhost"):
                continue
            assert_owned_resource_name(host)
        return v

    @model_validator(mode="after")
    def _bind_policy(self) -> "CoreSettings":
        if not ipaddress.ip_address(self.bind_host).is_loopback and not self.allow_non_loopback_bind:
            raise ValueError("non-loopback bind_host requires allow_non_loopback_bind=true (container only)")
        return self

    @property
    def registration_enabled(self) -> bool:
        return self.registration_token is not None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "CoreSettings":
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
            if field == "probe_allowed_hosts":
                data[field] = tuple(h.strip() for h in value.split(",") if h.strip())
            else:
                data[field] = value
        token_file = env.get(ENV_PREFIX + "REGISTRATION_TOKEN_FILE")
        if token_file and "registration_token" not in data:
            data["registration_token"] = Path(token_file).read_text(encoding="utf-8").strip()
        try:
            return cls(**data)
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc

    def safe_dump(self) -> dict[str, object]:
        """Configuration view safe for logs/API: secrets are never included."""
        out = self.model_dump(exclude={"registration_token"})
        out["registration_enabled"] = self.registration_enabled
        return {k: (str(v) if isinstance(v, Path) else v) for k, v in out.items()}
