"""M01 <-> real M00 integration over HTTP (both apps served by uvicorn on ephemeral loopback ports).

Platform tests may load both modules; the modules themselves never import each other.
"""

from __future__ import annotations

import json
import secrets
import shutil
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
import yaml
from jsonschema import Draft202012Validator

from cdip_core.app import create_app as create_core
from cdip_core.config import CoreSettings
from cdip_dashboard.app import create_app as create_dashboard
from cdip_dashboard.config import DashboardSettings

REPO = Path(__file__).resolve().parents[2]
CORE_DIR = REPO / "modules" / "m00_core"
M01_DIR = REPO / "modules" / "m01_dashboard"
OVERVIEW_SCHEMA = json.loads((M01_DIR / "contracts/dashboard/v2/overview.schema.json").read_text())
TOKEN = secrets.token_urlsafe(32)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Served:
    def __init__(self, app, port: int):
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", lifespan="on"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.url = f"http://127.0.0.1:{port}"

    def __enter__(self):
        self.thread.start()
        deadline = time.time() + 10
        while not self.server.started and time.time() < deadline:
            time.sleep(0.05)
        assert self.server.started
        return self

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(timeout=10)


@pytest.fixture
def static_dir(tmp_path: Path) -> Path:
    d = tmp_path / "dist"
    d.mkdir()
    (d / "index.html").write_text("<!doctype html><title>CDIP</title>")
    return d


def core_settings(tmp_path: Path, m01_status: str, core_port: int) -> CoreSettings:
    catalog = yaml.safe_load((CORE_DIR / "config/module_catalog.yaml").read_text())
    for m in catalog["modules"]:
        if m["id"] == "M01":
            m["status"] = m01_status
    (tmp_path / "catalog.yaml").write_text(yaml.safe_dump(catalog))
    modules = tmp_path / "modules"
    modules.mkdir()
    shutil.copytree(CORE_DIR, modules / "m00_core", ignore=shutil.ignore_patterns("__pycache__", "tests"))
    return CoreSettings(environment="test", modules_dir=modules, core_dir=CORE_DIR, catalog_file=tmp_path / "catalog.yaml",
                        registration_token=TOKEN, probe_allowed_hosts=("127.0.0.1",), health_cache_ttl_s=0,
                        port=core_port, log_level="ERROR")


def dashboard_settings(core_url: str, m01_port: int, static_dir: Path) -> DashboardSettings:
    return DashboardSettings(environment="test", core_url=core_url, public_base_url=f"http://127.0.0.1:{m01_port}",
                             self_register=True, registration_token=TOKEN, registration_interval_s=1,
                             static_dir=static_dir, cache_ttl_s=0, metrics_poll_interval_s=0, log_level="ERROR")


def wait_for(predicate, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError("condition not met in time")


def test_m01_registers_in_real_m00_and_becomes_healthy(tmp_path, static_dir):
    core_port, m01_port = free_port(), free_port()
    with Served(create_core(core_settings(tmp_path, "implemented", core_port)), core_port) as core, \
         Served(create_dashboard(dashboard_settings(core.url, m01_port, static_dir)), m01_port) as m01:
        wait_for(lambda: httpx.get(f"{core.url}/api/v1/modules/M01").status_code == 200)
        record = httpx.get(f"{core.url}/api/v1/modules/M01").json()
        # Only M00 and M01 run here: the stats/identity contracts M01 consumes (phase H) are reported as unresolved,
        # which keeps M01 out of RUNNING in this test; on the deployed platform every provider is registered.
        assert record["source"] == "self-registration"
        assert {i.split()[-1] for i in record["issues"]} == {"documents.stats@^1.0", "docintel.stats@^1.0", "vectors.stats@^1.0",
                                                             "rag.stats@^1.0", "iam.stats@^1.0", "iam.introspection@^1.0",
                                                             "iam.user@^1.0", "iam.audit-event@^1.0", "rag.llm-config@^1.0", "rag.llm-test@^1.0"}
        assert record["manifest"]["package"] == "cdip_dashboard"
        contracts = {c["name"]: c["owner"] for c in httpx.get(f"{core.url}/api/v1/contracts").json()["contracts"]}
        assert contracts["dashboard.overview"] == "M01" and contracts["dashboard.event"] == "M01"
        def m01_processing():
            ov = httpx.get(f"{m01.url}/api/v1/overview", timeout=10).json()
            return ov if next(m for m in ov["modules"] if m["id"] == "M01")["visual_status"] == "PROCESSING" else None
        ov = wait_for(m01_processing, timeout=15)
        assert list(Draft202012Validator(OVERVIEW_SCHEMA).iter_errors(ov)) == []
        status = {m["id"]: m["visual_status"] for m in ov["modules"]}
        assert status["M00"] == "HEALTHY" and status["M01"] == "PROCESSING"  # never shown healthy with unresolved issues
        # Expected state derived from the REAL catalog (CR-0004 activates M02): planned -> NOT_IMPLEMENTED;
        # implemented but not running in this test -> DEGRADED ("implementado pero no registrado"). Never HEALTHY.
        catalog = {m["id"]: m["status"] for m in yaml.safe_load((CORE_DIR / "config/module_catalog.yaml").read_text())["modules"]}
        for mid in [m for m in catalog if m not in ("M00", "M01")]:  # CR-0007: 8-module catalog
            assert status[mid] == ("NOT_IMPLEMENTED" if catalog[mid] == "planned" else "DEGRADED"), mid
        assert httpx.get(f"{core.url}/api/v1/modules/M01").json()["state"] == "starting"
        assert ov["registration"]["status"] == "registered"
        assert httpx.get(f"{core.url}/api/v1/integration/safety").json()["mode"] == "fail_closed"


def test_planned_m01_is_rejected_and_shown_not_implemented(tmp_path, static_dir):
    core_port, m01_port = free_port(), free_port()
    with Served(create_core(core_settings(tmp_path, "planned", core_port)), core_port) as core, \
         Served(create_dashboard(dashboard_settings(core.url, m01_port, static_dir)), m01_port) as m01:
        ov = wait_for(lambda: (o := httpx.get(f"{m01.url}/api/v1/overview").json())["registration"]["status"] == "rejected" and o)
        assert "planned" in ov["registration"]["detail"]
        assert next(m for m in ov["modules"] if m["id"] == "M01")["visual_status"] == "NOT_IMPLEMENTED"
        assert httpx.get(f"{core.url}/api/v1/modules/M01").status_code == 404


def test_m01_isolated_from_m00_failure_and_reregisters_after_restart(tmp_path, static_dir):
    core_port, m01_port = free_port(), free_port()
    settings = core_settings(tmp_path, "implemented", core_port)
    with Served(create_dashboard(dashboard_settings(f"http://127.0.0.1:{core_port}", m01_port, static_dir)), m01_port) as m01:
        # M00 not started yet: M01 is alive and honest.
        ov = httpx.get(f"{m01.url}/api/v1/overview").json()
        assert ov["core"]["reachable"] is False
        assert {m["visual_status"] for m in ov["modules"]} <= {"ERROR", "UNKNOWN"}
        assert httpx.get(f"{m01.url}/health/live").status_code == 200
        for _ in range(2):  # start M00, stop it, start a fresh one (empty in-memory registry)
            with Served(create_core(settings), core_port) as core:
                wait_for(lambda: httpx.get(f"{core.url}/api/v1/modules/M01").status_code == 200, timeout=15)
                assert httpx.get(f"{m01.url}/api/v1/overview").json()["core"]["reachable"] is True
            httpx.get(f"{m01.url}/api/v1/overview")  # CR-0005: an isolated failure is not yet an outage
            ov = httpx.get(f"{m01.url}/api/v1/overview").json()
            assert ov["core"]["reachable"] is False and httpx.get(f"{m01.url}/health/live").status_code == 200
        types = {e["type"] for e in httpx.get(f"{m01.url}/api/v1/events?limit=500").json()["events"]}
        assert {"core.unreachable", "core.reachable", "dashboard.registration"} <= types
