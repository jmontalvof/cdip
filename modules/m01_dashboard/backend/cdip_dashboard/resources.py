"""Real resource usage of the cdip-m01 container itself, read from its own cgroup v2.

This is the only authorised resource source available to M01 today. Platform-wide resource
metrics belong to M12 (not implemented) and are reported as NOT_IMPLEMENTED.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any


class CgroupReader:
    def __init__(self, cgroup_dir: Path):
        self._dir = cgroup_dir
        self._lock = threading.Lock()
        self._prev: tuple[float, int] | None = None
        self._last_percent: float | None = None

    def _read_int(self, name: str) -> int | None:
        try:
            raw = (self._dir / name).read_text().strip()
        except OSError:
            return None
        return None if raw == "max" else int(raw)

    def _cpu_usec(self) -> int | None:
        try:
            for line in (self._dir / "cpu.stat").read_text().splitlines():
                key, value = line.split()
                if key == "usage_usec":
                    return int(value)
        except (OSError, ValueError):
            return None
        return None

    def snapshot(self) -> dict[str, Any] | None:
        memory = self._read_int("memory.current")
        cpu = self._cpu_usec()
        if memory is None or cpu is None:
            return None
        with self._lock:
            now = time.monotonic()
            if self._prev is not None and now - self._prev[0] >= 0.5:
                cpus = len(os.sched_getaffinity(0)) or 1
                self._last_percent = round((cpu - self._prev[1]) / 1e6 / (now - self._prev[0]) * 100 / cpus, 2)
                self._prev = (now, cpu)
            elif self._prev is None:
                self._prev = (now, cpu)
        return {"memory_bytes": memory, "memory_limit_bytes": self._read_int("memory.max"),
                "cpu_usage_seconds": round(cpu / 1e6, 3), "cpu_percent": self._last_percent,
                "pids": self._read_int("pids.current"), "source": "cgroup v2 (cdip-m01)"}
