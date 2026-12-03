"""In-memory ring buffer of real, observed events (contract dashboard.event@1.0.0)."""

from __future__ import annotations

import threading
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class EventLog:
    def __init__(self, maxlen: int = 500):
        self._events: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def add(self, type_: str, module_id: str | None, severity: str, message: str, source: str,
            at: str | None = None) -> dict[str, Any]:
        event = {"event_id": str(uuid.uuid4()), "at": at or _now(), "type": type_, "module_id": module_id,
                 "severity": severity, "message": message[:300], "source": source}
        with self._lock:
            self._events.append(event)
        return event

    def latest(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._events)
        return sorted(items, key=lambda e: e["at"], reverse=True)[:limit]

    def __len__(self) -> int:
        return len(self._events)
