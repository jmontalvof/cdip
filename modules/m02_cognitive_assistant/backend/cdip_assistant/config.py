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
_SECRET_FILES = {"registration_token_file": "registration_token", "service_token_file": "service_token"}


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
    public_base_url: str = "http://cdip-m02:8000"
    registration_token: SecretStr | None = None
    # ---- backend-for-frontend (CR-0007, phase G): the browser only talks to M02; M02 calls the modules with the
    # user's own session token (M14), so every module applies its own authorisation. Service token: login only.
    iam_url: str | None = None
    repository_url: str | None = None
    docintel_url: str | None = None
    vectors_url: str | None = None
    rag_url: str | None = None
    service_token: SecretStr | None = None
    http_timeout_s: float = Field(default=30.0, gt=0, le=600)
    chat_timeout_s: float = Field(default=900.0, gt=0, le=3600)
    upload_timeout_s: float = Field(default=600.0, gt=0, le=3600)
    session_cookie: str = Field(default="cdip_session", pattern=r"^[a-z_]{4,32}$")
    cookie_secure: bool = False  # true behind HTTPS; the SSH tunnel to 127.0.0.1 is plain HTTP
    # ---- PDF editor (working copies in tmpfs, never in the repository until the user confirms)
    editor_dir: Path = Path("/tmp/cdip-editor")
    editor_ttl_s: float = Field(default=3600.0, ge=60, le=86400)
    editor_max_bytes: int = Field(default=50 * 1024 * 1024, ge=1024, le=200 * 1024 * 1024)
    editor_max_pages: int = Field(default=1000, ge=1, le=5000)
    editor_max_sessions_per_user: int = Field(default=3, ge=1, le=20)
    editor_max_sessions: int = Field(default=12, ge=1, le=200)
    editor_concurrency: int = Field(default=2, ge=1, le=8)
    validate_scale: float = Field(default=1.0, ge=0.25, le=3.0)
    validate_max_pages: int = Field(default=300, ge=1, le=5000)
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

    @field_validator("iam_url", "repository_url", "docintel_url", "vectors_url", "rag_url")
    @classmethod
    def _service_url(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        parts = urlsplit(v)
        host = parts.hostname or ""
        if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.path not in ("", "/") \
                or not (host.startswith("cdip-") or host in ("127.0.0.1", "localhost")):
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
    def _policy(self) -> "AssistantSettings":
        if not ipaddress.ip_address(self.bind_host).is_loopback and not self.allow_non_loopback_bind:
            raise ValueError("non-loopback bind_host requires allow_non_loopback_bind=true (container only)")
        if self.self_register and self.registration_token is None:
            raise ValueError("self_register requires a registration token (CDIP_M02_REGISTRATION_TOKEN_FILE)")
        if self.iam_url and (self.service_token is None or len(self.service_token.get_secret_value()) < 32):
            raise ValueError("iam_url requires a service token of at least 32 characters (CDIP_M02_SERVICE_TOKEN_FILE)")
        if self.environment == "prod" and not all((self.iam_url, self.repository_url, self.docintel_url,
                                                     self.vectors_url, self.rag_url)):
            raise ValueError("prod requires every module URL")
        return self

    @property
    def upstreams(self) -> dict[str, str | None]:
        return {"repo": self.repository_url, "intel": self.docintel_url, "index": self.vectors_url, "rag": self.rag_url}

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "AssistantSettings":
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
