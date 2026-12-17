"""Storage settings editable at runtime by an ADMINISTRATOR (CR-0009, ADR-028; contract documents.storage-settings@1.0.0).

There is no fixed maximum file size: ``max_file_bytes`` / ``user_quota_bytes`` = None means "no fixed limit". Uploads
are always bounded by the global quota, the per-user quota (if any), the free-space floor of the volume and, while
processing, by the CPU/memory limits of each module. The initial values come from the environment (config.py); once an
administrator saves them, the row in ``storage_settings`` is authoritative.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import MiB
from .config import DocumentsSettings
from .formats import FORMATS


class StorageLimits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_file_bytes: int | None = Field(default=None, ge=1024)
    storage_quota_bytes: int = Field(ge=1 * MiB)
    user_quota_bytes: int | None = Field(default=None, ge=1 * MiB)
    min_free_bytes: int = Field(ge=0)
    upload_chunk_bytes: int = Field(ge=256 * 1024, le=64 * MiB)
    upload_session_ttl_h: float = Field(gt=0, le=720)
    max_parallel_uploads: int = Field(ge=1, le=32)
    enabled_formats: list[str] = Field(min_length=1)
    zip_max_ratio: float = Field(ge=10, le=10000)
    zip_max_entries: int = Field(ge=100, le=10_000_000)

    @field_validator("enabled_formats")
    @classmethod
    def _formats(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v) or any(f not in FORMATS for f in v):
            raise ValueError("unknown or repeated format")
        return [f for f in FORMATS if f in v]  # canonical order

    @model_validator(mode="after")
    def _coherent(self) -> "StorageLimits":
        if self.max_file_bytes is not None and self.max_file_bytes > self.storage_quota_bytes:
            raise ValueError("max_file_bytes cannot exceed storage_quota_bytes")
        if self.user_quota_bytes is not None and self.user_quota_bytes > self.storage_quota_bytes:
            raise ValueError("user_quota_bytes cannot exceed storage_quota_bytes")
        return self

    @classmethod
    def initial(cls, s: DocumentsSettings) -> "StorageLimits":
        return cls(max_file_bytes=s.max_document_bytes or None, storage_quota_bytes=s.storage_quota_bytes,
                   user_quota_bytes=s.user_quota_bytes or None, min_free_bytes=s.min_free_bytes,
                   upload_chunk_bytes=s.upload_chunk_bytes, upload_session_ttl_h=s.upload_session_ttl_h,
                   max_parallel_uploads=s.max_parallel_uploads, enabled_formats=list(FORMATS),
                   zip_max_ratio=s.zip_max_ratio, zip_max_entries=s.zip_max_entries)


def settings_dict(limits: StorageLimits, revision: int, updated_by: str | None, updated_at: str | None) -> dict[str, Any]:
    return {**limits.model_dump(), "revision": revision, "updated_by": updated_by, "updated_at": updated_at,
            "formats": [{"format": k, "media_type": v["media_type"], "label": v["label"],
                         "enabled": k in limits.enabled_formats} for k, v in FORMATS.items()]}


def parse_row(raw: Any) -> dict[str, Any]:
    return json.loads(raw) if isinstance(raw, str) else dict(raw)
