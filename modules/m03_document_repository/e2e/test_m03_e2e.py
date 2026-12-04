"""M03 end-to-end tests against the DEPLOYED operational containers (cdip-m03 + cdip-m03-db).

Run only through scripts/m03_e2e.sh: an ephemeral runner on cdip-net (the network every CDIP module uses).
Phases (E2E_PHASE): planned (before CR-0006: M00 rejects M03) · registered (after CR-0006) · outage (cdip-core
stopped). The operational deployment must keep EVERY write blocked: no document can ever be created here.
"""

from __future__ import annotations

import json
import os
import socket
import uuid
from pathlib import Path

import httpx
import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

BASE = os.environ.get("E2E_BASE_URL", "http://cdip-m03:8000")
CORE = os.environ.get("E2E_CORE_URL", "http://cdip-core:8000")
PHASE = os.environ.get("E2E_PHASE", "registered")
OUT = Path(os.environ.get("E2E_OUT", "/out"))
CONTRACTS = Path(os.environ.get("M03_CONTRACTS", "/module/contracts"))
SCHEMAS = {json.loads(p.read_text())["x-cdip-contract"]["name"]: json.loads(p.read_text())
           for p in (CONTRACTS / "documents/v1").glob("*.schema.json")}
REGISTRY = Registry().with_resources([(s["$id"], Resource.from_contents(s)) for s in SCHEMAS.values()])
DOC = str(uuid.uuid4())
WRITES = [("POST", "/api/v1/documents"), ("POST", f"/api/v1/documents/{DOC}/versions"),
          ("PATCH", f"/api/v1/documents/{DOC}"), ("DELETE", f"/api/v1/documents/{DOC}"),
          ("POST", f"/api/v1/documents/{DOC}/archive"), ("POST", f"/api/v1/documents/{DOC}/restore"),
          ("POST", f"/api/v1/documents/{DOC}/release")]
EVIDENCE: dict = {}


def conforms(name, payload):
    return [e.message for e in Draft202012Validator(SCHEMAS[name], registry=REGISTRY).iter_errors(payload)]


@pytest.fixture(scope="session", autouse=True)
def evidence():
    yield
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{PHASE}-evidence.json").write_text(json.dumps(EVIDENCE, indent=1, ensure_ascii=False))


def checks() -> dict:
    return {c["name"]: c["status"] for c in httpx.get(BASE + "/health/ready", timeout=10).json()["checks"]}


# ---------------------------------------------------------------- always
def test_operational_writes_are_blocked_fail_closed():
    pdf = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
    results = {}
    for method, path in WRITES:
        r = httpx.request(method, BASE + path, content=pdf if method != "DELETE" else None, timeout=10,
                          headers={"X-CDIP-Test-Subject": "user:intruso",  # ignored in the operational deployment
                                   "X-CDIP-Metadata": "eyJ0aXRsZSI6IngiLCJvcmlnaW5hbF9maWxlbmFtZSI6InguanBkZiJ9"})
        results[f"{method} {path.replace(DOC, '{id}')}"] = r.status_code
        assert r.status_code == 403 and r.json()["error"]["code"] == "ingestion_disabled", (method, path, r.text)
    EVIDENCE["writes"] = results
    cfg = httpx.get(BASE + "/api/v1/config").json()
    assert cfg["ingestion_allowed"] is False
    assert (cfg["max_document_bytes"], cfg["storage_quota_bytes"], cfg["retention_days"]) == (104857600, 21474836480, 30.0)
    assert "cdip_m03_ingestion_allowed 0" in httpx.get(BASE + "/metrics").text
    EVIDENCE["config"] = cfg


def test_database_and_storage_are_operational_and_empty():
    c = checks()
    assert c["database"] == "ok" and c["storage"] == "ok", c
    stats = httpx.get(BASE + "/api/v1/stats").json()
    assert conforms("documents.stats", stats) == []
    assert stats["documents"] == {"stored": 0, "archived": 0, "deleted": 0, "purged": 0, "quarantined": 0}
    assert stats["stored_bytes"] == 0 and stats["ingestion_allowed"] is False
    assert httpx.get(BASE + "/api/v1/documents").json() == {"items": [], "next_cursor": None}
    consistency = httpx.get(BASE + "/api/v1/consistency").json()
    assert consistency["consistent"] is True and consistency["files"] == 0
    EVIDENCE.update(stats=stats, consistency=consistency, ready=httpx.get(BASE + "/health/ready").json())


def test_database_is_unreachable_from_the_shared_network():
    """cdip-m03-db lives only on the internal network cdip-m03-internal: not even resolvable from cdip-net."""
    with pytest.raises(OSError):
        socket.create_connection(("cdip-m03-db", 5432), timeout=3)
    EVIDENCE["db_from_cdip_net"] = "no resuelve / no accesible"


def test_security_headers_and_methods():
    r = httpx.get(BASE + "/api/v1/documents")
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["Cache-Control"] == "no-store"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert httpx.put(BASE + f"/api/v1/documents/{DOC}").status_code == 405
    assert httpx.get(BASE + "/api/v1/documents/../../etc/passwd").status_code == 404


# ---------------------------------------------------------------- phase-specific
@pytest.mark.skipif(PHASE != "planned", reason="phase planned only")
def test_phase_planned_m00_rejects_registration():
    assert httpx.get(CORE + "/api/v1/modules/M03").status_code == 404
    assert "cdip_m03_registered 0" in httpx.get(BASE + "/metrics").text
    assert checks()["core"] == "ok"  # M00 reachable, registration rejected by its catalog


@pytest.mark.skipif(PHASE != "registered", reason="phase registered only")
def test_phase_registered_in_m00_and_visible_in_m01():
    record = httpx.get(CORE + "/api/v1/modules/M03").json()
    assert record["state"] == "running" and record["health"]["status"] == "ok" and record["issues"] == []
    owners = {c["name"]: c["owner"] for c in httpx.get(CORE + "/api/v1/contracts").json()["contracts"]}
    assert sorted(k for k, v in owners.items() if v == "M03") == sorted(SCHEMAS)
    # other modules are located through M00's registry (no hard-coded hosts of other modules: ARCH004)
    base = {mid: httpx.get(f"{CORE}/api/v1/modules/{mid}").json()["manifest"]["runtime"]["base_url"] for mid in ("M01", "M02")}
    overview = httpx.get(base["M01"] + "/api/v1/overview").json()
    m03 = next(m for m in overview["modules"] if m["id"] == "M03")
    assert m03["visual_status"] == "HEALTHY", m03
    portal = httpx.get(base["M02"] + "/api/v1/portal").json()  # M02 unchanged: its document functions are not integrated
    assert portal["availability_checked"] is True and portal["summary"]["available"] == 0
    assert httpx.get(CORE + "/api/v1/integration/safety").json()["mode"] == "fail_closed"
    EVIDENCE.update(m00_record={k: record[k] for k in ("state", "health", "source", "issues")},
                    m01_visual_status=m03["visual_status"], m02_summary=portal["summary"])


@pytest.mark.skipif(PHASE != "outage", reason="phase outage only")
def test_phase_outage_m03_keeps_serving_without_m00():
    c = checks()
    assert c["core"] == "degraded" and c["database"] == "ok"
    assert httpx.get(BASE + "/health/live").json()["status"] == "ok"
    assert httpx.get(BASE + "/api/v1/documents").status_code == 200
    EVIDENCE["outage_checks"] = c
