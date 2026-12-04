"""M14 unit tests (no database): password hashing, policy, service identities, configuration, endpoint protection,
contracts. Database-backed behaviour (login, sessions, lockout, roles, audit) is covered by
tests_integration/ against a real PostgreSQL (scripts/cdip_db_integration.sh m14_security_iam)."""

from __future__ import annotations

import glob
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from cdip_identity import __main__ as entrypoint
from cdip_identity.app import create_app
from cdip_identity.config import ConfigError, IdentitySettings
from cdip_identity.core_client import CLIENT_KEEPALIVE_EXPIRY_S
from cdip_identity.service import IdentityService, hash_password, password_problem, token_hash, verify_password

MODULE_DIR = Path(__file__).resolve().parents[1]
SVC = "s" * 40


def settings(tmp_path: Path, **kw) -> IdentitySettings:
    tokens = tmp_path / "secrets"
    tokens.mkdir(exist_ok=True)
    (tokens / "cdip_service_token_m02").write_text(SVC)
    (tokens / "cdip_service_token_m99x").write_text("ignored-not-a-module-name-xxxxxxxxxxxx")
    (tokens / "cdip_service_token_m04").write_text("short")  # too short: never accepted
    base = dict(environment="test", db_port=1, db_connect_timeout_s=0.3, core_poll_interval_s=0,
                service_identities_dir=tokens)
    base.update(kw)
    return IdentitySettings(**base)


def test_scrypt_hashes_are_salted_and_verifiable():
    h1, h2 = hash_password("Contraseña1234"), hash_password("Contraseña1234")
    assert h1 != h2 and h1.startswith("scrypt$16384$8$1$")
    assert verify_password("Contraseña1234", h1) and not verify_password("contraseña1234", h1)
    assert not verify_password("x", "md5$abc") and not verify_password("x", "garbage")
    t = time.perf_counter(); verify_password("x" * 12, h1); assert time.perf_counter() - t > 0.005  # deliberately slow


@pytest.mark.parametrize("pw,ok", [("corta1", False), ("sololetrasmuylarga", False), ("12345678901", False),
                                   ("Segura2026x", True), ("añoñoño2026", True), ("a1" * 200, False)])
def test_password_policy(pw, ok):
    assert (password_problem(pw, 10) is None) is ok


def test_service_identities_from_secret_files(tmp_path):
    svc = IdentityService(settings(tmp_path), db=None)
    assert svc.load_service_tokens() == 1
    assert svc.service_of(SVC) == "service:m02"
    with pytest.raises(Exception):
        svc.service_of("short")
    assert token_hash(SVC) in svc.services and SVC not in json.dumps(svc.services)  # only hashes kept


@pytest.mark.parametrize("env", [{"CDIP_M14_DB_HOST": "db.example.com"}, {"CDIP_M14_SESSION_IDLE_S": "90000", "CDIP_M14_SESSION_TTL_S": "3600"},
                                 {"CDIP_M14_ADMIN_USERNAME": "Admin!"}, {"CDIP_M14_UNKNOWN": "1"}, {"CDIP_M14_MIN_PASSWORD_LENGTH": "4"}])
def test_configuration_is_fail_closed(env):
    with pytest.raises(ConfigError):
        IdentitySettings.from_env(env)


def test_endpoints_require_credentials_even_without_database(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as c:
        for method, path, body in [("POST", "/api/v1/auth/login", {"username": "admin", "password": "x"}),
                                   ("POST", "/api/v1/auth/introspect", {"token": "x"}),
                                   ("POST", "/api/v1/audit", {"actor": "a", "action": "x", "outcome": "ok"}),
                                   ("GET", "/api/v1/users", None), ("GET", "/api/v1/users/me", None),
                                   ("GET", "/api/v1/audit", None), ("GET", "/api/v1/stats", None),
                                   ("POST", "/api/v1/auth/logout", None)]:
            r = c.request(method, path, json=body)
            assert r.status_code == 401, (path, r.text)
            assert r.json()["error"]["message"][0].isupper()
        r = c.post("/api/v1/auth/login", json={"username": "admin", "password": "x"}, headers={"Authorization": "Bearer wrong"})
        assert r.json()["error"]["code"] == "invalid_service_credentials"
        # a valid service token reaches the database layer: honest 503 when it is down
        r = c.post("/api/v1/auth/login", json={"username": "admin", "password": "x"}, headers={"Authorization": f"Bearer {SVC}"})
        assert r.status_code == 503 and r.json()["error"]["code"] == "database_unavailable"
        # service identities introspect as SERVICIO without touching the database
        r = c.post("/api/v1/auth/introspect", json={"token": SVC}, headers={"Authorization": f"Bearer {SVC}"})
        assert r.json()["subject"] == "service:m02" and r.json()["role"] == "SERVICIO"
        ready = c.get("/health/ready").json()
        assert ready["status"] == "degraded" and ready["checks"][0]["status"] == "down"
        assert c.get("/docs").status_code == 404  # no interactive API docs on the identity service
        assert c.get("/health/live").headers["Cache-Control"] == "no-store"


def test_keepalive_invariants():
    assert entrypoint.SERVER_KEEPALIVE_S > 5 and CLIENT_KEEPALIVE_EXPIRY_S < 5


def test_contracts_and_examples():
    schemas = {json.loads(Path(p).read_text())["x-cdip-contract"]["name"]: json.loads(Path(p).read_text())
               for p in glob.glob(str(MODULE_DIR / "contracts/iam/v1/*.schema.json"))}
    assert sorted(schemas) == ["iam.audit-event", "iam.introspection", "iam.stats", "iam.user"]
    for name, schema in schemas.items():
        Draft202012Validator.check_schema(schema)
        for p in sorted(glob.glob(str(MODULE_DIR / f"contracts/examples/{name}/*.json"))):
            ok = not list(Draft202012Validator(schema).iter_errors(json.loads(Path(p).read_text())))
            assert ok == Path(p).name.startswith("valid"), p
    assert "password" not in json.dumps(schemas["iam.user"]["properties"])
