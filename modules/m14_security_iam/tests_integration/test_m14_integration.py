"""M14 integration tests with a REAL PostgreSQL (scripts/cdip_db_integration.sh m14_security_iam)."""

from __future__ import annotations

import os
import time
from pathlib import Path

import asyncpg
import asyncio
import pytest
from fastapi.testclient import TestClient

from cdip_identity.app import create_app
from cdip_identity.config import IdentitySettings

SECRETS = Path(os.environ.get("IT_SECRETS", "/run/secrets"))
HOST = os.environ.get("IT_DB_HOST", "cdip-it-pg")
SVC = "servicio-de-prueba-" + "x" * 30
ADMIN_PW = "AdminInicial2026"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    tokens = tmp_path_factory.mktemp("tok")
    (tokens / "cdip_service_token_m02").write_text(SVC)
    s = IdentitySettings(environment="test", db_host=HOST, db_password=(SECRETS / "cdip_m14_db_password").read_text().strip(),
                         core_poll_interval_s=0, service_identities_dir=tokens, admin_initial_password=ADMIN_PW,
                         max_failed_logins=3, lockout_s=60, session_idle_s=60, session_ttl_s=300)
    with TestClient(create_app(s)) as c:
        deadline = time.time() + 30
        while time.time() < deadline and c.get("/health/ready").json()["status"] != "ok":
            time.sleep(0.5)
        assert c.get("/health/ready").json()["status"] == "ok", c.get("/health/ready").json()
        yield c


S = {"Authorization": f"Bearer {SVC}"}


def login(c, user, pw):
    return c.post("/api/v1/auth/login", json={"username": user, "password": pw}, headers=S)


def bearer(tok):
    return {"Authorization": f"Bearer {tok}"}


def test_initial_administrator_login_and_introspection(client):
    r = login(client, "admin", ADMIN_PW)
    assert r.status_code == 200, r.text
    tok = r.json()["token"]
    assert r.json()["user"]["role"] == "ADMINISTRADOR" and "password" not in r.text
    info = client.post("/api/v1/auth/introspect", json={"token": tok}, headers=S).json()
    assert info["active"] and info["kind"] == "user" and info["role"] == "ADMINISTRADOR"
    assert info["subject"] == f"user:{info['user_id']}"
    assert client.post("/api/v1/auth/introspect", json={"token": "nope"}, headers=S).json() == {"active": False}
    me = client.get("/api/v1/users/me", headers=bearer(tok)).json()
    assert me["username"] == "admin"


def test_wrong_password_and_lockout(client):
    admin = login(client, "admin", ADMIN_PW).json()["token"]
    client.post("/api/v1/users", json={"username": "bloqueo", "role": "USUARIO", "password": "Bloqueo2026x"}, headers=bearer(admin))
    for _ in range(3):
        assert login(client, "bloqueo", "mala").json()["error"]["code"] == "invalid_credentials"
    r = login(client, "bloqueo", "Bloqueo2026x")  # correct password but locked
    assert r.status_code == 423 and r.json()["error"]["code"] == "account_locked"
    users = {u["username"]: u for u in client.get("/api/v1/users", headers=bearer(admin)).json()["items"]}
    assert users["bloqueo"]["locked"] is True
    client.patch(f"/api/v1/users/{users['bloqueo']['id']}", json={"unlock": True}, headers=bearer(admin))
    assert login(client, "bloqueo", "Bloqueo2026x").status_code == 200
    assert login(client, "noexiste", "loquesea").json()["error"]["code"] == "invalid_credentials"  # same answer


def test_roles_and_user_administration(client):
    admin = login(client, "admin", ADMIN_PW).json()["token"]
    r = client.post("/api/v1/users", json={"username": "ana.garcia", "display_name": "Ana García", "role": "USUARIO",
                                            "password": "AnaSegura2026"}, headers=bearer(admin))
    assert r.status_code == 201 and r.json()["role"] == "USUARIO"
    assert client.post("/api/v1/users", json={"username": "ana.garcia", "role": "USUARIO", "password": "AnaSegura2026"},
                       headers=bearer(admin)).json()["error"]["code"] == "username_taken"
    assert client.post("/api/v1/users", json={"username": "debil", "role": "USUARIO", "password": "corta"},
                       headers=bearer(admin)).json()["error"]["code"] == "weak_password"
    ana = login(client, "ana.garcia", "AnaSegura2026").json()["token"]
    assert client.get("/api/v1/users", headers=bearer(ana)).status_code == 403       # USUARIO is not admin
    assert client.post("/api/v1/users", json={"username": "x.y", "role": "ADMINISTRADOR", "password": "Escalar2026x"},
                       headers=bearer(ana)).status_code == 403
    assert client.get("/api/v1/stats", headers=bearer(ana)).status_code == 403
    stats = client.get("/api/v1/stats", headers=S).json()                            # service identity (M01)
    assert stats["users"]["ADMINISTRADOR"] >= 1 and stats["users"]["USUARIO"] >= 1


def test_last_administrator_cannot_be_removed(client):
    admin = login(client, "admin", ADMIN_PW).json()["token"]
    me = client.get("/api/v1/users/me", headers=bearer(admin)).json()
    r = client.patch(f"/api/v1/users/{me['user_id']}", json={"role": "USUARIO"}, headers=bearer(admin))
    assert r.status_code == 409 and r.json()["error"]["code"] == "last_administrator"


def test_logout_password_change_and_deactivation_revoke_sessions(client):
    admin = login(client, "admin", ADMIN_PW).json()["token"]
    client.post("/api/v1/users", json={"username": "bea", "role": "USUARIO", "password": "BeaSegura2026"}, headers=bearer(admin))
    s1, s2 = login(client, "bea", "BeaSegura2026").json()["token"], login(client, "bea", "BeaSegura2026").json()["token"]
    assert client.post("/api/v1/users/me/password", json={"current_password": "mal", "new_password": "BeaNueva2026x"},
                       headers=bearer(s1)).status_code == 403
    assert client.post("/api/v1/users/me/password", json={"current_password": "BeaSegura2026", "new_password": "BeaNueva2026x"},
                       headers=bearer(s1)).json() == {"changed": True}
    intro = lambda t: client.post("/api/v1/auth/introspect", json={"token": t}, headers=S).json()["active"]
    assert intro(s1) is True and intro(s2) is False            # other sessions closed
    assert client.post("/api/v1/auth/logout", headers=bearer(s1)).status_code == 200
    assert intro(s1) is False
    s3 = login(client, "bea", "BeaNueva2026x").json()["token"]
    bea_id = client.get("/api/v1/users/me", headers=bearer(s3)).json()["user_id"]
    client.patch(f"/api/v1/users/{bea_id}", json={"active": False}, headers=bearer(admin))
    assert intro(s3) is False and login(client, "bea", "BeaNueva2026x").status_code == 401


def test_idle_sessions_expire(client):
    tok = login(client, "admin", ADMIN_PW).json()["token"]

    async def age():
        c = await asyncpg.connect(host=HOST, user="cdip_m14_app", password=(SECRETS / "cdip_m14_db_password").read_text().strip(),
                                  database="cdip_m14", server_settings={"search_path": "cdip_m14"})
        try:
            import hashlib
            await c.execute("UPDATE sessions SET last_seen_at = now() - interval '2 minutes' WHERE token_hash = $1",
                            hashlib.sha256(tok.encode()).hexdigest())
        finally:
            await c.close()
    asyncio.run(age())
    assert client.post("/api/v1/auth/introspect", json={"token": tok}, headers=S).json() == {"active": False}


def test_audit_trail_is_recorded_and_append_only(client):
    admin = login(client, "admin", ADMIN_PW).json()["token"]
    client.post("/api/v1/audit", json={"actor": "user:x", "action": "document.downloaded", "target": "doc", "outcome": "ok"}, headers=S)
    items = client.get("/api/v1/audit?limit=200", headers=bearer(admin)).json()["items"]
    actions = {(i["action"], i["outcome"]) for i in items}
    assert ("auth.login", "ok") in actions and ("auth.login", "denied") in actions and ("user.created", "ok") in actions
    assert any(i["source_module"] == "M02" and i["action"] == "document.downloaded" for i in items)
    used = [ADMIN_PW, "Bloqueo2026x", "AnaSegura2026", "BeaSegura2026", "BeaNueva2026x", "mala"]
    dump = str(items)
    assert not any(pw in dump for pw in used)  # no password value is ever audited

    async def tamper():
        c = await asyncpg.connect(host=HOST, user="cdip_m14_app", password=(SECRETS / "cdip_m14_db_password").read_text().strip(),
                                  database="cdip_m14", server_settings={"search_path": "cdip_m14"})
        try:
            with pytest.raises(asyncpg.RaiseError):
                await c.execute("DELETE FROM audit_log")
            hashes = await c.fetch("SELECT password_hash FROM users")
            assert all(h["password_hash"].startswith("scrypt$") for h in hashes)
            with pytest.raises(asyncpg.PostgresError):
                await asyncpg.connect(host=HOST, user="cdip_m14_app",
                                      password=(SECRETS / "cdip_m14_db_password").read_text().strip(), database="postgres")  # no CONNECT outside its own DB
        finally:
            await c.close()
    asyncio.run(tamper())
