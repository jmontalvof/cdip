"""Security of the RESOLVED Compose project (root file + included per-module files)."""

import json
import subprocess
from pathlib import Path

import pytest

from cdip_core.config import CDIP_PORT_RANGE, assert_owned_resource_name

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def project() -> dict:
    out = subprocess.run(["docker", "compose", "-p", "cdip", "-f", str(REPO / "docker-compose.yml"), "config", "--format", "json"],
                         capture_output=True, text=True, check=True, cwd=REPO)
    return json.loads(out.stdout)


def test_expected_services_only(project):
    assert sorted(project["services"]) == ["cdip-core", "cdip-m01", "cdip-m02", "cdip-m03", "cdip-m03-db", "cdip-m04", "cdip-m05", "cdip-m07", "cdip-m14", "cdip-ollama", "cdip-pg"]  # CR-0004/6/7
    assert project["name"] == "cdip"


def test_every_service_is_hardened_and_cdip_owned(project):
    for name, svc in project["services"].items():
        assert_owned_resource_name(name)
        assert_owned_resource_name(svc["container_name"])
        if name == "cdip-m03-db":  # official PostgreSQL image, pinned by digest (D1)
            assert svc["image"].startswith("postgres:16-alpine@sha256:")
        elif name == "cdip-pg":  # shared data infrastructure (ADR-021), pinned by digest
            assert svc["image"].startswith("pgvector/pgvector:0.8.0-pg16@sha256:")
        elif name == "cdip-ollama":  # shared local inference runtime (ADR-023), pinned by digest, models read-only
            assert svc["image"].startswith("ollama/ollama:0.9.6@sha256:")
            assert [v["read_only"] for v in svc["volumes"]] == [True] and not svc.get("ports")
        else:
            assert svc["image"].startswith("cdip-")
        assert svc.get("read_only") is True and "ALL" in svc.get("cap_drop", [])
        assert "no-new-privileges:true" in svc.get("security_opt", [])
        assert not svc.get("privileged") and svc.get("network_mode") is None
        limits = svc["deploy"]["resources"]["limits"]
        assert limits.get("memory") and limits.get("cpus") and limits.get("pids")
        for mount in svc.get("volumes", []):
            assert "docker.sock" not in json.dumps(mount)
        expected_nets = {"cdip-m03": {"cdip-net", "cdip-m03-internal"}, "cdip-m03-db": {"cdip-m03-internal"},
                         "cdip-pg": {"cdip-data-internal"}, "cdip-m14": {"cdip-net", "cdip-data-internal"},
                         "cdip-m04": {"cdip-net", "cdip-data-internal"},
                         "cdip-m05": {"cdip-net", "cdip-data-internal", "cdip-ai-internal"},
                         "cdip-m07": {"cdip-net", "cdip-data-internal", "cdip-ai-internal"},
                         "cdip-ollama": {"cdip-ai-internal"}}
        assert set(svc["networks"]) == expected_nets.get(name, {"cdip-net"})
        for port in svc.get("ports", []):
            assert port["host_ip"] == "127.0.0.1" and int(port["published"]) in CDIP_PORT_RANGE


def test_ports_assigned_and_unique(project):
    published = {name: [int(p["published"]) for p in svc.get("ports", [])] for name, svc in project["services"].items()}
    assert published == {"cdip-core": [17000], "cdip-m01": [17001], "cdip-m02": [17002], "cdip-m03": [], "cdip-m03-db": [], "cdip-m04": [], "cdip-m05": [], "cdip-m07": [], "cdip-m14": [], "cdip-ollama": [], "cdip-pg": []}


def test_networks_are_cdip_only(project):
    names = {net["name"] for net in project["networks"].values()}
    assert names == {"cdip-net", "cdip-m03-internal", "cdip-data-internal", "cdip-ai-internal"}
    for net in project["networks"].values():
        assert not net.get("external")
        if net["name"] in ("cdip-m03-internal", "cdip-data-internal", "cdip-ai-internal"):
            assert net.get("internal") is True, "M03's database network must not route outside CDIP"


def test_volumes_are_cdip_owned_and_not_external(project):
    assert sorted(v["name"] for v in project.get("volumes", {}).values()) == ["cdip-m03-blobs", "cdip-m03-db-data", "cdip-m04-data", "cdip-ollama-models", "cdip-pg-data"]
    for vol in project["volumes"].values():
        assert_owned_resource_name(vol["name"])
        assert not vol.get("external")


def test_secrets_come_from_ignored_local_files(project):
    for secret in project.get("secrets", {}).values():
        path = Path(secret["file"])
        assert path.is_relative_to(REPO / "secrets")
        assert subprocess.run(["git", "-C", str(REPO), "check-ignore", "-q", str(path)]).returncode == 0
    for svc in project["services"].values():
        for key in svc.get("environment", {}):
            assert "TOKEN" not in key or key.endswith("_FILE")


def test_m01_does_not_depend_on_core_startup(project):
    assert "depends_on" not in project["services"]["cdip-m01"], "M01 must start even if M00 is down"


def test_m02_is_independent_of_core_and_dashboard(project):
    svc = project["services"]["cdip-m02"]
    assert "depends_on" not in svc, "M02 must start even if M00 or M01 are down"
    assert svc["environment"]["CDIP_M02_CORE_URL"] == "http://cdip-core:8000"
    assert not any("m01" in str(v).lower() for v in svc["environment"].values()), "M02 must not reference M01"


def test_m03_is_isolated_and_writes_are_not_configurable(project):
    app, db = project["services"]["cdip-m03"], project["services"]["cdip-m03-db"]
    assert "depends_on" not in app and "depends_on" not in db, "M03 must start even if its database or M00 is down"
    assert not app.get("ports") and not db.get("ports"), "D4: no host ports for M03"
    assert app["environment"]["CDIP_M03_DB_HOST"] == "cdip-m03-db"
    assert not any("INGESTION" in k or "UPLOAD" in k for k in app["environment"]), "write policy is code, not configuration"
    assert app["environment"]["CDIP_M03_IAM_URL"] == "http://cdip-m14:8000"  # CR-0007: identity from M14
    assert {k: app["environment"][k] for k in ("CDIP_M03_MAX_DOCUMENT_BYTES", "CDIP_M03_STORAGE_QUOTA_BYTES",
                                                 "CDIP_M03_RETENTION_DAYS")} == {
        "CDIP_M03_MAX_DOCUMENT_BYTES": "0", "CDIP_M03_STORAGE_QUOTA_BYTES": "21474836480",  # CR-0009: no fixed file size
        "CDIP_M03_RETENTION_DAYS": "30"}
    assert db["user"] == "70:70" and "PASSWORD" not in "".join(k for k in db["environment"] if not k.endswith("_FILE"))
    for svc in (project["services"]["cdip-m01"], project["services"]["cdip-m02"]):
        assert "cdip-m03-internal" not in svc["networks"], "no other module can reach M03's database"
