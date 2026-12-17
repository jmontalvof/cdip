"""Resumable uploads by blocks (CR-0009, ADR-028; contract documents.upload-session@1.0.0).

Protocol (all writes by the authenticated owner only):
    POST   /api/v1/uploads                  create a session (file name, size, metadata) -> 201 {id, received_bytes: 0, ...}
    PUT    /api/v1/uploads/{id}             append one block; header Upload-Offset must equal received_bytes
    GET    /api/v1/uploads/{id}             current state (a client resumes from received_bytes)
    POST   /api/v1/uploads/{id}/complete    hash, validate by content and store as a document / new version
    DELETE /api/v1/uploads/{id}             cancel: the partial file is removed and the reservation released

Guarantees:
- Bytes are streamed to <blob_root>/uploads/<id>.part (same file system as the objects: publishing is a rename).
- A block is atomic: if it fails or the client disconnects, the file is truncated back to the previous offset.
- One writer per session (a lease in the database), so two tabs can never interleave blocks.
- The declared size is RESERVED against the global and per-user quotas while the session is open.
- Sessions expire (sliding TTL) and are removed by the reconciliation loop; orphan .part files too.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any, AsyncIterator, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .errors import ApiError
from .lifecycle import accepts_new_version
from .service import SHA_RE, IngestRequest, Repository, VersionMeta, iso, now, sanitize_filename
from .storage import InsufficientStorage, TmpBlob, _storage_error, owner_key

log = logging.getLogger("cdip.documents")
LEASE_S = 600  # a block or a completion holds the session at most this long if the process dies meanwhile


class UploadCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(ge=1)
    sha256: str | None = None
    document_id: uuid.UUID | None = None          # new version of this document
    title: str | None = Field(default=None, min_length=1, max_length=300)
    classification: Literal["public", "internal", "confidential"] = "internal"
    tags: list[str] = Field(default_factory=list, max_length=20)
    legal_hold: bool = False
    change_description: str = Field(default="", max_length=500)
    validation: dict[str, Any] = Field(default_factory=dict)   # new versions only (as X-CDIP-Version-Metadata)

    @field_validator("validation")
    @classmethod
    def _validation(cls, v: dict) -> dict:
        return VersionMeta._small(v)

    @field_validator("sha256")
    @classmethod
    def _sha(cls, v: str | None) -> str | None:
        if v is not None and not SHA_RE.match(v.lower()):
            raise ValueError("sha256 must be 64 hexadecimal characters")
        return v.lower() if v else v


def session_dict(r: Any, chunk_bytes: int) -> dict[str, Any]:
    return {"id": str(r["id"]), "filename": r["filename"], "format": r["format"], "size_bytes": r["size_bytes"],
            "received_bytes": r["received_bytes"], "state": r["state"], "chunk_bytes": chunk_bytes,
            "document_id": str(r["document_id"]) if r["document_id"] else None,
            "result_document_id": str(r["result_document_id"]) if r["result_document_id"] else None,
            "error": r["error"], "created_at": iso(r["created_at"]), "updated_at": iso(r["updated_at"]),
            "expires_at": iso(r["expires_at"])}


class UploadManager:
    def __init__(self, repo: Repository):
        self.repo = repo
        self.dir: Path = repo.store.root / "uploads"
        self.counters = {"sessions_created": 0, "blocks_received": 0, "sessions_completed": 0, "sessions_cancelled": 0,
                         "sessions_expired": 0, "bytes_received": 0}

    def ensure_layout(self) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise _storage_error(exc) from exc

    def path(self, sid: uuid.UUID) -> Path:
        return self.dir / f"{sid.hex}.part"  # never derived from user input

    def _view(self, r: Any) -> dict[str, Any]:
        return session_dict(r, self.repo.limits.upload_chunk_bytes)

    def _ttl(self):
        return now() + timedelta(hours=self.repo.limits.upload_session_ttl_h)

    async def _get(self, conn, okey: str, sid: uuid.UUID, lock: bool = False):
        r = await conn.fetchrow("SELECT * FROM upload_sessions WHERE id = $1 AND owner_key = $2" + (" FOR UPDATE" if lock else ""),
                                sid, okey)
        if r is None:
            raise ApiError(404, "not_found")
        return r

    # ------------------------------------------------------------------ create / read
    async def create(self, subject: str, body: UploadCreate, cid: str) -> dict[str, Any]:
        repo, okey = self.repo, owner_key(subject)
        filename = sanitize_filename(body.filename)
        fmt = repo.resolve_format(filename)
        if body.document_id is None:
            meta = IngestRequest(title=body.title or filename, original_filename=filename,
                                 classification=body.classification, tags=body.tags, legal_hold=body.legal_hold)
            metadata, version_meta = meta.model_dump(), {}
        else:
            metadata = {}
            version_meta = VersionMeta(original_filename=filename, change_description=body.change_description,
                                       validation=body.validation).model_dump()
        sid = uuid.uuid4()
        async with self.repo.db.tx() as conn:
            if body.document_id is not None:
                d = await repo._owned_doc(conn, okey, body.document_id)
                if not accepts_new_version(d["state"]):
                    raise ApiError(409, "invalid_transition", f"estado {d['state']}")
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", f"uploads:{okey}")  # serialise reservations
            open_n = await conn.fetchval("SELECT count(*) FROM upload_sessions WHERE owner_key = $1 AND state = 'open'", okey)
            if open_n >= repo.limits.max_parallel_uploads:
                raise ApiError(429, "too_many_uploads", f"máximo {repo.limits.max_parallel_uploads} cargas abiertas")
            repo.check_size(body.size_bytes, await repo.room(conn, okey))
            r = await conn.fetchrow(
                "INSERT INTO upload_sessions (id, owner_key, created_by, format, filename, size_bytes, expected_sha256, "
                "document_id, metadata, version_meta, state, expires_at) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb,$10::jsonb,'open',$11) RETURNING *",
                sid, okey, subject, fmt, filename, body.size_bytes, body.sha256, body.document_id,
                json.dumps(metadata), json.dumps(version_meta), self._ttl())
            await repo._audit(conn, subject, "upload.created", cid, body.document_id, None,
                              {"upload_id": str(sid), "format": fmt, "size_bytes": body.size_bytes})
        try:
            fd = os.open(self.path(sid), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
        except OSError as exc:
            async with self.repo.db.tx() as conn:
                await conn.execute("UPDATE upload_sessions SET state = 'failed', error = 'storage' WHERE id = $1", sid)
            raise _storage_error(exc) from exc
        self.counters["sessions_created"] += 1
        return self._view(r)

    async def get(self, subject: str, sid: uuid.UUID) -> dict[str, Any]:
        async with self.repo.db.acquire() as conn:
            return self._view(await self._get(conn, owner_key(subject), sid))

    async def list(self, subject: str) -> list[dict[str, Any]]:
        async with self.repo.db.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM upload_sessions WHERE owner_key = $1 AND state = 'open' "
                                    "ORDER BY created_at DESC LIMIT 50", owner_key(subject))
        return [self._view(r) for r in rows]

    # ------------------------------------------------------------------ lease
    async def _lease(self, okey: str, sid: uuid.UUID, offset: int | None = None):
        async with self.repo.db.tx() as conn:
            r = await self._get(conn, okey, sid, lock=True)
            if r["state"] != "open":
                raise ApiError(409, "upload_not_open", r["state"])
            if r["busy_until"] is not None and r["busy_until"] > now():
                raise ApiError(409, "upload_busy")
            if offset is not None and offset != r["received_bytes"]:
                raise ApiError(409, "offset_mismatch", str(r["received_bytes"]))
            return await conn.fetchrow("UPDATE upload_sessions SET busy_until = $2, updated_at = now() WHERE id = $1 RETURNING *",
                                       sid, now() + timedelta(seconds=LEASE_S))

    async def _release(self, sid: uuid.UUID, **fields) -> Any:
        sets, args = ["busy_until = NULL", "updated_at = now()"], [sid]
        for k, v in fields.items():
            args.append(v)
            sets.append(f"{k} = ${len(args)}")
        async with self.repo.db.tx() as conn:
            return await conn.fetchrow(f"UPDATE upload_sessions SET {', '.join(sets)} WHERE id = $1 RETURNING *", *args)

    # ------------------------------------------------------------------ append one block
    async def append(self, subject: str, sid: uuid.UUID, offset: int, length: int | None,
                     chunks: AsyncIterator[bytes]) -> dict[str, Any]:
        okey = owner_key(subject)
        limit_block = self.repo.limits.upload_chunk_bytes
        if length is not None and length > limit_block:
            raise ApiError(413, "block_too_large", f"máximo {limit_block} bytes por bloque")
        r = await self._lease(okey, sid, offset)
        start, total = r["received_bytes"], r["size_bytes"]
        path, written = self.path(sid), 0
        try:
            if self.repo.store.free_bytes() - min(limit_block, total - start) < self.repo.limits.min_free_bytes:
                raise InsufficientStorage("free-space floor")
            fd = os.open(path, os.O_WRONLY)
            try:
                await asyncio.to_thread(os.ftruncate, fd, start)  # drop any partial block left by a crash
                os.lseek(fd, start, os.SEEK_SET)
                pending = bytearray()
                async for chunk in chunks:
                    written += len(chunk)
                    if written > limit_block:
                        raise ApiError(413, "block_too_large", f"máximo {limit_block} bytes por bloque")
                    if start + written > total:
                        raise ApiError(422, "size_exceeded", "el bloque supera el tamaño declarado")
                    pending += chunk
                    if len(pending) >= 1024 * 1024:
                        await asyncio.to_thread(os.write, fd, bytes(pending))
                        pending.clear()
                if pending:
                    await asyncio.to_thread(os.write, fd, bytes(pending))
                await asyncio.to_thread(os.fsync, fd)
            except BaseException:
                try:
                    os.ftruncate(fd, start)  # the block is all-or-nothing
                except OSError:
                    pass
                raise
            finally:
                os.close(fd)
        except OSError as exc:
            await self._release(sid)
            raise _storage_error(exc) from exc
        except BaseException:
            await self._release(sid)
            raise
        self.counters["blocks_received"] += 1
        self.counters["bytes_received"] += written
        r = await self._release(sid, received_bytes=start + written, expires_at=self._ttl())
        return self._view(r)

    # ------------------------------------------------------------------ complete
    async def complete(self, subject: str, sid: uuid.UUID, cid: str) -> tuple[dict, bool]:
        repo, okey = self.repo, owner_key(subject)
        r = await self._lease(okey, sid)
        if r["received_bytes"] != r["size_bytes"]:
            await self._release(sid)
            raise ApiError(409, "upload_incomplete", f"{r['received_bytes']} de {r['size_bytes']} bytes")
        path = self.path(sid)
        try:
            sha = await asyncio.to_thread(_sha256_file, path)
            if r["expected_sha256"] and r["expected_sha256"] != sha:
                raise ApiError(422, "checksum_mismatch")
            tmp = TmpBlob(path, sha, r["size_bytes"])
            meta = IngestRequest.model_validate(_loads(r["metadata"])) if r["document_id"] is None else None
            vm = VersionMeta.model_validate(_loads(r["version_meta"])) if r["document_id"] is not None else VersionMeta()
            doc, reused = await repo.finish_ingest(subject, okey, meta, tmp, r["format"], r["filename"], cid,
                                                   r["document_id"], vm)
        except ApiError as exc:
            if exc.status in (503, 507):  # transient: the client may retry the completion later
                await self._release(sid)
                raise
            repo.store.discard(path)
            await self._release(sid, state="failed", error=exc.code)
            raise
        except BaseException:
            await self._release(sid)
            raise
        repo.store.discard(path)  # no-op: published by rename (or identical content already stored)
        await self._release(sid, state="completed", result_document_id=uuid.UUID(doc["id"]))
        self.counters["sessions_completed"] += 1
        return doc, reused

    # ------------------------------------------------------------------ cancel / expire
    async def cancel(self, subject: str, sid: uuid.UUID, cid: str) -> dict[str, Any]:
        okey = owner_key(subject)
        async with self.repo.db.tx() as conn:
            r = await self._get(conn, okey, sid, lock=True)
            if r["state"] != "open":
                raise ApiError(409, "upload_not_open", r["state"])
            r = await conn.fetchrow("UPDATE upload_sessions SET state = 'cancelled', busy_until = NULL, updated_at = now() "
                                    "WHERE id = $1 RETURNING *", sid)
            await self.repo._audit(conn, subject, "upload.cancelled", cid, r["document_id"], None, {"upload_id": str(sid)})
        self.repo.store.discard(self.path(sid))
        self.counters["sessions_cancelled"] += 1
        return self._view(r)

    async def expire(self, cid: str, grace_s: float = 300.0) -> dict[str, int]:
        """Expire idle sessions and remove .part files that no open session owns (older than the grace period)."""
        async with self.repo.db.tx() as conn:
            rows = await conn.fetch("UPDATE upload_sessions SET state = 'expired', updated_at = now() WHERE state = 'open' "
                                    "AND expires_at < now() AND (busy_until IS NULL OR busy_until < now()) RETURNING id")
            for r in rows:
                await self.repo._audit(conn, "system:uploads", "upload.expired", cid, None, None, {"upload_id": str(r["id"])})
            open_ids = {r["id"].hex for r in await conn.fetch("SELECT id FROM upload_sessions WHERE state = 'open'")}
        for r in rows:
            self.repo.store.discard(self.path(r["id"]))
        orphans = 0
        cutoff = time.time() - grace_s
        if self.dir.is_dir():
            for p in self.dir.glob("*.part"):
                try:
                    if p.stem not in open_ids and p.stat().st_mtime < cutoff:
                        self.repo.store.discard(p)
                        orphans += 1
                except FileNotFoundError:
                    continue
        self.counters["sessions_expired"] += len(rows)
        return {"expired": len(rows), "orphan_parts_removed": orphans}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while (data := fh.read(4 * 1024 * 1024)):
            digest.update(data)
    return digest.hexdigest()


def _loads(v: Any) -> dict:
    return json.loads(v) if isinstance(v, str) else dict(v)
