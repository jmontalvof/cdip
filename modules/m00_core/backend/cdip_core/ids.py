"""Execution identification and correlation (contract core.execution-context@1.0.0)."""

from __future__ import annotations

import contextvars
import os
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Mapping

HEADER_CORRELATION = "X-Correlation-ID"
HEADER_EXECUTION = "X-Execution-ID"
HEADER_PARENT = "X-Parent-Execution-ID"
HEADER_TRACEPARENT = "traceparent"

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
_TRACEPARENT_RE = re.compile(r"^00-[a-f0-9]{32}-[a-f0-9]{16}-[a-f0-9]{2}$")


def uuid7() -> uuid.UUID:
    """Time-ordered UUID (RFC 9562 version 7)."""
    ms = time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76
    value |= ((rand >> 68) & 0xFFF) << 64
    value |= 0b10 << 62
    value |= rand & ((1 << 62) - 1)
    return uuid.UUID(int=value)


def new_id() -> str:
    return str(uuid7())


def is_valid_id(value: object) -> bool:
    return isinstance(value, str) and bool(_ID_RE.match(value))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class ExecutionContext:
    execution_id: str
    correlation_id: str
    module_id: str
    started_at: str = field(default_factory=_now)
    parent_execution_id: str | None = None
    traceparent: str | None = None

    def to_contract(self) -> dict[str, str]:
        return {k: v for k, v in asdict(self).items() if v is not None}

    def outgoing_headers(self) -> dict[str, str]:
        """Headers to propagate when this execution calls another module."""
        headers = {HEADER_CORRELATION: self.correlation_id, HEADER_PARENT: self.execution_id}
        if self.traceparent:
            headers[HEADER_TRACEPARENT] = self.traceparent
        return headers


def context_from_headers(headers: Mapping[str, str], module_id: str) -> ExecutionContext:
    """Build a new execution context. Untrusted inbound IDs are accepted only if well-formed."""
    lower = {k.lower(): v for k, v in headers.items()}
    corr = lower.get(HEADER_CORRELATION.lower())
    parent = lower.get(HEADER_PARENT.lower())
    tp = lower.get(HEADER_TRACEPARENT)
    return ExecutionContext(
        execution_id=new_id(),
        correlation_id=corr if is_valid_id(corr) else new_id(),
        module_id=module_id,
        parent_execution_id=parent if is_valid_id(parent) else None,
        traceparent=tp if isinstance(tp, str) and _TRACEPARENT_RE.match(tp) else None,
    )


_current: contextvars.ContextVar[ExecutionContext | None] = contextvars.ContextVar("cdip_execution", default=None)


def current() -> ExecutionContext | None:
    return _current.get()


def bind(ctx: ExecutionContext) -> contextvars.Token:
    return _current.set(ctx)


def unbind(token: contextvars.Token) -> None:
    _current.reset(token)
