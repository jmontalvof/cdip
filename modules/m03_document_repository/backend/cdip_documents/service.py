"""M03 repository service: ingestion, versions, lifecycle, integrity, retention and reconciliation.

Consistency rules between metadata (PostgreSQL) and content (blob store):
- Content is published (atomic rename) BEFORE the metadata transaction commits, while holding a per-blob
  advisory lock. A metadata row therefore never points to a file that was not fully written.
- If the transaction fails after publishing a NEW blob, the file is removed before the lock is released.
  If the process dies in that window, the file is an orphan: reconciliation (startup + periodic) removes files
  without metadata and in-flight tmp files. No reader can reach an orphan (no metadata points to it).
- Duplicates are detected per owner (blob key = owner_key + sha256): never across owners.
- Lock order is always document row -> blob advisory lock (no deadlocks between ingestion and purge).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import secrets
import time
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .config import DocumentsSettings
from .db import Database
from .errors import ApiError
from .filecheck import run_file_check
from .formats import FORMATS, format_of, media_type
from .lifecycle import EVENT_FOR_ACTION, InvalidTransition, LegalHold, accepts_new_version, next_state
from .limits import StorageLimits, parse_row, settings_dict
from .pdfcheck import run_check
from .storage import BlobMissing, BlobStore, InsufficientStorage, TmpBlob, TooLarge, owner_key

log = logging.getLogger("cdip.documents")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
TAG_RE = re.compile(r"^[\w][\w .:/-]{0,49}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class SimulatedCrash(Exception):
    """Test-only: emulates the process dying between publishing a blob and committing its metadata."""


class IntegrityFailure(Exception):
    pass


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z") if dt else None


def uuid7() -> uuid.UUID:
    ms = int(time.time() * 1000)
    rand = int.from_bytes(secrets.token_bytes(10), "big")
    value = (ms & ((1 << 48) - 1)) << 80 | 0x7 << 76 | ((rand >> 62) & 0xFFF) << 64 | 0b10 << 62 | (rand & ((1 << 62) - 1))
    return uuid.UUID(int=value)


def sanitize_filename(name: str) -> str:
    """Display-only file name: never used as a path (blob paths derive only from hex digests)."""
    name = unicodedata.normalize("NFC", name or "")
    name = re.split(r"[\\/]", name)[-1]
    name = _CONTROL.sub("", name).strip().lstrip(".")
    name = name[:255]
    return name or "documento.pdf"


class IngestRequest(BaseModel):
    """Mirror of contract documents.ingest-request@1.0.0 (kept in sync by tests)."""
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=300)
    original_filename: str = Field(min_length=1, max_length=255)
    classification: Literal["public", "internal", "confidential"] = "internal"
    tags: list[str] = Field(default_factory=list, max_length=20)
    legal_hold: bool = False

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        v = unicodedata.normalize("NFC", v).strip()
        if not v or _CONTROL.search(v):
            raise ValueError("invalid title")
        return v

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v) or any(not TAG_RE.match(t) for t in v):
            raise ValueError("invalid tags")
        return v


class VersionMeta(BaseModel):
    """Metadata of a new version (header X-CDIP-Version-Metadata, base64url JSON). CR-0007."""
    model_config = ConfigDict(extra="forbid")

    original_filename: str | None = Field(default=None, max_length=255)
    change_description: str = Field(default="", max_length=500)
    validation: dict[str, Any] = Field(default_factory=dict)

    @field_validator("validation")
    @classmethod
    def _small(cls, v: dict) -> dict:
        if len(json.dumps(v)) > 16384:
            raise ValueError("validation report too large")
        return v


def parse_version_header(raw: str | None) -> VersionMeta:
    if not raw:
        return VersionMeta()
    if len(raw) > 32768:
        raise ApiError(422, "invalid_metadata", "X-CDIP-Version-Metadata demasiado grande")
    try:
        data = json.loads(base64.urlsafe_b64decode((raw + "=" * (-len(raw) % 4)).encode("ascii")).decode("utf-8"))
        return VersionMeta.model_validate(data)
    except (ValueError, ValidationError, UnicodeError) as exc:
        raise ApiError(422, "invalid_metadata", type(exc).__name__) from exc


class MetadataPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=300)
    classification: Literal["public", "internal", "confidential"] | None = None
    tags: list[str] | None = Field(default=None, max_length=20)
    legal_hold: bool | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, v: str | None) -> str | None:
        return IngestRequest._title(v) if v is not None else v

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: list[str] | None) -> list[str] | None:
        return IngestRequest._tags(v) if v is not None else v


def parse_metadata_header(raw: str | None) -> IngestRequest:
    if not raw or len(raw) > 8192:
        raise ApiError(422, "invalid_metadata", "cabecera X-CDIP-Metadata ausente o demasiado grande")
    try:
        padded = raw + "=" * (-len(raw) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        return IngestRequest.model_validate(data)
    except (ValueError, ValidationError, UnicodeError) as exc:
        raise ApiError(422, "invalid_metadata", type(exc).__name__) from exc


def encode_metadata(meta: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(meta, ensure_ascii=False).encode()).decode().rstrip("=")


def _cursor_encode(created_at: datetime, doc_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{created_at.isoformat()}|{doc_id}".encode()).decode().rstrip("=")


def _cursor_decode(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode((cursor + "=" * (-len(cursor) % 4)).encode()).decode()
        ts, did = raw.split("|")
        return datetime.fromisoformat(ts), uuid.UUID(did)
    except (ValueError, UnicodeError) as exc:
        raise ApiError(400, "invalid_request", "cursor no válido") from exc


def version_dict(r: Any) -> dict[str, Any]:
    return {"document_id": str(r["document_id"]), "version": r["version"], "sha256": r["sha256"],
            "size_bytes": r["size_bytes"], "media_type": r["media_type"], "original_filename": r["original_filename"],
            "page_count": r["page_count"], "pdf_version": r["pdf_version"], "encrypted": r["encrypted"],
            "active_content": json.loads(r["active_content"]) if isinstance(r["active_content"], str) else r["active_content"],
            "integrity": r["integrity"], "created_at": iso(r["created_at"]),
            # documents.document-version@1.1.0 (CR-0007): traceability of every version
            "created_by": r["created_by"], "parent_version": r["parent_version"],
            "change_description": r["change_description"],
            "validation": json.loads(r["validation"]) if isinstance(r["validation"], str) else r["validation"]}


def document_dict(d: Any, current: Any | None, with_owner: bool = False) -> dict[str, Any]:
    out = _document_dict(d, current)
    if with_owner:
        out["owner"] = d["created_by"]
    return out


def _document_dict(d: Any, current: Any | None) -> dict[str, Any]:
    return {"id": str(d["id"]), "title": d["title"], "state": d["state"], "current_version": d["current_version"],
            "classification": d["classification"],
            "tags": json.loads(d["tags"]) if isinstance(d["tags"], str) else d["tags"],
            "legal_hold": d["legal_hold"], "created_at": iso(d["created_at"]), "updated_at": iso(d["updated_at"]),
            "deleted_at": iso(d["deleted_at"]), "purge_after": iso(d["purge_after"]), "purged_at": iso(d["purged_at"]),
            "current": version_dict(current) if current is not None else None}


def _lock_key(okey: str, sha: str) -> int:
    return int.from_bytes(hashlib.sha256(f"{okey}:{sha}".encode()).digest()[:8], "big", signed=True)


class Repository:
    def __init__(self, settings: DocumentsSettings, db: Database, store: BlobStore):
        self.settings, self.db, self.store = settings, db, store
        self.fault_after_publish = None  # test hook (isolated tests only): callable raising SimulatedCrash
        self._pdf_slots = asyncio.Semaphore(settings.pdf_check_concurrency)  # bounded CPU/memory on the shared host
        # CR-0009: effective storage settings (environment defaults until an administrator saves them)
        self.limits = StorageLimits.initial(settings)
        self.limits_meta: dict[str, Any] = {"revision": 0, "updated_by": None, "updated_at": None}
        self.counters = {"ingested": 0, "deduplicated": 0, "rejected": 0, "integrity_failures": 0, "purged": 0,
                         "orphans_removed": 0, "tmp_removed": 0, "bytes_ingested": 0}

    # ================================================================ helpers
    @staticmethod
    async def _audit(conn, actor: str, action: str, cid: str, document_id=None, version=None, detail=None) -> None:
        await conn.execute("INSERT INTO audit_log (actor, action, document_id, version, correlation_id, detail) "
                           "VALUES ($1, $2, $3, $4, $5, $6::jsonb)", actor, action, document_id, version, cid,
                           json.dumps(detail or {}))

    @staticmethod
    async def _event(conn, event_type: str, okey: str, document_id, cid: str, version=None, data=None) -> None:
        await conn.execute("INSERT INTO outbox (event_type, owner_key, document_id, version, correlation_id, data) "
                           "VALUES ($1, $2, $3, $4, $5, $6::jsonb)", event_type, okey, document_id, version, cid,
                           json.dumps(data or {}))

    async def _used_bytes(self, conn) -> int:
        return int(await conn.fetchval("SELECT coalesce(sum(size_bytes), 0) FROM blobs"))

    async def _current(self, conn, d) -> Any:
        if d["current_version"] == 0:
            return None
        return await conn.fetchrow("SELECT * FROM document_versions WHERE document_id = $1 AND version = $2",
                                   d["id"], d["current_version"])

    @staticmethod
    def _scope(subject: str | None) -> str | None:
        """Owner scope of a principal: users see only their own documents; service identities (None) see all."""
        return None if subject is None else owner_key(subject)

    async def _owned_doc(self, conn, okey: str | None, doc_id: uuid.UUID, lock: bool = False):
        if okey is None:  # service identity (M04 processing): any owner, read-only paths
            row = await conn.fetchrow("SELECT * FROM documents WHERE id = $1" + (" FOR UPDATE" if lock else ""), doc_id)
        else:
            row = await conn.fetchrow("SELECT * FROM documents WHERE id = $1 AND owner_key = $2" + (" FOR UPDATE" if lock else ""),
                                      doc_id, okey)
        if row is None:  # same answer for "missing" and "someone else's": no existence leak
            raise ApiError(404, "not_found")
        return row

    # ================================================================ ingestion
    # ================================================================ storage settings (CR-0009)
    async def load_limits(self, conn) -> None:
        """Administrator settings are authoritative once saved (run when the database connects)."""
        row = await conn.fetchrow("SELECT * FROM storage_settings WHERE id = 1")
        if row is not None:
            self.limits = StorageLimits.model_validate(parse_row(row["settings"]))
            self.limits_meta = {"revision": row["revision"], "updated_by": row["updated_by"], "updated_at": iso(row["updated_at"])}

    def settings_view(self) -> dict:
        m = self.limits_meta
        return settings_dict(self.limits, m["revision"], m["updated_by"], m["updated_at"])

    async def update_limits(self, actor: str, data: dict, cid: str) -> dict:
        try:
            new = StorageLimits.model_validate(data)
        except ValidationError as exc:
            raise ApiError(422, "invalid_settings", "; ".join(str(e["msg"]) for e in exc.errors())[:300]) from exc
        async with self.db.tx() as conn:
            row = await conn.fetchrow(
                "INSERT INTO storage_settings (id, settings, revision, updated_by, updated_at) VALUES (1, $1::jsonb, 1, $2, now()) "
                "ON CONFLICT (id) DO UPDATE SET settings = EXCLUDED.settings, revision = storage_settings.revision + 1, "
                "updated_by = EXCLUDED.updated_by, updated_at = now() RETURNING *", json.dumps(new.model_dump()), actor)
            await self._audit(conn, actor, "storage.settings_updated", cid, None, None,
                              {"before": self.limits.model_dump(), "after": new.model_dump(), "revision": row["revision"]})
        self.limits = new
        self.limits_meta = {"revision": row["revision"], "updated_by": actor, "updated_at": iso(row["updated_at"])}
        return self.settings_view()

    async def room(self, conn, okey: str, exclude_session: uuid.UUID | None = None) -> int:
        """Bytes an owner may still add: global quota (and per-user quota, if set) minus what is stored AND what
        open upload sessions have already reserved."""
        lim = self.limits
        reserved = await conn.fetchrow(
            "SELECT coalesce(sum(size_bytes), 0) AS total, coalesce(sum(size_bytes) FILTER (WHERE owner_key = $1), 0) AS mine "
            "FROM upload_sessions WHERE state = 'open' AND ($2::uuid IS NULL OR id <> $2)", okey, exclude_session)
        room = lim.storage_quota_bytes - await self._used_bytes(conn) - int(reserved["total"])
        if lim.user_quota_bytes is not None:
            mine = int(await conn.fetchval("SELECT coalesce(sum(size_bytes), 0) FROM blobs WHERE owner_key = $1", okey))
            room = min(room, lim.user_quota_bytes - mine - int(reserved["mine"]))
        return room

    def check_size(self, size: int | None, room: int) -> None:
        lim = self.limits
        if size is not None and lim.max_file_bytes is not None and size > lim.max_file_bytes:
            raise ApiError(413, "too_large", f"máximo {lim.max_file_bytes} bytes")
        if room <= 0 or (size is not None and size > room):
            raise ApiError(507, "quota_exceeded")
        if self.store.free_bytes() - (size or 0) < lim.min_free_bytes:
            raise ApiError(507, "insufficient_storage")

    def resolve_format(self, filename: str) -> str:
        fmt = format_of(filename)
        if fmt is None:
            raise ApiError(415, "unsupported_format", "formato no admitido")
        if fmt not in self.limits.enabled_formats:
            raise ApiError(415, "format_disabled", f"el formato {FORMATS[fmt]['label']} está deshabilitado")
        return fmt

    async def validate_file(self, path, fmt: str, size: int) -> dict:
        """Content validation in a sandboxed subprocess; time and CPU grow with the size (no fixed size limit)."""
        s = self.settings
        extra = size / (1024 * 1024) * s.check_seconds_per_mib
        timeout, cpu = s.pdf_check_timeout_s + extra, int(s.pdf_check_cpu_s + extra)
        async with self._pdf_slots:
            if fmt == "pdf":
                return await run_check(path, timeout, s.pdf_check_memory_mib, cpu)
            return await run_file_check(path, fmt, timeout, s.pdf_check_memory_mib, cpu, self.limits.zip_max_ratio,
                                        self.limits.zip_max_entries)

    async def default_filename(self, okey: str, document_id: uuid.UUID) -> str:
        async with self.db.acquire() as conn:
            d = await self._owned_doc(conn, okey, document_id)
            cur = await self._current(conn, d)
        return cur["original_filename"] if cur is not None else ""

    # ================================================================ ingestion
    async def ingest(self, subject: str, meta: IngestRequest | None, chunks: AsyncIterator[bytes],
                     content_length: int | None, expected_sha: str | None, cid: str,
                     document_id: uuid.UUID | None = None, original_filename: str | None = None,
                     version_meta: "VersionMeta | None" = None) -> tuple[dict, bool]:
        """Single-request upload, streamed to disk. Large files should use resumable upload sessions (uploads.py)."""
        okey = owner_key(subject)
        vm = version_meta or VersionMeta()
        if expected_sha is not None and not SHA_RE.match(expected_sha):
            raise ApiError(422, "invalid_request", "X-Content-SHA256 debe ser hexadecimal de 64 caracteres")
        if document_id is not None and not (vm.original_filename or original_filename):
            original_filename = await self.default_filename(okey, document_id)
        filename = sanitize_filename(meta.original_filename if meta else (vm.original_filename or original_filename or ""))
        fmt = self.resolve_format(filename)
        async with self.db.acquire() as conn:  # 503 before reading any byte if the database is down
            if document_id is not None:
                d = await self._owned_doc(conn, okey, document_id)
                if not accepts_new_version(d["state"]):
                    raise ApiError(409, "invalid_transition", f"estado {d['state']}")
            room = await self.room(conn, okey)
        self.check_size(content_length, room)
        max_file = self.limits.max_file_bytes
        limit = min(max_file, room) if max_file is not None else room
        try:
            tmp = await self.store.write_stream(chunks, limit)
        except TooLarge as exc:
            raise ApiError(413, "too_large") if exc.limit == max_file else ApiError(507, "quota_exceeded")
        except InsufficientStorage as exc:
            raise ApiError(507, "insufficient_storage") from exc
        try:
            if expected_sha is not None and expected_sha != tmp.sha256:
                raise ApiError(422, "checksum_mismatch")
            return await self.finish_ingest(subject, okey, meta, tmp, fmt, filename, cid, document_id, vm)
        finally:
            self.store.discard(tmp.path)  # no-op once published

    async def finish_ingest(self, subject, okey, meta, tmp: TmpBlob, fmt: str, filename: str, cid: str,
                            document_id, vm: "VersionMeta") -> tuple[dict, bool]:
        """Validate the received file by its content and store it as a new document or a new version."""
        code = "invalid_pdf" if fmt == "pdf" else "invalid_file"
        if tmp.size == 0:
            raise ApiError(422, code, "empty")
        check = await self.validate_file(tmp.path, fmt, tmp.size)
        if not check["ok"]:
            self.counters["rejected"] += 1
            await self._audit_rejection(subject, cid, check["reason"], tmp)
            raise ApiError(422, code, check["reason"])
        check = {**check, "media_type": media_type(fmt)}
        result = await self._store_version(subject, okey, meta, tmp, check, filename, cid, document_id, vm)
        self.counters["ingested"] += 1
        self.counters["bytes_ingested"] += tmp.size
        return result

    async def _audit_rejection(self, subject: str, cid: str, reason: str, tmp: TmpBlob) -> None:
        try:
            async with self.db.tx() as conn:
                await self._audit(conn, subject, "document.rejected", cid,
                                  detail={"reason": reason, "size_bytes": tmp.size, "sha256": tmp.sha256})
        except Exception:
            log.warning("could not audit a rejected upload (%s)", reason)

    async def _store_version(self, subject, okey, meta, tmp: TmpBlob, check, filename, cid, document_id, vm=None):
        vm = vm or VersionMeta()
        s, ts = self.settings, now()
        async with self.db.tx() as conn:
            created_new_file = False
            try:
                doc = None
                if document_id is not None:
                    doc = await self._owned_doc(conn, okey, document_id, lock=True)  # lock order: document first
                    if not accepts_new_version(doc["state"]):
                        raise ApiError(409, "invalid_transition", f"estado {doc['state']}")
                await conn.execute("SELECT pg_advisory_xact_lock($1)", _lock_key(okey, tmp.sha256))
                blob = await conn.fetchrow("SELECT ref_count, verify_status FROM blobs WHERE owner_key = $1 AND sha256 = $2 "
                                           "FOR UPDATE", okey, tmp.sha256)
                reused = blob is not None and blob["verify_status"] == "ok" and self.store.exists(okey, tmp.sha256)
                if not reused:
                    if blob is None and await self._used_bytes(conn) + tmp.size > self.limits.storage_quota_bytes:
                        raise ApiError(507, "quota_exceeded")
                    created_new_file = await asyncio.to_thread(self.store.commit, tmp, okey)
                    created_new_file = created_new_file and blob is None
                    if self.fault_after_publish:
                        self.fault_after_publish()
                if blob is None:
                    await conn.execute("INSERT INTO blobs (owner_key, sha256, size_bytes, ref_count, stored_at, "
                                       "last_verified_at, verify_status) VALUES ($1, $2, $3, 1, $4, $4, 'ok')",
                                       okey, tmp.sha256, tmp.size, ts)
                else:  # reuse, or repair of a corrupted/missing blob with verified content
                    await conn.execute("UPDATE blobs SET ref_count = ref_count + 1, verify_status = 'ok', "
                                       "last_verified_at = $3 WHERE owner_key = $1 AND sha256 = $2", okey, tmp.sha256, ts)
                if doc is None:
                    doc_id, version = uuid7(), 1
                    await conn.execute(
                        "INSERT INTO documents (id, owner_key, title, state, current_version, classification, tags, "
                        "legal_hold, created_at, created_by, updated_at) VALUES ($1,$2,$3,'stored',1,$4,$5::jsonb,$6,$7,$8,$7)",
                        doc_id, okey, meta.title, meta.classification, json.dumps(meta.tags), meta.legal_hold, ts, subject)
                else:
                    doc_id, version = doc["id"], doc["current_version"] + 1
                    await conn.execute("UPDATE documents SET current_version = $2, updated_at = $3 WHERE id = $1",
                                       doc_id, version, ts)
                await conn.execute(
                    "INSERT INTO document_versions (document_id, version, owner_key, sha256, size_bytes, media_type, "
                    "original_filename, page_count, pdf_version, encrypted, active_content, integrity, created_at, created_by, "
                    "parent_version, change_description, validation) "
                    "VALUES ($1,$2,$3,$4,$5,$16,$6,$7,$8,$9,$10::jsonb,'ok',$11,$12,$13,$14,$15::jsonb)",
                    doc_id, version, okey, tmp.sha256, tmp.size, filename, check.get("page_count"),
                    check.get("pdf_version"), bool(check.get("encrypted")), json.dumps(check["active_content"]), ts, subject,
                    None if version == 1 else version - 1,
                    (vm.change_description or ("Versión original" if version == 1 else "")).strip(),
                    json.dumps(vm.validation), check["media_type"])
                action = "document.stored" if version == 1 else "document.version_added"
                await self._audit(conn, subject, action, cid, doc_id, version,
                                  {"sha256": tmp.sha256, "size_bytes": tmp.size, "content_reused": reused})
                await self._event(conn, action, okey, doc_id, cid, version, {"state": "stored", "sha256": tmp.sha256})
                d = await conn.fetchrow("SELECT * FROM documents WHERE id = $1", doc_id)
                cur = await self._current(conn, d)
            except BaseException as exc:
                if created_new_file and not isinstance(exc, SimulatedCrash):
                    self.store.delete(okey, tmp.sha256)  # still under the advisory lock
                raise
        if reused:
            self.counters["deduplicated"] += 1
        return document_dict(d, cur), reused

    # ================================================================ reads
    async def list_documents(self, subject: str, limit: int, cursor: str | None, state: str | None, tag: str | None) -> dict:
        okey = self._scope(subject)
        where, args = (["owner_key = $1"], [okey]) if okey else (["true"], [])
        if state:
            args.append(state)
            where.append(f"state = ${len(args)}")
        else:
            where.append("state <> 'purged'")
        if tag:
            args.append(json.dumps([tag]))
            where.append(f"tags @> ${len(args)}::jsonb")
        if cursor:
            ts, did = _cursor_decode(cursor)
            args += [ts, did]
            where.append(f"(created_at, id) < (${len(args) - 1}, ${len(args)})")
        args.append(limit + 1)
        async with self.db.acquire() as conn:
            rows = await conn.fetch(f"SELECT * FROM documents WHERE {' AND '.join(where)} "
                                    f"ORDER BY created_at DESC, id DESC LIMIT ${len(args)}", *args)
            items = [document_dict(r, await self._current(conn, r)) for r in rows[:limit]]
        nxt = _cursor_encode(rows[limit - 1]["created_at"], rows[limit - 1]["id"]) if len(rows) > limit else None
        return {"items": items, "next_cursor": nxt}

    async def get_document(self, subject: str, doc_id: uuid.UUID) -> dict:
        async with self.db.acquire() as conn:
            d = await self._owned_doc(conn, self._scope(subject), doc_id)
            return document_dict(d, await self._current(conn, d), with_owner=subject is None)

    async def versions(self, subject: str, doc_id: uuid.UUID) -> list[dict]:
        async with self.db.acquire() as conn:
            await self._owned_doc(conn, self._scope(subject), doc_id)
            rows = await conn.fetch("SELECT * FROM document_versions WHERE document_id = $1 ORDER BY version", doc_id)
        return [version_dict(r) for r in rows]

    async def _version(self, conn, okey: str, doc_id: uuid.UUID, version: int | None):
        d = await self._owned_doc(conn, okey, doc_id)
        v = d["current_version"] if version is None else version
        row = await conn.fetchrow("SELECT * FROM document_versions WHERE document_id = $1 AND version = $2", doc_id, v)
        if row is None:
            raise ApiError(404, "version_not_found")
        return d, row

    async def open_content(self, subject: str, doc_id: uuid.UUID, version: int, cid: str) -> tuple[dict, AsyncIterator[bytes]]:
        async with self.db.acquire() as conn:
            d, row = await self._version(conn, self._scope(subject), doc_id, version)
        okey = row["owner_key"]
        if d["state"] == "purged":
            raise ApiError(404, "version_not_found")
        if row["integrity"] != "ok" or d["state"] == "quarantined":
            raise ApiError(409, "document_quarantined")
        sha = row["sha256"]
        if not self.store.exists(okey, sha):
            await self.quarantine_blob(okey, sha, "missing", cid)
            raise ApiError(409, "content_unavailable")

        async def stream() -> AsyncIterator[bytes]:
            # Verify while streaming; the LAST chunk is released only after the digest matches, so a corrupted
            # file is never delivered complete (the client sees a truncated transfer).
            digest, held = hashlib.sha256(), None
            it = self.store.iter_file(okey, sha)
            while True:
                chunk = await asyncio.to_thread(next, it, b"")
                if not chunk:
                    break
                digest.update(chunk)
                if held is not None:
                    yield held
                held = chunk
            if digest.hexdigest() != sha:
                await self.quarantine_blob(okey, sha, "corrupted", cid)
                raise IntegrityFailure(sha)
            if held is not None:
                yield held
        return version_dict(row), stream()

    async def integrity_report(self, subject: str, doc_id: uuid.UUID, version: int | None, cid: str) -> dict:
        async with self.db.acquire() as conn:
            _, row = await self._version(conn, self._scope(subject), doc_id, version)
        okey = row["owner_key"]
        sha, computed, status = row["sha256"], None, "ok"
        try:
            computed = await self.store.hash_file(okey, sha)
            if computed != sha:
                status = "corrupted"
        except BlobMissing:
            status = "missing"
        if status != "ok":
            await self.quarantine_blob(okey, sha, status, cid)
        else:
            async with self.db.tx() as conn:
                await conn.execute("UPDATE blobs SET last_verified_at = now() WHERE owner_key = $1 AND sha256 = $2 "
                                   "AND verify_status = 'ok'", okey, sha)
        return {"document_id": str(doc_id), "version": row["version"], "expected_sha256": sha,
                "computed_sha256": computed, "status": status, "checked_at": iso(now())}

    async def events(self, subject: str, after: int, limit: int) -> dict:
        async with self.db.acquire() as conn:
            okey = self._scope(subject)
            rows = await conn.fetch("SELECT o.*, d.created_by AS owner FROM outbox o JOIN documents d ON d.id = o.document_id "
                                    "WHERE ($1::text IS NULL OR o.owner_key = $1) AND o.seq > $2 ORDER BY o.seq LIMIT $3",
                                    okey, after, limit)
        items = []
        for r in rows:
            data = json.loads(r["data"]) if isinstance(r["data"], str) else dict(r["data"])
            data["owner"] = r["owner"]  # documents.lifecycle-event@1.1.0: owner identity (for permission-aware indexing)
            items.append({"seq": r["seq"], "type": r["event_type"], "occurred_at": iso(r["occurred_at"]),
                          "document_id": str(r["document_id"]), "version": r["version"],
                          "correlation_id": r["correlation_id"], "data": data})
        return {"items": items, "last_seq": items[-1]["seq"] if items else after}

    async def stats(self, ingestion_allowed: bool) -> dict:
        async with self.db.acquire() as conn:
            states = {r["state"]: r["n"] for r in await conn.fetch("SELECT state, count(*) AS n FROM documents GROUP BY state")}
            integ = {r["verify_status"]: r["n"] for r in await conn.fetch(
                "SELECT verify_status, count(*) AS n FROM blobs GROUP BY verify_status")}
            versions = await conn.fetchval("SELECT count(*) FROM document_versions")
            blobs = await conn.fetchval("SELECT count(*) FROM blobs")
            used = await self._used_bytes(conn)
        s = self.settings
        return {"generated_at": iso(now()),
                "documents": {k: int(states.get(k, 0)) for k in ("stored", "archived", "deleted", "purged", "quarantined")},
                "versions": int(versions), "blobs": int(blobs), "stored_bytes": used,
                "quota_bytes": self.limits.storage_quota_bytes, "max_document_bytes": self.limits.max_file_bytes,
                "user_quota_bytes": self.limits.user_quota_bytes,
                "formats": list(self.limits.enabled_formats),
                "retention_days": s.retention_days, "ingestion_allowed": ingestion_allowed,
                "integrity": {k: int(integ.get(k, 0)) for k in ("ok", "corrupted", "missing")}}

    async def consistency(self) -> dict:
        """Read-only consistency report between metadata and files (no changes)."""
        files = {(o, h) for o, h, _ in self.store.object_files()}
        async with self.db.acquire() as conn:
            rows = await conn.fetch("SELECT owner_key, sha256, ref_count, verify_status FROM blobs")
            refs = {(r["owner_key"], r["sha256"]): r["n"] for r in await conn.fetch(
                "SELECT owner_key, sha256, count(*) AS n FROM document_versions GROUP BY owner_key, sha256")}
        meta = {(r["owner_key"], r["sha256"]) for r in rows}
        bad_refs = [r["sha256"] for r in rows if r["ref_count"] != refs.get((r["owner_key"], r["sha256"]), 0)]
        missing = sorted(h for (o, h) in meta - files)
        report = {"files": len(files), "blobs": len(meta), "files_without_metadata": len(files - meta),
                  "metadata_without_file": len(missing),
                  "metadata_without_file_flagged": sum(1 for r in rows if (r["owner_key"], r["sha256"]) not in files
                                                       and r["verify_status"] == "missing"),
                  "ref_count_mismatches": len(bad_refs), "tmp_files": len(list(self.store.tmp_dir.glob("*.part")))}
        report["consistent"] = (report["files_without_metadata"] == 0 and report["ref_count_mismatches"] == 0
                                and report["metadata_without_file"] == report["metadata_without_file_flagged"])
        return report

    # ================================================================ writes (gated by the API layer)
    async def patch(self, subject: str, doc_id: uuid.UUID, patch: MetadataPatch, cid: str) -> dict:
        okey, changes = owner_key(subject), patch.model_dump(exclude_none=True)
        if not changes:
            raise ApiError(422, "invalid_metadata", "sin cambios")
        async with self.db.tx() as conn:
            d = await self._owned_doc(conn, okey, doc_id, lock=True)
            if d["state"] == "purged":
                raise ApiError(409, "invalid_transition", "estado purged")
            sets, args = [], [doc_id]
            for k, v in changes.items():
                args.append(json.dumps(v) if k == "tags" else v)
                sets.append(f"{k} = ${len(args)}" + ("::jsonb" if k == "tags" else ""))
            args.append(now())
            await conn.execute(f"UPDATE documents SET {', '.join(sets)}, updated_at = ${len(args)} WHERE id = $1", *args)
            await self._audit(conn, subject, "document.updated", cid, doc_id, None, {"fields": sorted(changes)})
            await self._event(conn, "document.updated", okey, doc_id, cid, None, {"fields": sorted(changes)})
            d = await conn.fetchrow("SELECT * FROM documents WHERE id = $1", doc_id)
            return document_dict(d, await self._current(conn, d))

    async def transition(self, subject: str, doc_id: uuid.UUID, action: str, cid: str) -> dict:
        okey, ts = owner_key(subject), now()
        rejected: tuple[str, dict, ApiError] | None = None
        async with self.db.tx() as conn:
            d = await self._owned_doc(conn, okey, doc_id, lock=True)
            try:
                target = next_state(action, d["state"], d["legal_hold"])
            except InvalidTransition:
                rejected = ("invalid", {"action": action, "state": d["state"]},
                            ApiError(409, "invalid_transition", f"{action} desde {d['state']}"))
            except LegalHold:
                rejected = ("legal_hold", {"action": action, "state": d["state"], "legal_hold": True},
                            ApiError(409, "legal_hold"))
            if rejected is None:
                return await self._apply_transition(conn, subject, okey, d, action, target, ts, cid)
        # outside the (empty) transaction: the rejection itself must be audited and committed
        async with self.db.tx() as conn:
            await self._audit(conn, subject, "document.transition_rejected", cid, doc_id, None, rejected[1])
        raise rejected[2]

    async def _apply_transition(self, conn, subject, okey, d, action, target, ts, cid) -> dict:
        doc_id = d["id"]
        if action == "release":
            rows = await conn.fetch("SELECT DISTINCT sha256 FROM document_versions WHERE document_id = $1", doc_id)
            for r in rows:
                try:
                    good = await self.store.hash_file(okey, r["sha256"]) == r["sha256"]
                except BlobMissing:
                    good = False
                if not good:
                    raise ApiError(409, "integrity_still_failing")
            for r in rows:
                await conn.execute("UPDATE blobs SET verify_status = 'ok', last_verified_at = $3 "
                                   "WHERE owner_key = $1 AND sha256 = $2", okey, r["sha256"], ts)
            await conn.execute("UPDATE document_versions SET integrity = 'ok' WHERE document_id = $1", doc_id)
        deleted_at = ts if target == "deleted" else None
        purge_after = ts + timedelta(days=self.settings.retention_days) if target == "deleted" else None
        await conn.execute("UPDATE documents SET state = $2, updated_at = $3, deleted_at = $4, purge_after = $5 "
                           "WHERE id = $1", doc_id, target, ts, deleted_at, purge_after)
        await self._audit(conn, subject, EVENT_FOR_ACTION[action], cid, doc_id, None, {"from": d["state"], "to": target})
        await self._event(conn, EVENT_FOR_ACTION[action], okey, doc_id, cid, None, {"state": target})
        d = await conn.fetchrow("SELECT * FROM documents WHERE id = $1", doc_id)
        return document_dict(d, await self._current(conn, d))

    async def restore_version(self, subject: str, doc_id: uuid.UUID, version: int, cid: str) -> tuple[dict, bool]:
        """Recover an older version: its exact bytes become a NEW version (history is never rewritten)."""
        okey = owner_key(subject)
        async with self.db.acquire() as conn:
            d, row = await self._version(conn, okey, doc_id, version)
        if row["integrity"] != "ok":
            raise ApiError(409, "document_quarantined")

        async def chunks():
            for chunk in self.store.iter_file(row["owner_key"], row["sha256"]):
                yield chunk
        vm = VersionMeta(original_filename=row["original_filename"],
                         change_description=f"Restauración de la versión {version}",
                         validation={"restored_from": version, "sha256": row["sha256"]})
        return await self.ingest(subject, None, chunks(), row["size_bytes"], row["sha256"], cid,
                                 document_id=doc_id, version_meta=vm)

    # ================================================================ integrity / retention (system)
    async def quarantine_blob(self, okey: str, sha: str, status: str, cid: str) -> None:
        self.counters["integrity_failures"] += 1
        log.warning("integrity failure: blob %s… is %s", sha[:12], status)
        async with self.db.tx() as conn:
            await conn.execute("UPDATE blobs SET verify_status = $3, last_verified_at = now() "
                               "WHERE owner_key = $1 AND sha256 = $2", okey, sha, status)
            rows = await conn.fetch("UPDATE document_versions SET integrity = 'quarantined' WHERE owner_key = $1 "
                                    "AND sha256 = $2 RETURNING document_id, version", okey, sha)
            for r in rows:
                d = await conn.fetchrow("SELECT state FROM documents WHERE id = $1 FOR UPDATE", r["document_id"])
                await self._audit(conn, "system:integrity", "document.integrity_failed", cid, r["document_id"],
                                  r["version"], {"sha256": sha, "status": status})
                await self._event(conn, "document.integrity_failed", okey, r["document_id"], cid, r["version"],
                                  {"sha256": sha, "status": status})
                if d["state"] in ("stored", "archived"):
                    await conn.execute("UPDATE documents SET state = 'quarantined', updated_at = now() WHERE id = $1",
                                       r["document_id"])
                    await self._audit(conn, "system:integrity", "document.quarantined", cid, r["document_id"], None,
                                      {"from": d["state"]})
                    await self._event(conn, "document.quarantined", okey, r["document_id"], cid, None,
                                      {"state": "quarantined"})

    async def purge_due(self, cid: str, limit: int = 50) -> int:
        async with self.db.acquire() as conn:
            ids = [r["id"] for r in await conn.fetch(
                "SELECT id FROM documents WHERE state = 'deleted' AND NOT legal_hold AND purge_after <= now() "
                "ORDER BY purge_after LIMIT $1", limit)]
        done = 0
        for doc_id in ids:
            done += await self._purge(doc_id, cid)
        return done

    async def _purge(self, doc_id: uuid.UUID, cid: str) -> int:
        async with self.db.tx() as conn:
            d = await conn.fetchrow("SELECT * FROM documents WHERE id = $1 FOR UPDATE", doc_id)
            if d is None or d["state"] != "deleted" or d["legal_hold"] or d["purge_after"] > now():
                return 0
            okey = d["owner_key"]
            shas = [r["sha256"] for r in await conn.fetch(
                "DELETE FROM document_versions WHERE document_id = $1 RETURNING sha256", doc_id)]
            to_unlink = []
            for sha in sorted(set(shas)):
                await conn.execute("SELECT pg_advisory_xact_lock($1)", _lock_key(okey, sha))
                ref = await conn.fetchval("UPDATE blobs SET ref_count = ref_count - $3 WHERE owner_key = $1 AND sha256 = $2 "
                                          "RETURNING ref_count", okey, sha, shas.count(sha))
                if ref == 0:
                    await conn.execute("DELETE FROM blobs WHERE owner_key = $1 AND sha256 = $2", okey, sha)
                    to_unlink.append(sha)
            await conn.execute("UPDATE documents SET state = 'purged', title = '', tags = '[]'::jsonb, current_version = 0, "
                               "purged_at = now(), updated_at = now() WHERE id = $1", doc_id)
            await self._audit(conn, "system:retention", "document.purged", cid, doc_id, None,
                              {"versions": len(shas), "blobs_removed": len(to_unlink)})
            await self._event(conn, "document.purged", okey, doc_id, cid, None, {"state": "purged"})
            for sha in to_unlink:  # unlink while the advisory locks are still held
                self.store.delete(okey, sha)
        self.counters["purged"] += 1
        return 1

    async def verify_due(self, cid: str, limit: int = 20) -> dict:
        s = self.settings
        async with self.db.acquire() as conn:
            rows = await conn.fetch(
                "SELECT owner_key, sha256 FROM blobs WHERE verify_status = 'ok' AND (last_verified_at IS NULL OR "
                "last_verified_at < now() - make_interval(secs => $1)) ORDER BY last_verified_at NULLS FIRST LIMIT $2",
                s.verify_interval_s, limit)
        result = {"checked": 0, "failed": 0}
        for r in rows:
            okey, sha = r["owner_key"], r["sha256"]
            try:
                ok = await self.store.hash_file(okey, sha, s.verify_rate_mib_s * 1024 * 1024) == sha
                status = "ok" if ok else "corrupted"
            except BlobMissing:
                status = "missing"
            result["checked"] += 1
            if status == "ok":
                async with self.db.tx() as conn:
                    await conn.execute("UPDATE blobs SET last_verified_at = now() WHERE owner_key = $1 AND sha256 = $2",
                                       okey, sha)
            else:
                result["failed"] += 1
                await self.quarantine_blob(okey, sha, status, cid)
        return result

    async def reconcile(self, cid: str, grace_s: float, not_after: float | None = None) -> dict:
        """Repair metadata/file divergence left by crashes: stale tmp files, orphan files, missing files.

        Only files last modified before the cutoff are touched: min(now - grace_s, not_after). At start-up
        not_after is the process start time, so uploads that began after start-up are never affected.
        """
        report = {"tmp_removed": 0, "orphans_removed": 0, "missing_flagged": 0}
        cutoff = time.time() - grace_s
        if not_after is not None:
            cutoff = min(cutoff, not_after)
        for p in self.store.stale_tmp_files(cutoff):
            self.store.discard(p)
            report["tmp_removed"] += 1
        for okey, sha, path in list(self.store.object_files()):
            try:
                if path.stat().st_mtime >= cutoff:
                    continue
            except FileNotFoundError:
                continue
            async with self.db.tx() as conn:
                await conn.execute("SELECT pg_advisory_xact_lock($1)", _lock_key(okey, sha))
                exists = await conn.fetchval("SELECT 1 FROM blobs WHERE owner_key = $1 AND sha256 = $2", okey, sha)
                if not exists:
                    self.store.delete(okey, sha)
                    await self._audit(conn, "system:reconcile", "blob.orphan_removed", cid, None, None, {"sha256": sha})
                    report["orphans_removed"] += 1
        async with self.db.acquire() as conn:
            rows = await conn.fetch("SELECT owner_key, sha256 FROM blobs WHERE verify_status = 'ok'")
        for r in rows:
            if not self.store.exists(r["owner_key"], r["sha256"]):
                await self.quarantine_blob(r["owner_key"], r["sha256"], "missing", cid)
                report["missing_flagged"] += 1
        self.counters["orphans_removed"] += report["orphans_removed"]
        self.counters["tmp_removed"] += report["tmp_removed"]
        return report
