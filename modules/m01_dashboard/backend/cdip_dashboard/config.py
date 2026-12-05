"""M01 configuration (CDIP_M01_* environment variables). Fail-closed validation."""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Literal, Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

ENV_PREFIX = "CDIP_M01_"
MODULE_DIR = Path(__file__).resolve().parents[2]
REFRESH_MIN_S, REFRESH_MAX_S = 1, 10


_SECRET_FILES = {"registration_token_file": "registration_token", "service_token_file": "service_token"}


def _cdip_host(host: str) -> bool:
    return host.startswith("cdip-") or host in ("127.0.0.1", "localhost")


class ConfigError(ValueError):
    pass


def clamp_refresh(value: float) -> int:
    """Refresh interval is always an integer between 1 and 10 seconds."""
    return int(min(REFRESH_MAX_S, max(REFRESH_MIN_S, round(value))))


class DashboardSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    environment: Literal["dev", "test", "prod"] = "dev"
    bind_host: str = "127.0.0.1"
    allow_non_loopback_bind: bool = False
    port: int = Field(default=8000, ge=1024, le=65535)
    core_url: str = "http://127.0.0.1:17000"
    core_timeout_s: float = Field(default=2.0, gt=0, le=10)
    cache_ttl_s: float = Field(default=1.0, ge=0, le=10)
    refresh_default_s: int = Field(default=5, ge=REFRESH_MIN_S, le=REFRESH_MAX_S)
    self_register: bool = False
    registration_interval_s: float = Field(default=30.0, ge=1, le=3600)
    # Background overview refresh, so /health/ready and the event log follow M00 even with no browser open.
    # 0 disables it (unit tests).
    core_poll_interval_s: float = Field(default=10.0, ge=0, le=300)
    public_base_url: str = "http://cdip-m01:8000"
    # Browser-side URL of the end-user portal (M02), reached through the SSH tunnel. Loopback only until M14 (ADR-017).
    assistant_portal_url: str = "http://localhost:17002"
    registration_token: SecretStr | None = None
    static_dir: Path = MODULE_DIR / "frontend" / "dist"
    module_dir: Path = MODULE_DIR
    resources_from_cgroup: bool = False
    cgroup_dir: Path = Path("/sys/fs/cgroup")
    events_max: int = Field(default=500, ge=10, le=10000)
    # ---- administration (CR-0007, phase H): admin sessions through M14 and REAL metrics from every module's stats API,
    # read with M01's own service identity. Host metrics come from /proc and statvfs (read-only).
    iam_url: str | None = None
    repository_url: str | None = None
    docintel_url: str | None = None
    vectors_url: str | None = None
    rag_url: str | None = None
    service_token: SecretStr | None = None
    http_timeout_s: float = Field(default=4.0, gt=0, le=60)
    metrics_poll_interval_s: float = Field(default=2.0, ge=0, le=60)
    session_cookie: str = Field(default="cdip_admin_session", pattern=r"^[a-z_]{4,32}$")
    cookie_secure: bool = False
    proc_dir: Path = Path("/proc")
    disk_path: Path = Path("/")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @field_validator("bind_host")
    @classmethod
    def _ip(cls, v: str) -> str:
        ipaddress.ip_address(v)
        return v

    @field_validator("core_url", "public_base_url")
    @classmethod
    def _cdip_url(cls, v: str) -> str:
        """SSRF guard: M01 may only talk to CDIP services or loopback."""
        parts = urlsplit(v)
        host = parts.hostname or ""
        if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.path not in ("", "/"):
            raise ValueError(f"invalid service URL {v!r}")
        if not (host.startswith("cdip-") or host in ("127.0.0.1", "localhost")):
            raise ValueError(f"URL host must be a CDIP service or loopback: {host!r}")
        return v.rstrip("/")

    @field_validator("assistant_portal_url")
    @classmethod
    def _portal_url(cls, v: str) -> str:
        """M01 only links to the portal (never proxies it). Loopback hosts only while CDIP is not exposed (M14)."""
        parts = urlsplit(v)
        if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.path not in ("", "/") \
                or parts.query or parts.fragment or (parts.hostname or "") not in ("localhost", "127.0.0.1"):
            raise ValueError(f"assistant_portal_url must be a loopback http(s) origin: {v!r}")
        return v.rstrip("/")

    @field_validator("iam_url", "repository_url", "docintel_url", "vectors_url", "rag_url")
    @classmethod
    def _service_url(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        parts = urlsplit(v)
        if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.path not in ("", "/") \
                or not _cdip_host(parts.hostname or ""):
            raise ValueError(f"service URL must be a CDIP service or loopback: {v!r}")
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
    def _policy(self) -> "DashboardSettings":
        if not ipaddress.ip_address(self.bind_host).is_loopback and not self.allow_non_loopback_bind:
            raise ValueError("non-loopback bind_host requires allow_non_loopback_bind=true (container only)")
        if self.self_register and self.registration_token is None:
            raise ValueError("self_register requires a registration token (CDIP_M01_REGISTRATION_TOKEN_FILE)")
        if any(self.sources.values()) or self.iam_url:
            if self.service_token is None or len(self.service_token.get_secret_value()) < 32:
                raise ValueError("module URLs require a service token of at least 32 characters (CDIP_M01_SERVICE_TOKEN_FILE)")
        return self

    @property
    def sources(self) -> dict[str, str | None]:
        """Stats providers by module ID (M00 data comes from core_url)."""
        return {"M03": self.repository_url, "M04": self.docintel_url, "M05": self.vectors_url, "M07": self.rag_url,
                "M14": self.iam_url}

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "DashboardSettings":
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
        try:
            for field, path in files.items():
                if field not in data:
                    data[field] = Path(path).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ConfigError(f"cannot read secret file: {type(exc).__name__}") from exc
        try:
            return cls(**data)
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
