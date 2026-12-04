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
    assert sorted(project["services"]) == ["cdip-core", "cdip-m01", "cdip-m02"]  # M02 added by CR-0004
    assert project["name"] == "cdip"


def test_every_service_is_hardened_and_cdip_owned(project):
    for name, svc in project["services"].items():
        assert_owned_resource_name(name)
        assert_owned_resource_name(svc["container_name"])
        assert svc["image"].startswith("cdip-")
        assert svc.get("read_only") is True and "ALL" in svc.get("cap_drop", [])
        assert "no-new-privileges:true" in svc.get("security_opt", [])
        assert not svc.get("privileged") and svc.get("network_mode") is None
        limits = svc["deploy"]["resources"]["limits"]
        assert limits.get("memory") and limits.get("cpus") and limits.get("pids")
        for mount in svc.get("volumes", []):
            assert "docker.sock" not in json.dumps(mount)
        assert set(svc["networks"]) == {"cdip-net"}
        for port in svc.get("ports", []):
            assert port["host_ip"] == "127.0.0.1" and int(port["published"]) in CDIP_PORT_RANGE


def test_ports_assigned_and_unique(project):
    published = {name: [int(p["published"]) for p in svc.get("ports", [])] for name, svc in project["services"].items()}
    assert published == {"cdip-core": [17000], "cdip-m01": [17001], "cdip-m02": [17002]}


def test_networks_are_cdip_only(project):
    for net in project["networks"].values():
        assert net["name"] == "cdip-net" and not net.get("external")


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
