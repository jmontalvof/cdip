"""Content-addressed blob store on M03's own volume (DP-002, first iteration).

Layout (never derived from user input; only from validated hex digests):
    <root>/tmp/<random>.part                                   in-flight uploads
    <root>/objects/<owner_key 32 hex>/<ab>/<cd>/<sha256 64 hex>  committed content

Atomic write: stream into tmp/ while hashing -> fsync(file) -> os.replace into objects/ -> fsync(directory).
tmp/ and objects/ live on the same filesystem, so the rename is atomic: a reader sees either nothing or the
complete file. Storage failures are converted to the exceptions below (never raw OSError).
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Iterator

HEX32 = re.compile(r"^[0-9a-f]{32}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
CHUNK = 256 * 1024


class StorageError(Exception):
    """Unexpected storage failure."""


class InsufficientStorage(Exception):
    """The volume is full (ENOSPC/EDQUOT) or below the configured free-space floor."""


class TooLarge(Exception):
    def __init__(self, limit: int):
        super().__init__(f"content exceeds {limit} bytes")
        self.limit = limit


class BlobMissing(Exception):
    """A committed blob is not on disk."""


@dataclass
class TmpBlob:
    path: Path
    sha256: str
    size: int


def owner_key(subject: str) -> str:
    """Stable, non-reversible directory key for an owner (no raw identity on disk)."""
    return hashlib.sha256(f"cdip-m03-owner:{subject}".encode()).hexdigest()[:32]


def _storage_error(exc: OSError) -> Exception:
    if exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return InsufficientStorage(os.strerror(exc.errno))
    return StorageError(f"{type(exc).__name__}: {exc.strerror or exc}")


class BlobStore:
    def __init__(self, root: Path):
        self.root = root
        self.tmp_dir = root / "tmp"
        self.objects_dir = root / "objects"

    # ------------------------------------------------------------------ layout
    def ensure_layout(self) -> None:
        try:
            self.tmp_dir.mkdir(parents=True, exist_ok=True)
            self.objects_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise _storage_error(exc) from exc

    def path_for(self, okey: str, sha256: str) -> Path:
        if not HEX32.match(okey) or not HEX64.match(sha256):
            raise ValueError("invalid blob address")
        return self.objects_dir / okey / sha256[:2] / sha256[2:4] / sha256

    def free_bytes(self) -> int:
        st = os.statvfs(self.root)
        return st.f_bavail * st.f_frsize

    def writable(self) -> bool:
        return self.tmp_dir.is_dir() and self.objects_dir.is_dir() and os.access(self.tmp_dir, os.W_OK)

    # ------------------------------------------------------------------ write
    async def write_stream(self, chunks: AsyncIterator[bytes], limit: int) -> TmpBlob:
        """Stream into tmp/ hashing on the fly. Removes the partial file on ANY failure (incl. cancellation)."""
        path = self.tmp_dir / f"{secrets.token_hex(16)}.part"
        digest, size = hashlib.sha256(), 0
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except OSError as exc:
            raise _storage_error(exc) from exc
        async def disk(fn, *args):
            # Only file-system failures are storage errors; an OSError raised by the request body iterator
            # (e.g. ConnectionResetError when the client disconnects) must propagate unchanged.
            try:
                return await asyncio.to_thread(fn, *args)
            except OSError as exc:
                raise _storage_error(exc) from exc

        try:
            with os.fdopen(fd, "wb", buffering=0) as fh:
                pending = bytearray()
                async for chunk in chunks:
                    size += len(chunk)
                    if size > limit:
                        raise TooLarge(limit)
                    digest.update(chunk)
                    pending += chunk
                    if len(pending) >= CHUNK:
                        await disk(fh.write, bytes(pending))
                        pending.clear()
                if pending:
                    await disk(fh.write, bytes(pending))
                await disk(os.fsync, fh.fileno())
        except BaseException:
            self.discard(path)
            raise
        return TmpBlob(path, digest.hexdigest(), size)

    def discard(self, path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    def commit(self, tmp: TmpBlob, okey: str) -> bool:
        """Atomically publish tmp under its address. Returns True if this call created the object."""
        final = self.path_for(okey, tmp.sha256)
        try:
            final.parent.mkdir(parents=True, exist_ok=True)
            created = not final.exists()
            os.replace(tmp.path, final)
            os.chmod(final, 0o440)
            dfd = os.open(final.parent, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
            return created
        except OSError as exc:
            self.discard(tmp.path)
            raise _storage_error(exc) from exc

    def delete(self, okey: str, sha256: str) -> None:
        try:
            self.path_for(okey, sha256).unlink(missing_ok=True)
        except OSError as exc:
            raise _storage_error(exc) from exc

    # ------------------------------------------------------------------ read
    def exists(self, okey: str, sha256: str) -> bool:
        return self.path_for(okey, sha256).is_file()

    def iter_file(self, okey: str, sha256: str, chunk: int = CHUNK) -> Iterator[bytes]:
        path = self.path_for(okey, sha256)
        try:
            fh = open(path, "rb")
        except FileNotFoundError as exc:
            raise BlobMissing(sha256) from exc
        except OSError as exc:
            raise _storage_error(exc) from exc
        with fh:
            while True:
                data = fh.read(chunk)
                if not data:
                    return
                yield data

    async def hash_file(self, okey: str, sha256: str, rate_bytes_s: float | None = None) -> str:
        """Recompute the sha256 of a committed blob (optionally rate-limited for the shared host)."""
        digest = hashlib.sha256()
        it = self.iter_file(okey, sha256)
        while True:
            start = time.monotonic()
            data = await asyncio.to_thread(next, it, b"")
            if not data:
                break
            digest.update(data)
            if rate_bytes_s:
                wait = len(data) / rate_bytes_s - (time.monotonic() - start)
                if wait > 0:
                    await asyncio.sleep(wait)
        return digest.hexdigest()

    # ------------------------------------------------------------------ reconciliation helpers
    def stale_tmp_files(self, cutoff_ts: float) -> list[Path]:
        """In-flight files last modified before ``cutoff_ts`` (an upload being written keeps a newer mtime)."""
        out = []
        for p in self.tmp_dir.glob("*.part"):
            try:
                if p.stat().st_mtime < cutoff_ts:
                    out.append(p)
            except FileNotFoundError:
                continue
        return out

    def object_files(self) -> Iterator[tuple[str, str, Path]]:
        if not self.objects_dir.is_dir():
            return
        for okey_dir in self.objects_dir.iterdir():
            if not HEX32.match(okey_dir.name):
                continue
            for path in okey_dir.glob("*/*/*"):
                if HEX64.match(path.name) and path.parent.parent.name == path.name[:2] and path.parent.name == path.name[2:4]:
                    yield okey_dir.name, path.name, path

    def disk_usage(self) -> int:
        total = 0
        for _, _, p in self.object_files():
            try:
                total += p.stat().st_size
            except FileNotFoundError:
                pass
        return total

