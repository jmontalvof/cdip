"""REAL platform metrics for the administration panel (CR-0007, phase H). Nothing is estimated or simulated.

Sources (each one independent: a failing source is reported as unavailable and never blocks the others):
- every module's stats API (M03 storage, M04 processing, M05 index, M07 AI engine, M14 identity), read with M01's own
  service identity (the modules authorise services for /api/v1/stats);
- every registered module's /metrics (Prometheus text): process memory, uptime and HTTP requests, plus the latency of
  its readiness probe; base URLs come from the M00 registry;
- the host, read-only from /proc (load, memory, uptime, CPUs) and statvfs (disk of the Docker data filesystem);
- M01's own container (cgroup v2).
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from .config import DashboardSettings
from .core_client import CoreClient, CoreUnavailable
from .resources import CgroupReader

CLIENT_KEEPALIVE_EXPIRY_S = 2.0
_METRIC = re.compile(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{[^}]*\})?\s+([-+0-9.eE]+|NaN|\+Inf)$")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_prometheus(text: str) -> dict[str, float]:
    """Sum of every sample per metric name (labels collapsed)."""
    out: dict[str, float] = {}
    for line in text.splitlines()[:5000]:
        if not line or line.startswith("#"):
            continue
        m = _METRIC.match(line.strip())
        if not m:
            continue
        try:
            v = float(m.group(3))
        except ValueError:
            continue
        out[m.group(1)] = out.get(m.group(1), 0.0) + v
    return out


def process_view(module_id: str, metrics: dict[str, float]) -> dict[str, Any]:
    prefix = f"cdip_{module_id.lower()}_"
    if module_id == "M00":
        prefix = "cdip_core_"
    pick = lambda *names: next((metrics[n] for n in names if n in metrics), None)  # noqa: E731
    rss = pick(f"{prefix}process_max_rss_bytes", "process_resident_memory_bytes")
    up = pick(f"{prefix}uptime_seconds")
    req = sum(v for k, v in metrics.items() if k.startswith("cdip_") and k.endswith("http_requests_total"))
    return {"rss_bytes": int(rss) if rss is not None else None, "uptime_s": int(up) if up is not None else None,
            "http_requests_total": int(req) if req else None}


class HostReader:
    """Host-wide figures from /proc and statvfs. Inside a container /proc/meminfo, /proc/loadavg and /proc/uptime are
    the host's (no lxcfs on this host); the disk is the filesystem that holds Docker's data."""

    def __init__(self, proc: Path, disk: Path):
        self.proc, self.disk = proc, disk
        self._prev_cpu: tuple[float, int, int] | None = None

    def _cpu_percent(self) -> float | None:
        try:
            first = (self.proc / "stat").read_text().splitlines()[0].split()[1:]
            vals = [int(x) for x in first]
        except (OSError, ValueError, IndexError):
            return None
        idle, total = vals[3] + (vals[4] if len(vals) > 4 else 0), sum(vals)
        now = time.monotonic()
        prev, self._prev_cpu = self._prev_cpu, (now, idle, total)
        if prev is None or total == prev[2]:
            return None
        return round(100.0 * (1 - (idle - prev[1]) / (total - prev[2])), 1)

    def snapshot(self) -> dict[str, Any]:
        out: dict[str, Any] = {"source": "host /proc + statvfs (solo lectura)"}
        try:
            l1, l5, l15 = (float(x) for x in (self.proc / "loadavg").read_text().split()[:3])
            out["load"] = {"1m": l1, "5m": l5, "15m": l15}
        except (OSError, ValueError):
            out["load"] = None
        out["cpus"] = os.cpu_count()
        out["cpu_percent"] = self._cpu_percent()
        try:
            mem = {}
            for line in (self.proc / "meminfo").read_text().splitlines():
                k, v = line.split(":", 1)
                mem[k] = int(v.strip().split()[0]) * 1024
            out["memory"] = {"total_bytes": mem["MemTotal"], "available_bytes": mem["MemAvailable"],
                             "used_percent": round(100 * (1 - mem["MemAvailable"] / mem["MemTotal"]), 1)}
        except (OSError, ValueError, KeyError, ZeroDivisionError):
            out["memory"] = None
        try:
            out["uptime_s"] = int(float((self.proc / "uptime").read_text().split()[0]))
        except (OSError, ValueError):
            out["uptime_s"] = None
        try:
            st = os.statvfs(self.disk)
            total, free = st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize
            out["disk"] = {"total_bytes": total, "free_bytes": free, "used_percent": round(100 * (1 - free / total), 1) if total else None}
        except OSError:
            out["disk"] = None
        return out


class MetricsCollector:
    def __init__(self, settings: DashboardSettings, core: CoreClient, cgroup: CgroupReader | None = None,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.s = settings
        self.core = core
        self.cgroup = cgroup
        self.host = HostReader(settings.proc_dir, settings.disk_path)
        self.client = httpx.AsyncClient(timeout=settings.http_timeout_s, trust_env=False, follow_redirects=False,
                                        transport=transport, limits=httpx.Limits(keepalive_expiry=CLIENT_KEEPALIVE_EXPIRY_S))
        self._runtime: tuple[float, dict[str, dict[str, str]]] | None = None
        self._last: dict[str, Any] | None = None
        self._lock = asyncio.Lock()

    async def aclose(self) -> None:
        await self.client.aclose()

    @property
    def last(self) -> dict[str, Any] | None:
        return self._last

    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.s.service_token.get_secret_value()}"} if self.s.service_token else {}

    async def _stats(self, mid: str, base: str | None) -> dict[str, Any]:
        if not base:
            return {"status": "not_configured", "data": None}
        t0 = time.monotonic()
        try:
            r = await self.client.get(f"{base}/api/v1/stats", headers=self._auth())
        except httpx.HTTPError as exc:
            return {"status": "unavailable", "data": None, "error": type(exc).__name__}
        ms = int((time.monotonic() - t0) * 1000)
        if r.status_code != 200:
            return {"status": "unavailable", "data": None, "error": f"HTTP {r.status_code}", "latency_ms": ms}
        try:
            return {"status": "ok", "data": r.json(), "latency_ms": ms}
        except ValueError:
            return {"status": "unavailable", "data": None, "error": "respuesta no válida", "latency_ms": ms}

    async def _runtimes(self, cid: str) -> dict[str, dict[str, str]]:
        if self._runtime and time.monotonic() - self._runtime[0] < 60:
            return self._runtime[1]
        out: dict[str, dict[str, str]] = {"M00": {"base_url": self.s.core_url, "metrics_path": "/metrics",
                                                  "readiness_path": "/health/ready"}}
        try:
            mods = await self.core.get("/api/v1/modules", cid)
            for m in mods["modules"]:
                detail = await self.core.get(f"/api/v1/modules/{m['id']}", cid)
                rt = ((detail or {}).get("manifest") or {}).get("runtime") or {}
                if rt.get("base_url"):
                    out[m["id"]] = {"base_url": rt["base_url"].rstrip("/"), "metrics_path": rt.get("metrics_path", "/metrics"),
                                    "readiness_path": rt.get("readiness_path", "/health/ready")}
        except (CoreUnavailable, KeyError, TypeError):
            if self._runtime:
                return self._runtime[1]
        self._runtime = (time.monotonic(), out)
        return out

    async def _process(self, mid: str, rt: dict[str, str]) -> dict[str, Any]:
        base = rt["base_url"]
        host = re.sub(r"^https?://", "", base).split(":")[0]
        if not (host.startswith("cdip-") or host in ("127.0.0.1", "localhost")):  # anti-SSRF: CDIP services only
            return {"status": "unavailable", "error": "destino no permitido"}
        t0 = time.monotonic()
        try:
            ready = await self.client.get(base + rt["readiness_path"])
            ready_ms = int((time.monotonic() - t0) * 1000)
            ready_status = (ready.json() or {}).get("status") if ready.headers.get("content-type", "").startswith("application/json") else None
            met = await self.client.get(base + rt["metrics_path"])
        except httpx.HTTPError as exc:
            return {"status": "unavailable", "error": type(exc).__name__}
        view = process_view(mid, parse_prometheus(met.text) if met.status_code == 200 else {})
        return {"status": "ok", "readiness": ready_status, "readiness_ms": ready_ms, **view}

    async def collect(self, cid: str) -> dict[str, Any]:
        async with self._lock:
            if self._last and time.monotonic() - self._last["_at"] < max(0.5, self.s.metrics_poll_interval_s / 2):
                return self._last
            sources = self.s.sources
            stats_list = await asyncio.gather(*(self._stats(mid, base) for mid, base in sources.items()))
            runtimes = await self._runtimes(cid)
            procs = await asyncio.gather(*(self._process(mid, rt) for mid, rt in runtimes.items()))
            snap = {
                "generated_at": now_iso(), "_at": time.monotonic(),
                "stats": dict(zip(sources.keys(), stats_list)),
                "processes": dict(zip(runtimes.keys(), procs)),
                "host": self.host.snapshot(),
                "self": self.cgroup.snapshot() if self.cgroup else None,
            }
            self._last = snap
            return snap

    @staticmethod
    def public(snap: dict[str, Any] | None) -> dict[str, Any] | None:
        return {k: v for k, v in snap.items() if not k.startswith("_")} if snap else None
