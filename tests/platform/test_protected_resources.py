"""Protection of resources that belong to other platforms (COP, CDR, ARIS, Langfuse, Jenkins, k3s...)."""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from cdip_core.config import CDIP_PORT_RANGE, assert_owned_resource_name

REPO = Path(__file__).resolve().parents[2]
COMPOSE = yaml.safe_load((REPO / "docker-compose.yml").read_text())

# Commands that could affect resources outside CDIP. They must never appear in CDIP scripts/config.
FORBIDDEN_COMMANDS = [
    r"docker\s+(system|volume|network|container|image|builder)\s+prune",
    r"docker\s+(rm|stop|kill|restart)\s+[^\n]*\$\(\s*docker\s+(ps|container\s+ls)",
    r"docker\s+(container\s+)?(rm|rmi|stop|kill|restart|pause)\s+(-\S+\s+)*(?!cdip-)[a-z0-9$]",
    r"docker\s+network\s+(rm|disconnect)\s+(?!cdip-)",
    r"docker\s+volume\s+rm\s+(?!cdip-)",
    r"docker\s+compose\s+(?![^\n]*-p\s+cdip)[^\n]*down\s+[^\n]*(-v|--volumes|--rmi)",
    r"kubectl\s+(delete|apply|patch|scale|drain|cordon)",
    r"\bk3s\b[^\n]*(kill|uninstall)",
    r"systemctl\s+(stop|restart|disable)\s+(docker|containerd|k3s)",
    r"rm\s+-rf\s+/opt/(?!cdip)",
]
SCANNED_SUFFIXES = {".sh", ".py", ".yml", ".yaml", ".toml", ".cfg", ".ini", ".mk", ""}
SELF = Path(__file__).resolve()


def _repo_files():
    for path in REPO.rglob("*"):
        parts = set(path.relative_to(REPO).parts)
        if path.is_file() and not parts & {".git", ".venv", "__pycache__", ".pytest_cache", "node_modules"}:
            yield path


def scan_for_forbidden(text: str) -> list[str]:
    return [p for p in FORBIDDEN_COMMANDS if re.search(p, text)]


# ---------------------------------------------------------------- compose (static)
def test_compose_project_and_resource_names_are_cdip_owned():
    assert COMPOSE["name"] == "cdip"
    for svc_name, svc in COMPOSE["services"].items():
        assert_owned_resource_name(svc_name)
        assert_owned_resource_name(svc["container_name"])
        assert svc["image"].startswith("cdip-")
    for net_name, net in COMPOSE.get("networks", {}).items():
        assert_owned_resource_name(net.get("name", net_name))
        assert not net.get("external"), "CDIP must not join external networks"
    for vol_name, vol in (COMPOSE.get("volumes") or {}).items():
        assert_owned_resource_name((vol or {}).get("name", vol_name))
        assert not (vol or {}).get("external")


def test_compose_ports_bind_loopback_in_cdip_range():
    for svc in COMPOSE["services"].values():
        for port in svc.get("ports", []):
            host_ip, host_port, _ = str(port).split(":")
            assert host_ip == "127.0.0.1"
            assert int(host_port) in CDIP_PORT_RANGE


def test_compose_has_no_privileged_access_to_host():
    for svc in COMPOSE["services"].values():
        assert not svc.get("privileged")
        assert svc.get("network_mode") not in ("host",)
        assert svc.get("pid") != "host" and svc.get("ipc") != "host"
        mounts = " ".join(map(str, svc.get("volumes", [])))
        assert "docker.sock" not in mounts and "/opt/" not in mounts and "/var/lib" not in mounts
        assert svc.get("read_only") is True
        assert "ALL" in svc.get("cap_drop", [])
        assert "no-new-privileges:true" in svc.get("security_opt", [])
        limits = svc["deploy"]["resources"]["limits"]
        assert limits["memory"] and limits["cpus"] and limits["pids"]


def test_compose_ports_do_not_collide_with_known_foreign_ports():
    # Ports observed in use by other platforms during the initial audit (see PROTECTED_RESOURCES.md).
    foreign = {3000, 3100, 5432, 8001, 8002, 8080, 50000, 6443, 10250} | set(range(18000, 18200)) | set(range(19000, 19100))
    for svc in COMPOSE["services"].values():
        for port in svc.get("ports", []):
            assert int(str(port).split(":")[1]) not in foreign


# ---------------------------------------------------------------- repository scan
def test_no_destructive_global_commands_in_repository():
    offenders = []
    for path in _repo_files():
        if path.resolve() == SELF or path.suffix not in SCANNED_SUFFIXES:
            continue
        hits = scan_for_forbidden(path.read_text(encoding="utf-8", errors="ignore"))
        if hits:
            offenders.append((str(path.relative_to(REPO)), hits))
    assert offenders == []


@pytest.mark.parametrize("cmd", [
    "docker system prune -af",
    "docker volume prune -f",
    "docker rm -f $(docker ps -aq)",
    "docker stop aris-core-hub",
    "docker rm -f cdr-m01",
    "docker container restart langfuse-web-1",
    "docker network rm cdr-core-net",
    "docker compose down -v",
    "kubectl delete ns argo",
    "rm -rf /opt/cdr",
])
def test_scanner_detects_destructive_commands(cmd):
    assert scan_for_forbidden(cmd)


@pytest.mark.parametrize("cmd", ["docker stop cdip-core", "docker rm -f cdip-core", "docker compose -p cdip down", "docker ps -a", "rm -rf /opt/cdip/.pytest_cache"])
def test_scanner_allows_scoped_commands(cmd):
    assert not scan_for_forbidden(cmd)


def test_no_references_to_foreign_project_paths_or_secrets():
    pattern = re.compile(r"/opt/(aris|aris-data|cdr|compose|data|ia-platform)\b|/home/[^/\s]+/cdr\b")
    offenders = []
    for path in _repo_files():
        if path.resolve() == SELF or path.suffix not in SCANNED_SUFFIXES:
            continue
        if pattern.search(path.read_text(encoding="utf-8", errors="ignore")):
            offenders.append(str(path.relative_to(REPO)))
    assert offenders == []


# ---------------------------------------------------------------- live daemon (read-only)
@pytest.mark.docker
@pytest.mark.skipif(not os.environ.get("CDIP_PROTECTED_BASELINE"), reason="set CDIP_PROTECTED_BASELINE=<snapshot dir>")
def test_foreign_docker_resources_unchanged_since_baseline():
    result = subprocess.run(["bash", str(REPO / "scripts/protected_resources_check.sh"), "compare",
                             os.environ["CDIP_PROTECTED_BASELINE"]], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
