"""M02 <-> real M00 integration over HTTP (both apps served by uvicorn on ephemeral loopback ports).

Platform tests may load several modules; the modules themselves never import each other.
The catalog used here is a temporary copy of the real one with M02's status forced, so these tests are valid both
before and after CR-0004 changes the real catalog.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import socket
import threading
import time
from pathlib import Path

import httpx
import uvicorn
import yaml
from jsonschema import Draft202012Validator

from cdip_assistant.app import create_app as create_assistant
from cdip_assistant.config import AssistantSettings
from cdip_core.app import create_app as create_core
from cdip_core.config import CoreSettings

REPO = Path(__file__).resolve().parents[2]
CORE_DIR = REPO / "modules" / "m00_core"
M02_DIR = REPO / "modules" / "m02_cognitive_assistant"
SCHEMA = json.loads((M02_DIR / "contracts/assistant/v1/portal-status.schema.json").read_text())
TOKEN = secrets.token_urlsafe(32)
INTERNAL = re.compile(r"\bM\d{2}\b|cdip-(core|m\d{2})|module|catalog|harness|guardrail|provider", re.I)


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


def static_dir(tmp_path: Path) -> Path:
    d = tmp_path / "dist"
    d.mkdir(exist_ok=True)
    (d / "index.html").write_text("<!doctype html><title>CDIP</title>")
    return d


def core_settings(tmp_path: Path, m02_status: str, core_port: int) -> CoreSettings:
    catalog = yaml.safe_load((CORE_DIR / "config/module_catalog.yaml").read_text())
    for m in catalog["modules"]:
        if m["id"] == "M02":
            m["status"] = m02_status
    (tmp_path / "catalog.yaml").write_text(yaml.safe_dump(catalog))
    modules = tmp_path / "modules"
    if not modules.exists():
        modules.mkdir()
        shutil.copytree(CORE_DIR, modules / "m00_core", ignore=shutil.ignore_patterns("__pycache__", "tests"))
    return CoreSettings(environment="test", modules_dir=modules, core_dir=CORE_DIR, catalog_file=tmp_path / "catalog.yaml",
                        registration_token=TOKEN, probe_allowed_hosts=("127.0.0.1",), health_cache_ttl_s=0,
                        port=core_port, log_level="ERROR")


def assistant_settings(core_url: str, port: int, tmp_path: Path) -> AssistantSettings:
    return AssistantSettings(environment="test", core_url=core_url, public_base_url=f"http://127.0.0.1:{port}",
                             self_register=True, registration_token=TOKEN, registration_interval_s=1,
                             core_poll_interval_s=0.5, static_dir=static_dir(tmp_path), cache_ttl_s=0, log_level="ERROR")


def wait_for(predicate, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError("condition not met in time")


def test_m02_registers_in_real_m00_and_reports_honest_availability(tmp_path):
    core_port, port = free_port(), free_port()
    with Served(create_core(core_settings(tmp_path, "implemented", core_port)), core_port) as core, \
         Served(create_assistant(assistant_settings(core.url, port, tmp_path)), port) as m02:
        wait_for(lambda: httpx.get(f"{core.url}/api/v1/modules/M02").status_code == 200)
        record = httpx.get(f"{core.url}/api/v1/modules/M02").json()
        # Only M02 runs in this test: the contracts it consumes from M03/M07/M14 (CR-0007 phase G) are reported as
        # unresolved, and nothing else.
        assert record["source"] == "self-registration"
        assert all(i.startswith("unresolved contract ") for i in record["issues"])
        assert {i.split()[-1] for i in record["issues"]} == {"documents.document@^1.1", "iam.introspection@^1.0",
                                                             "rag.conversation@^1.0", "rag.message@^1.0",
                                                             "rag.stream-event@^1.0", "rag.diff@^1.0"}
        assert record["manifest"]["package"] == "cdip_assistant"
        contracts = {c["name"]: c["owner"] for c in httpx.get(f"{core.url}/api/v1/contracts").json()["contracts"]}
        assert contracts["assistant.portal-status"] == "M02"
        # With its providers absent, M00 keeps M02 out of RUNNING (unresolved contracts block that state); on the
        # deployed platform every provider is registered and M02 runs. The portal stays honest either way.
        wait_for(lambda: httpx.get(f"{core.url}/api/v1/modules/M02").json()["state"] == "starting")
        assert httpx.get(f"{core.url}/api/v1/modules/M02").json()["state"] != "running"
        portal = httpx.get(f"{m02.url}/api/v1/portal").json()
        assert list(Draft202012Validator(SCHEMA).iter_errors(portal)) == []
        assert portal["availability_checked"] is True and portal["summary"] == {"available": 0, "total": 13}
        assert {f["reason"] for f in portal["features"]} == {"service_pending"}  # real providers are not running in this test
        assert portal["security"] == {"uploads_allowed": True, "agent_execution_allowed": False}
        assert not INTERNAL.search(json.dumps(portal))
        assert httpx.get(f"{core.url}/api/v1/integration/safety").json()["mode"] == "fail_closed"


def test_planned_m02_is_rejected_by_real_m00_and_portal_keeps_serving(tmp_path):
    core_port, port = free_port(), free_port()
    with Served(create_core(core_settings(tmp_path, "planned", core_port)), core_port) as core, \
         Served(create_assistant(assistant_settings(core.url, port, tmp_path)), port) as m02:
        wait_for(lambda: m02.server.config.app.state.registrar.state["status"] == "rejected")
        assert "planned" in m02.server.config.app.state.registrar.state["detail"]
        assert httpx.get(f"{core.url}/api/v1/modules/M02").status_code == 404
        assert httpx.get(f"{m02.url}/api/v1/portal").json()["availability_checked"] is True


def test_m02_isolated_from_m00_failure_and_reregisters_after_restart(tmp_path):
    core_port, port = free_port(), free_port()
    settings = core_settings(tmp_path, "implemented", core_port)
    with Served(create_assistant(assistant_settings(f"http://127.0.0.1:{core_port}", port, tmp_path)), port) as m02:
        portal = httpx.get(f"{m02.url}/api/v1/portal").json()  # M00 not started: honest UNKNOWN, portal alive
        assert portal["availability_checked"] is False
        assert {f["status"] for f in portal["features"]} == {"UNKNOWN"}
        assert list(Draft202012Validator(SCHEMA).iter_errors(portal)) == []
        assert httpx.get(f"{m02.url}/health/live").status_code == 200
        assert httpx.get(f"{m02.url}/health/ready").json()["status"] == "degraded"
        for _ in range(2):  # start M00, stop it, start a fresh one (empty in-memory registry)
            with Served(create_core(settings), core_port) as core:
                wait_for(lambda: httpx.get(f"{core.url}/api/v1/modules/M02").status_code == 200)
                wait_for(lambda: httpx.get(f"{m02.url}/health/ready").json()["status"] == "ok")
            wait_for(lambda: httpx.get(f"{m02.url}/api/v1/portal").json()["availability_checked"] is False)
            assert httpx.get(f"{m02.url}/health/live").status_code == 200
