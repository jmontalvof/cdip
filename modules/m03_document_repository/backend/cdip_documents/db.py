"""PostgreSQL access for M03 (own instance cdip-m03-db, own schema cdip_m03).

- The pool is created lazily and re-created in the background: M03 starts and serves health even when its
  database is down (no depends_on), and recovers by itself when it returns.
- Migrations are plain SQL files, applied in order under an advisory lock and recorded with their sha256;
  an applied migration whose file changed is a hard error (immutability).
- Every database failure becomes DatabaseUnavailable, mapped to HTTP 503 by the API.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import asyncpg

from .config import DocumentsSettings

log = logging.getLogger("cdip.documents")
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
SCHEMA = "cdip_m03"
_MIGRATION_LOCK = 0x4D3_0001


class DatabaseUnavailable(Exception):
    """The module database cannot be used right now."""


class MigrationError(Exception):
    """An applied migration no longer matches its file (migrations are immutable)."""


# Connection-level failures only (server down, shutdown, network). Storage errors never reach here as OSError:
# the blob store converts them to its own exception types first.
DB_ERRORS = (asyncpg.PostgresConnectionError, asyncpg.InterfaceError, asyncpg.CannotConnectNowError,
             asyncpg.exceptions.OperatorInterventionError, ConnectionError, OSError, asyncio.TimeoutError)


def migration_files() -> list[tuple[str, str, str]]:
    out = []
    for path in sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql")):
        sql = path.read_text(encoding="utf-8")
        out.append((path.stem, hashlib.sha256(sql.encode()).hexdigest(), sql))
    return out


class Database:
    def __init__(self, settings: DocumentsSettings):
        self.settings = settings
        self.pool: asyncpg.Pool | None = None
        self.last_error: str = "aún no conectada"
        self.migrated = False
        self._lock = asyncio.Lock()
        # Run on a fresh connection BEFORE the pool is published: state that must be in place when requests are served
        self.on_connect = None

    async def connect(self) -> bool:
        """Create the pool and apply migrations. Returns True when the database is usable."""
        async with self._lock:
            if self.pool is not None:
                return True
            s = self.settings
            try:
                pool = await asyncpg.create_pool(
                    host=s.db_host, port=s.db_port, database=s.db_name, user=s.db_user,
                    password=s.db_password.get_secret_value() if s.db_password else None,
                    min_size=1, max_size=s.db_pool_max, timeout=s.db_connect_timeout_s,
                    command_timeout=s.db_command_timeout_s, server_settings={"search_path": SCHEMA,
                                                                             "application_name": "cdip-m03"})
            except DB_ERRORS + (asyncpg.PostgresError,) as exc:
                self.last_error = type(exc).__name__
                return False
            try:
                await self._migrate(pool)
                if self.on_connect is not None:
                    async with pool.acquire() as conn:
                        await self.on_connect(conn)
            except ValueError as exc:  # invalid stored state: fail closed, never serve with wrong settings
                log.error("database state is invalid: %s", type(exc).__name__)
                self.last_error = "invalid stored settings"
                await pool.close()
                return False
            except MigrationError:
                await pool.close()
                raise
            except DB_ERRORS + (asyncpg.PostgresError,) as exc:
                self.last_error = type(exc).__name__
                await pool.close()
                return False
            self.pool, self.last_error = pool, ""
            log.info("database connected (schema %s)", SCHEMA)
            return True

    async def _migrate(self, pool: asyncpg.Pool) -> None:
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock($1)", _MIGRATION_LOCK)
                await conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY, "
                                   "checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())")
                applied = {r["version"]: r["checksum"] for r in await conn.fetch("SELECT version, checksum FROM schema_migrations")}
                for version, checksum, sql in migration_files():
                    if version in applied:
                        if applied[version] != checksum:
                            raise MigrationError(f"migration {version} changed after being applied")
                        continue
                    await conn.execute(sql)
                    await conn.execute("INSERT INTO schema_migrations (version, checksum) VALUES ($1, $2)", version, checksum)
                    log.info("migration applied: %s", version)
        self.migrated = True

    async def close(self) -> None:
        if self.pool is not None:
            await self.pool.close()
            self.pool = None

    async def _drop_pool(self, exc: BaseException) -> None:
        self.last_error = type(exc).__name__
        pool, self.pool = self.pool, None
        if pool is not None:
            pool.terminate()

    async def run_forever(self) -> None:
        """Background (re)connection loop."""
        while True:
            try:
                if self.pool is None:
                    await self.connect()
                elif not await self.ping():
                    pass
            except MigrationError:
                log.exception("migration integrity failure: database left unused")
                return
            except Exception:  # never let the loop die
                log.exception("database loop error")
            await asyncio.sleep(self.settings.db_retry_interval_s)

    async def ping(self) -> bool:
        if self.pool is None:
            return False
        try:
            async with self.pool.acquire(timeout=self.settings.db_connect_timeout_s) as conn:
                await conn.fetchval("SELECT 1", timeout=self.settings.db_connect_timeout_s)
            return True
        except DB_ERRORS + (asyncpg.PostgresError,) as exc:
            await self._drop_pool(exc)
            return False

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[asyncpg.Connection]:
        if self.pool is None and not await self.connect():
            raise DatabaseUnavailable(self.last_error)
        assert self.pool is not None
        try:
            async with self.pool.acquire(timeout=self.settings.db_connect_timeout_s) as conn:
                yield conn
        except DB_ERRORS as exc:
            await self._drop_pool(exc)
            raise DatabaseUnavailable(type(exc).__name__) from exc

    @asynccontextmanager
    async def tx(self) -> AsyncIterator[asyncpg.Connection]:
        async with self.acquire() as conn:
            async with conn.transaction():
                yield conn
