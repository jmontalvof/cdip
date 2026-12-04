"""M14 identity service: users, password hashing, sessions, service identities, introspection and audit."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import IdentitySettings
from .db import Database

log = logging.getLogger("cdip.identity")
USERNAME_RE = re.compile(r"^[a-z][a-z0-9._-]{2,31}$")
SERVICE_TOKEN_RE = re.compile(r"^cdip_service_token_(m\d\d)$")
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1


class AuthError(Exception):
    def __init__(self, status: int, code: str, detail: str | None = None):
        super().__init__(code)
        self.status, self.code, self.detail = status, code, detail


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if dt else None


# ---------------------------------------------------------------- passwords (scrypt, stdlib)
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, maxmem=64 * 1024 * 1024, dklen=32)
    b64 = lambda b: base64.b64encode(b).decode()
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${b64(salt)}${b64(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        if algo != "scrypt":
            return False
        calc = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                              maxmem=64 * 1024 * 1024, dklen=len(base64.b64decode(dk)))
        return hmac.compare_digest(calc, base64.b64decode(dk))
    except (ValueError, TypeError):
        return False


_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))  # equalises timing for unknown users


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def password_problem(password: str, min_len: int) -> str | None:
    if len(password) < min_len:
        return f"la contraseña debe tener al menos {min_len} caracteres"
    if len(password) > 256:
        return "la contraseña es demasiado larga"
    if not (re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]", password) and re.search(r"\d", password)):
        return "la contraseña debe combinar letras y números"
    return None


def user_dict(r: Any) -> dict[str, Any]:
    return {"id": str(r["id"]), "username": r["username"], "display_name": r["display_name"], "role": r["role"],
            "active": r["active"], "created_at": iso(r["created_at"]), "last_login_at": iso(r["last_login_at"]),
            "locked": bool(r["locked_until"] and r["locked_until"] > now())}


class IdentityService:
    def __init__(self, settings: IdentitySettings, db: Database):
        self.settings, self.db = settings, db
        self.services: dict[str, str] = {}
        self.counters = {"logins_ok": 0, "logins_failed": 0, "introspections": 0, "lockouts": 0}

    # ---------------------------------------------------------------- service identities
    def load_service_tokens(self) -> int:
        loaded = {}
        d = self.settings.service_identities_dir
        if d.is_dir():
            for p in d.iterdir():
                m = SERVICE_TOKEN_RE.match(p.name)
                if m:
                    tok = p.read_text(encoding="utf-8").strip()
                    if len(tok) >= 32:
                        loaded[token_hash(tok)] = f"service:{m.group(1)}"
        self.services = loaded
        return len(loaded)

    def service_of(self, bearer: str | None) -> str:
        if not bearer:
            raise AuthError(401, "unauthenticated")
        sub = self.services.get(token_hash(bearer))
        if sub is None:
            raise AuthError(401, "invalid_service_credentials")
        return sub

    # ---------------------------------------------------------------- audit
    async def audit(self, actor: str, action: str, outcome: str, target: str = "", cid: str = "",
                    source: str = "M14", detail: dict | None = None, conn=None) -> None:
        q = ("INSERT INTO audit_log (actor, action, target, outcome, source_module, correlation_id, detail) "
             "VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)")
        args = (actor, action, target, outcome, source, cid, json.dumps(detail or {}, ensure_ascii=False))
        if conn is not None:
            await conn.execute(q, *args)
        else:
            async with self.db.tx() as c:
                await c.execute(q, *args)

    # ---------------------------------------------------------------- bootstrap
    async def ensure_admin(self) -> str:
        s = self.settings
        async with self.db.tx() as conn:
            n = await conn.fetchval("SELECT count(*) FROM users WHERE role = 'ADMINISTRADOR' AND active")
            if n:
                return "present"
            if s.admin_initial_password is None:
                log.error("no active administrator and no initial password configured")
                return "missing"
            await conn.execute("INSERT INTO users (id, username, display_name, role, password_hash) "
                               "VALUES ($1, $2, 'Administrador', 'ADMINISTRADOR', $3) ON CONFLICT (username) DO NOTHING",
                               uuid.uuid4(), s.admin_username, hash_password(s.admin_initial_password.get_secret_value()))
            await self.audit("system:bootstrap", "user.created", "ok", s.admin_username, conn=conn,
                             detail={"role": "ADMINISTRADOR", "reason": "administrador inicial"})
            return "created"

    # ---------------------------------------------------------------- login / sessions
    async def login(self, username: str, password: str, client: str, cid: str) -> dict[str, Any]:
        """Failed attempts, lockouts and their audit records are COMMITTED before the error is returned
        (raising inside the transaction would roll them back and disable the lockout)."""
        s, ts = self.settings, now()
        uname = (username or "").strip().lower()
        failure: AuthError | None = None
        result: dict[str, Any] | None = None
        async with self.db.tx() as conn:
            u = await conn.fetchrow("SELECT * FROM users WHERE username = $1 FOR UPDATE", uname) if USERNAME_RE.match(uname) else None
            if u is None:
                verify_password(password, _DUMMY_HASH)
                await self.audit(f"anon:{uname[:32]}", "auth.login", "denied", uname[:32], cid, detail={"reason": "unknown_user"}, conn=conn)
                failure = AuthError(401, "invalid_credentials")
            elif u["locked_until"] and u["locked_until"] > ts:
                await self.audit(f"user:{u['id']}", "auth.login", "denied", uname, cid, detail={"reason": "locked"}, conn=conn)
                failure = AuthError(423, "account_locked", iso(u["locked_until"]))
            elif not u["active"] or not verify_password(password, u["password_hash"]):
                failed = u["failed_attempts"] + 1
                locked = ts + timedelta(seconds=s.lockout_s) if failed >= s.max_failed_logins else None
                await conn.execute("UPDATE users SET failed_attempts = $2, locked_until = $3 WHERE id = $1",
                                   u["id"], 0 if locked else failed, locked)
                if locked:
                    self.counters["lockouts"] += 1
                await self.audit(f"user:{u['id']}", "auth.login", "denied", uname, cid,
                                 detail={"reason": "inactive" if not u["active"] else "bad_password", "locked": bool(locked)}, conn=conn)
                failure = AuthError(401, "invalid_credentials")
            else:
                token = secrets.token_urlsafe(32)
                await conn.execute("UPDATE users SET failed_attempts = 0, locked_until = NULL, last_login_at = $2 WHERE id = $1", u["id"], ts)
                await conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at, client) VALUES ($1, $2, $3, $4)",
                                   token_hash(token), u["id"], ts + timedelta(seconds=s.session_ttl_s), client[:64])
                await self.audit(f"user:{u['id']}", "auth.login", "ok", uname, cid, detail={"client": client[:64]}, conn=conn)
                result = {"token": token, "expires_at": iso(ts + timedelta(seconds=s.session_ttl_s)), "user": user_dict(u)}
        if failure is not None:
            self.counters["logins_failed"] += 1
            raise failure
        self.counters["logins_ok"] += 1
        return result

    async def _session(self, conn, token: str):
        ts = now()
        r = await conn.fetchrow(
            "SELECT s.*, u.username, u.display_name, u.role, u.active FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = $1", token_hash(token))
        if (r is None or r["revoked_at"] is not None or r["expires_at"] <= ts or not r["active"]
                or r["last_seen_at"] + timedelta(seconds=self.settings.session_idle_s) <= ts):
            return None
        if (ts - r["last_seen_at"]).total_seconds() > 30:
            await conn.execute("UPDATE sessions SET last_seen_at = $2 WHERE token_hash = $1", token_hash(token), ts)
        return r

    async def introspect(self, token: str | None) -> dict[str, Any]:
        self.counters["introspections"] += 1
        if not token:
            return {"active": False}
        svc = self.services.get(token_hash(token))
        if svc:
            return {"active": True, "kind": "service", "subject": svc, "role": "SERVICIO", "user_id": None,
                    "username": svc, "display_name": svc, "expires_at": None}
        async with self.db.tx() as conn:
            r = await self._session(conn, token)
        if r is None:
            return {"active": False}
        return {"active": True, "kind": "user", "subject": f"user:{r['user_id']}", "user_id": str(r["user_id"]),
                "username": r["username"], "display_name": r["display_name"], "role": r["role"],
                "expires_at": iso(r["expires_at"])}

    async def require_user(self, token: str | None, admin: bool = False) -> dict[str, Any]:
        info = await self.introspect(token)
        if not info["active"] or info["kind"] != "user":
            raise AuthError(401, "unauthenticated")
        if admin and info["role"] != "ADMINISTRADOR":
            raise AuthError(403, "forbidden")
        return info

    async def logout(self, token: str, cid: str) -> None:
        async with self.db.tx() as conn:
            r = await conn.fetchrow("UPDATE sessions SET revoked_at = now() WHERE token_hash = $1 AND revoked_at IS NULL "
                                    "RETURNING user_id", token_hash(token))
            if r:
                await self.audit(f"user:{r['user_id']}", "auth.logout", "ok", "", cid, conn=conn)

    # ---------------------------------------------------------------- users
    async def change_own_password(self, info: dict, current: str, new: str, token: str, cid: str) -> None:
        problem = password_problem(new, self.settings.min_password_length)
        if problem:
            raise AuthError(422, "weak_password", problem)
        denied = False
        async with self.db.tx() as conn:
            u = await conn.fetchrow("SELECT * FROM users WHERE id = $1 FOR UPDATE", uuid.UUID(info["user_id"]))
            if not verify_password(current, u["password_hash"]):
                await self.audit(info["subject"], "user.password_change", "denied", u["username"], cid, conn=conn)
                denied = True  # committed before raising
        if denied:
            raise AuthError(403, "invalid_credentials")
        async with self.db.tx() as conn:
            u = await conn.fetchrow("SELECT * FROM users WHERE id = $1 FOR UPDATE", uuid.UUID(info["user_id"]))
            await conn.execute("UPDATE users SET password_hash = $2, updated_at = now() WHERE id = $1", u["id"], hash_password(new))
            # every other session of this user is closed
            await conn.execute("UPDATE sessions SET revoked_at = now() WHERE user_id = $1 AND token_hash <> $2 AND revoked_at IS NULL",
                               u["id"], token_hash(token))
            await self.audit(info["subject"], "user.password_change", "ok", u["username"], cid, conn=conn)

    async def list_users(self) -> list[dict]:
        async with self.db.acquire() as conn:
            return [user_dict(r) for r in await conn.fetch("SELECT * FROM users ORDER BY username")]

    async def create_user(self, admin: dict, username: str, display_name: str, role: str, password: str, cid: str) -> dict:
        uname = (username or "").strip().lower()
        if not USERNAME_RE.match(uname):
            raise AuthError(422, "invalid_username", "3–32 caracteres: minúsculas, números, punto, guion o guion bajo")
        if role not in ("ADMINISTRADOR", "USUARIO"):
            raise AuthError(422, "invalid_role")
        problem = password_problem(password, self.settings.min_password_length)
        if problem:
            raise AuthError(422, "weak_password", problem)
        display = (display_name or uname).strip()[:80] or uname
        async with self.db.tx() as conn:
            if await conn.fetchval("SELECT 1 FROM users WHERE username = $1", uname):
                raise AuthError(409, "username_taken")
            r = await conn.fetchrow("INSERT INTO users (id, username, display_name, role, password_hash) VALUES ($1,$2,$3,$4,$5) RETURNING *",
                                    uuid.uuid4(), uname, display, role, hash_password(password))
            await self.audit(admin["subject"], "user.created", "ok", uname, cid, detail={"role": role}, conn=conn)
            return user_dict(r)

    async def update_user(self, admin: dict, user_id: str, changes: dict, cid: str) -> dict:
        try:
            uid = uuid.UUID(user_id)
        except ValueError as exc:
            raise AuthError(404, "not_found") from exc
        async with self.db.tx() as conn:
            u = await conn.fetchrow("SELECT * FROM users WHERE id = $1 FOR UPDATE", uid)
            if u is None:
                raise AuthError(404, "not_found")
            sets, args = [], [uid]
            if "role" in changes:
                if changes["role"] not in ("ADMINISTRADOR", "USUARIO"):
                    raise AuthError(422, "invalid_role")
                args.append(changes["role"]); sets.append(f"role = ${len(args)}")
            if "active" in changes:
                args.append(bool(changes["active"])); sets.append(f"active = ${len(args)}")
            if "display_name" in changes:
                args.append(str(changes["display_name"]).strip()[:80] or u["username"]); sets.append(f"display_name = ${len(args)}")
            if "password" in changes:
                problem = password_problem(changes["password"], self.settings.min_password_length)
                if problem:
                    raise AuthError(422, "weak_password", problem)
                args.append(hash_password(changes["password"])); sets.append(f"password_hash = ${len(args)}")
                sets.append("failed_attempts = 0"); sets.append("locked_until = NULL")
            if changes.get("unlock"):
                sets.append("failed_attempts = 0"); sets.append("locked_until = NULL")
            if not sets:
                raise AuthError(422, "no_changes")
            demoting = (changes.get("role") == "USUARIO" or changes.get("active") is False) and u["role"] == "ADMINISTRADOR"
            if demoting:
                others = await conn.fetchval("SELECT count(*) FROM users WHERE role = 'ADMINISTRADOR' AND active AND id <> $1", uid)
                if not others:
                    raise AuthError(409, "last_administrator")
            r = await conn.fetchrow(f"UPDATE users SET {', '.join(sets)}, updated_at = now() WHERE id = $1 RETURNING *", *args)
            if changes.get("active") is False or "password" in changes or "role" in changes:
                await conn.execute("UPDATE sessions SET revoked_at = now() WHERE user_id = $1 AND revoked_at IS NULL", uid)
            await self.audit(admin["subject"], "user.updated", "ok", u["username"], cid,
                             detail={"fields": sorted(k for k in changes if k != "password") + (["password"] if "password" in changes else [])},
                             conn=conn)
            return user_dict(r)

    # ---------------------------------------------------------------- audit read / stats
    async def audit_events(self, limit: int, before: int | None) -> list[dict]:
        async with self.db.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM audit_log WHERE ($1::bigint IS NULL OR seq < $1) ORDER BY seq DESC LIMIT $2",
                                    before, limit)
        return [{"seq": r["seq"], "ts": iso(r["ts"]), "actor": r["actor"], "action": r["action"], "target": r["target"],
                 "outcome": r["outcome"], "source_module": r["source_module"], "correlation_id": r["correlation_id"],
                 "detail": json.loads(r["detail"]) if isinstance(r["detail"], str) else r["detail"]} for r in rows]

    async def stats(self) -> dict:
        async with self.db.acquire() as conn:
            users = {r["role"]: r["n"] for r in await conn.fetch("SELECT role, count(*) AS n FROM users WHERE active GROUP BY role")}
            sessions = await conn.fetchval("SELECT count(*) FROM sessions WHERE revoked_at IS NULL AND expires_at > now() "
                                           "AND last_seen_at > now() - make_interval(secs => $1)", self.settings.session_idle_s)
            locked = await conn.fetchval("SELECT count(*) FROM users WHERE locked_until > now()")
            denied = await conn.fetchval("SELECT count(*) FROM audit_log WHERE outcome = 'denied' AND ts > now() - interval '24 hours'")
        return {"generated_at": iso(now()), "users": {"ADMINISTRADOR": int(users.get("ADMINISTRADOR", 0)),
                                                       "USUARIO": int(users.get("USUARIO", 0))},
                "active_sessions": int(sessions), "locked_users": int(locked), "denied_last_24h": int(denied),
                "logins_ok": self.counters["logins_ok"], "logins_failed": self.counters["logins_failed"]}
