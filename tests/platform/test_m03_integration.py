"""M03 <-> real M00 integration over HTTP (both apps served by uvicorn on ephemeral loopback ports).

No database is started here (the host has none): M03 must still register, publish its contracts and report its
missing database honestly. Database-backed behaviour is covered by scripts/m03_isolated_tests.sh.
The catalog is a temporary copy of the real one with M03's status forced, so these tests hold before and after CR-0006.
"""

from __future__ import annotations

import secrets
import shutil
import socket
import threading
import time
from pathlib import Path

import httpx
import uvicorn
import yaml

from cdip_core.app import create_app as create_core
from cdip_core.config import CoreSettings
from cdip_documents.app import create_app as create_documents
from cdip_documents.config import DocumentsSettings

REPO = Path(__file__).resolve().parents[2]
CORE_DIR = REPO / "modules" / "m00_core"
TOKEN = secrets.token_urlsafe(32)
CONTRACTS = ["documents.document", "documents.document-version", "documents.ingest-request",
             "documents.integrity-report", "documents.lifecycle-event", "documents.stats"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Served:
    def __init__(self, app, port: int):
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", lifespan="on"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.url = f"http://127.0.0.1:{port}"
        self.app = app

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


def core_settings(tmp_path: Path, m03_status: str, port: int) -> CoreSettings:
    catalog = yaml.safe_load((CORE_DIR / "config/module_catalog.yaml").read_text())
    for m in catalog["modules"]:
        if m["id"] == "M03":
            m["status"] = m03_status
    (tmp_path / "catalog.yaml").write_text(yaml.safe_dump(catalog))
    modules = tmp_path / "modules"
    if not modules.exists():
        modules.mkdir()
        shutil.copytree(CORE_DIR, modules / "m00_core", ignore=shutil.ignore_patterns("__pycache__", "tests"))
    return CoreSettings(environment="test", modules_dir=modules, core_dir=CORE_DIR, catalog_file=tmp_path / "catalog.yaml",
                        registration_token=TOKEN, probe_allowed_hosts=("127.0.0.1",), health_cache_ttl_s=0,
                        port=port, log_level="ERROR")


def m03_settings(core_url: str, port: int, tmp_path: Path) -> DocumentsSettings:
    return DocumentsSettings(environment="test", core_url=core_url, public_base_url=f"http://127.0.0.1:{port}",
                             self_register=True, registration_token=TOKEN, registration_interval_s=1,
                             core_poll_interval_s=0.5, blob_root=tmp_path / "blobs", db_port=1, db_connect_timeout_s=0.3,
                             purge_interval_s=0, verify_interval_s=0, reconcile_interval_s=0, min_free_bytes=0,
                             log_level="ERROR")


def wait_for(predicate, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError("condition not met in time")


def test_m03_registers_in_real_m00_with_its_contracts_and_honest_health(tmp_path):
    core_port, port = free_port(), free_port()
    with Served(create_core(core_settings(tmp_path, "implemented", core_port)), core_port) as core, \
         Served(create_documents(m03_settings(core.url, port, tmp_path)), port) as m03:
        wait_for(lambda: httpx.get(f"{core.url}/api/v1/modules/M03").status_code == 200)
        wait_for(lambda: len(httpx.get(f"{core.url}/api/v1/contracts").json()["contracts"]) and
                 httpx.get(f"{core.url}/api/v1/modules/M03").json()["state"] == "starting")
        record = httpx.get(f"{core.url}/api/v1/modules/M03").json()
        assert record["source"] == "self-registration" and record["issues"] == []
        assert record["manifest"]["package"] == "cdip_documents"
        assert record["manifest"]["data"] == {"owns_schemas": ["cdip_m03"], "owns_buckets": ["cdip-m03-blobs"]}
        owners = {c["name"]: c["owner"] for c in httpx.get(f"{core.url}/api/v1/contracts").json()["contracts"]}
        assert {name: owners.get(name) for name in CONTRACTS} == {name: "M03" for name in CONTRACTS}
        # no database here: M00 must see M03 as degraded, never as healthy (no simulated health)
        def m00_health():
            httpx.get(f"{core.url}/api/v1/health/aggregate?force=true")  # M00 probes registered modules
            return (httpx.get(f"{core.url}/api/v1/modules/M03").json().get("health") or {}).get("status")
        assert wait_for(lambda: m00_health() in ("degraded", "down")) and m00_health() != "ok"
        assert httpx.get(f"{core.url}/api/v1/modules/M03").json()["state"] != "running"
        ready = httpx.get(f"{m03.url}/health/ready").json()
        assert ready["status"] == "degraded"
        assert {c["name"]: c["status"] for c in ready["checks"]} == {"database": "down", "storage": "ok", "core": "ok"}
        # writes stay blocked whatever M00 says
        r = httpx.post(f"{m03.url}/api/v1/documents", content=b"%PDF-1.7")
        assert r.status_code == 403 and r.json()["error"]["code"] == "ingestion_disabled"
        assert httpx.get(f"{core.url}/api/v1/integration/safety").json()["mode"] == "fail_closed"


def test_planned_m03_is_rejected_by_real_m00(tmp_path):
    core_port, port = free_port(), free_port()
    with Served(create_core(core_settings(tmp_path, "planned", core_port)), core_port) as core, \
         Served(create_documents(m03_settings(core.url, port, tmp_path)), port) as m03:
        wait_for(lambda: m03.app.state.registrar.state["status"] == "rejected")
        assert "planned" in m03.app.state.registrar.state["detail"]
        assert httpx.get(f"{core.url}/api/v1/modules/M03").status_code == 404
        assert httpx.get(f"{m03.url}/health/live").json()["status"] == "ok"


def test_m03_isolated_from_m00_failure_and_reregisters(tmp_path):
    core_port, port = free_port(), free_port()
    settings = core_settings(tmp_path, "implemented", core_port)
    with Served(create_documents(m03_settings(f"http://127.0.0.1:{core_port}", port, tmp_path)), port) as m03:
        assert httpx.get(f"{m03.url}/health/live").status_code == 200
        for _ in range(2):  # M00 up, down, and a fresh M00 with an empty in-memory registry
            with Served(create_core(settings), core_port) as core:
                wait_for(lambda: httpx.get(f"{core.url}/api/v1/modules/M03").status_code == 200)
                wait_for(lambda: {c["name"]: c["status"] for c in httpx.get(f"{m03.url}/health/ready").json()["checks"]}["core"] == "ok")
            wait_for(lambda: {c["name"]: c["status"] for c in httpx.get(f"{m03.url}/health/ready").json()["checks"]}["core"] == "degraded")
            assert httpx.get(f"{m03.url}/health/live").status_code == 200
