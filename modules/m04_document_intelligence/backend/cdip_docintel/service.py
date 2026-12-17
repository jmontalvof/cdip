"""M04 service: event consumption (M03), asynchronous jobs with real progress, controlled retries, persistence of
derived data and the docintel.* outbox consumed by M05."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import resource
import shutil
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import DocintelSettings
from .db import Database
from .extractors import FORMAT_BY_MEDIA
from .m03_client import IntegrityMismatch, RepositoryClient, RepositoryRejected, RepositoryUnavailable
from .query import QueryError, TableQuery, read_rows, run_query

log = logging.getLogger("cdip.docintel")
BACKEND_DIR = str(Path(__file__).resolve().parents[1])  # the worker imports only this package
NS_CHUNK = uuid.UUID("6f1d3c52-0b6e-4f39-9c1a-2a7b5c4d0e04")
PROCESS_EVENTS = ("document.stored", "document.version_added")
BATCH = 500  # records inserted per statement: memory does not grow with the size of the file
REASONS_ES = {"encrypted": "El documento está cifrado con contraseña y no se puede extraer.",
              "malformed": "La estructura del archivo no se puede interpretar.",
              "too_many_pages": "El documento supera el número máximo de páginas procesables.",
              "resources": "El documento requiere más memoria de la permitida para su procesamiento.",
              "timeout": "El procesamiento superó el tiempo máximo permitido.",
              "integrity": "La copia descargada no coincide con su SHA-256: no se procesa.",
              "gone": "El documento o la versión ya no existe en el repositorio.",
              "worker": "El proceso de extracción terminó de forma inesperada.",
              "repository": "El repositorio documental no está disponible; se reintentará automáticamente."}


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if dt else None


def job_dict(r: Any) -> dict[str, Any]:
    total, done = r["pages_total"], r["pages_done"]
    pct = 100 if r["status"] == "done" else (int(done * 100 / total) if total else 0)
    return {"id": str(r["id"]), "document_id": str(r["document_id"]), "version": r["version"], "status": r["status"],
            "stage": r["stage"], "pages_total": total, "pages_done": done, "progress": min(pct, 100),
            "attempts": r["attempts"], "error": r["error"], "created_at": iso(r["created_at"]),
            "started_at": iso(r["started_at"]), "finished_at": iso(r["finished_at"]), "updated_at": iso(r["updated_at"])}


class TransientError(Exception):
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(reason)
        self.reason, self.detail = reason, detail


class JobCancelled(Exception):
    pass


def _last_record(path: Path) -> dict:
    """The summary is the last line: read only the tail of a potentially large output."""
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        fh.seek(max(0, fh.tell() - 4 * 1024 * 1024))
        lines = fh.read().splitlines()
    try:
        return json.loads(lines[-1]) if lines else {}
    except ValueError:
        return {}


class PermanentError(Exception):
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(reason)
        self.reason, self.detail = reason, detail


class DocintelService:
    def __init__(self, settings: DocintelSettings, db: Database, repo: RepositoryClient | None):
        self.settings, self.db, self.repo = settings, db, repo
        self.counters = {"events_consumed": 0, "jobs_done": 0, "jobs_failed": 0, "jobs_retried": 0, "pages_processed": 0,
                         "ocr_pages": 0, "chunks_created": 0}
        self.last_durations: list[float] = []
        self.running: dict[uuid.UUID, Any] = {}       # job id -> worker process (to cancel it)
        self.cancelled: set[uuid.UUID] = set()
        self._query_slots = asyncio.Semaphore(2)

    # ================================================================ events from M03
    async def consume_events(self) -> int:
        async with self.db.acquire() as conn:
            after = await conn.fetchval("SELECT last_seq FROM consumer_offsets WHERE source = 'M03'") or 0
        page = await self.repo.events(after)
        n = 0
        for ev in page["items"]:
            async with self.db.tx() as conn:
                await self._apply_event(conn, ev)
                await conn.execute("INSERT INTO consumer_offsets (source, last_seq) VALUES ('M03', $1) "
                                   "ON CONFLICT (source) DO UPDATE SET last_seq = EXCLUDED.last_seq", ev["seq"])
            n += 1
        self.counters["events_consumed"] += n
        return n

    async def _apply_event(self, conn, ev: dict) -> None:
        etype, data = ev["type"], ev.get("data", {})
        doc_id, owner = uuid.UUID(ev["document_id"]), data.get("owner", "")
        if etype in PROCESS_EVENTS and ev.get("version"):
            await conn.execute("INSERT INTO jobs (id, document_id, version, owner, sha256, status) VALUES ($1,$2,$3,$4,$5,'queued') "
                               "ON CONFLICT (document_id, version) DO NOTHING",
                               uuid.uuid4(), doc_id, ev["version"], owner, data.get("sha256", ""))
        elif etype == "document.purged":
            shutil.rmtree(Path(self.settings.data_dir) / "datasets" / str(doc_id), ignore_errors=True)
            await conn.execute("DELETE FROM documents WHERE document_id = $1", doc_id)  # cascades pages/tables/images/chunks
            await conn.execute("UPDATE jobs SET status = 'cancelled', stage = 'documento purgado', updated_at = now() "
                               "WHERE document_id = $1 AND status IN ('queued', 'processing', 'error')", doc_id)
            await self._outbox(conn, "docintel.document-removed", doc_id, None, owner, {"reason": "purged"})

    @staticmethod
    async def _outbox(conn, etype: str, doc_id, version, owner: str, data: dict) -> None:
        await conn.execute("INSERT INTO outbox (event_type, document_id, version, owner, data) VALUES ($1,$2,$3,$4,$5::jsonb)",
                           etype, doc_id, version, owner, json.dumps(data, ensure_ascii=False))

    # ================================================================ jobs
    async def requeue_interrupted(self) -> int:
        """Jobs left 'processing' by a crash/restart are queued again (their attempt is counted)."""
        async with self.db.tx() as conn:
            rows = await conn.fetch("UPDATE jobs SET status = 'queued', stage = 'reanudado tras reinicio', updated_at = now() "
                                    "WHERE status = 'processing' RETURNING id")
        return len(rows)

    async def claim(self) -> Any | None:
        async with self.db.tx() as conn:
            return await conn.fetchrow(
                "UPDATE jobs SET status = 'processing', attempts = attempts + 1, started_at = now(), stage = 'descargando', "
                "pages_done = 0, error = NULL, updated_at = now() WHERE id = (SELECT id FROM jobs WHERE status = 'queued' "
                "AND not_before <= now() ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *")

    async def _progress(self, job_id, done: int, total: int, stage: str) -> None:
        async with self.db.tx() as conn:
            await conn.execute("UPDATE jobs SET pages_done = $2, pages_total = $3, stage = $4, updated_at = now() WHERE id = $1 "
                               "AND status = 'processing'", job_id, done, total, stage[:120])

    async def run_one(self) -> bool:
        job = await self.claim()
        if job is None:
            return False
        s = self.settings
        work = Path(s.work_dir) / str(job["id"])
        started = time.monotonic()
        try:
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir(parents=True)
            try:
                versions = await self.repo.versions(str(job["document_id"]))
            except RepositoryRejected as exc:
                raise PermanentError("gone", str(exc))
            except RepositoryUnavailable as exc:
                raise TransientError("repository", str(exc))
            meta = next((v for v in versions if v["version"] == job["version"]), None)
            if meta is None or meta["media_type"] not in FORMAT_BY_MEDIA:
                raise PermanentError("gone")
            sha, fmt = job["sha256"] or meta["sha256"], FORMAT_BY_MEDIA[meta["media_type"]]
            # the copy, the intermediate output and the datasets need room: never fill the volume
            if shutil.disk_usage(work).free - 3 * meta["size_bytes"] < s.min_free_bytes:
                raise TransientError("resources", "espacio insuficiente en el volumen de trabajo")
            source = work / f"input.{fmt}"
            try:
                await self.repo.download(str(job["document_id"]), job["version"], sha, source)
            except RepositoryRejected as exc:
                raise PermanentError("gone", str(exc))
            except IntegrityMismatch as exc:
                raise PermanentError("integrity", str(exc))
            except RepositoryUnavailable as exc:
                raise TransientError("repository", str(exc))
            self._check_cancelled(job["id"])
            out = work / "output.ndjson"
            summary = await self._run_worker(job["id"], source, out, fmt, meta["original_filename"], meta["size_bytes"])
            if not summary.get("ok"):
                raise PermanentError(summary.get("reason", "malformed"), summary.get("detail", ""))
            self._check_cancelled(job["id"])
            await self._persist(job, sha, fmt, out, summary, time.monotonic() - started)
            self.counters["jobs_done"] += 1
            self.last_durations = (self.last_durations + [round(time.monotonic() - started, 2)])[-50:]
        except JobCancelled:
            log.info("job %s cancelled", job["id"])
        except TransientError as exc:
            await self._retry_or_fail(job, exc.reason, exc.detail)
        except PermanentError as exc:
            await self._fail(job, exc.reason, exc.detail)
        except Exception as exc:  # never lose a job silently
            log.exception("job %s failed unexpectedly", job["id"])
            await self._retry_or_fail(job, "worker", type(exc).__name__)
        finally:
            self.running.pop(job["id"], None)
            self.cancelled.discard(job["id"])
            shutil.rmtree(work, ignore_errors=True)
        return True

    def _check_cancelled(self, job_id) -> None:
        if job_id in self.cancelled:
            raise JobCancelled()

    async def cancel(self, document_id: uuid.UUID, version: int, owner: str | None) -> dict | None:
        """Stop a queued or running job (its partial data is discarded). It can be retried later."""
        async with self.db.tx() as conn:
            r = await conn.fetchrow("UPDATE jobs SET status = 'cancelled', stage = 'cancelado por el usuario', "
                                    "finished_at = now(), updated_at = now() WHERE document_id = $1 AND version = $2 "
                                    "AND status IN ('queued', 'processing') AND ($3::text IS NULL OR owner = $3) RETURNING *",
                                    document_id, version, owner)
        if r is None:
            return None
        self.cancelled.add(r["id"])
        proc = self.running.get(r["id"])
        if proc is not None and proc.returncode is None:
            proc.kill()
        return job_dict(r)

    async def _run_worker(self, job_id, source: Path, out: Path, fmt: str, name: str, size: int) -> dict:
        s = self.settings
        mem = s.worker_memory_mib * 1024 * 1024
        timeout = min(86400.0, s.worker_timeout_s + size / (1024 * 1024) * s.worker_seconds_per_mib)

        def limits():
            resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            os.nice(5)
        env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONPATH": BACKEND_DIR,
               "PYTHONDONTWRITEBYTECODE": "1", "OMP_THREAD_LIMIT": "1", "MALLOC_ARENA_MAX": "2"}
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "cdip_docintel.extract_worker", str(source), str(out), "--format", fmt, "--name", name,
            "--lang", s.ocr_lang, "--dpi", str(s.ocr_dpi), "--min-chars", str(s.min_text_chars),
            "--ocr", "1" if s.ocr_enabled else "0", "--page-timeout", str(s.ocr_page_timeout_s),
            "--max-pages", str(s.max_pages), "--chunk", str(s.chunk_chars), "--overlap", str(s.chunk_overlap),
            "--workdir", str(source.parent), "--datasets", str(source.parent / "datasets"),
            "--memory-mib", str(s.worker_memory_mib),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, stdin=asyncio.subprocess.DEVNULL,
            env=env, preexec_fn=limits, close_fds=True)
        self.running[job_id] = proc
        last = 0.0

        async def read_progress():
            nonlocal last
            async for raw in proc.stdout:
                parts = raw.decode("utf-8", "replace").strip().split(" ", 3)
                if len(parts) >= 3 and parts[0] == "PROGRESS":
                    done, total = int(parts[1]), int(parts[2])
                    if time.monotonic() - last > 0.5 or done == total:
                        last = time.monotonic()
                        await self._progress(job_id, done, total, parts[3] if len(parts) > 3 else "procesando")
        try:
            await asyncio.wait_for(asyncio.gather(read_progress(), proc.wait()), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise PermanentError("timeout")
        self._check_cancelled(job_id)
        if proc.returncode != 0 or not out.exists():
            raise TransientError("worker", f"exit {proc.returncode}")
        summary = _last_record(out)
        if summary.get("t") != "end":
            raise TransientError("worker", "salida incompleta")
        return summary

    async def _persist(self, job, sha: str, fmt: str, out: Path, summary: dict, duration: float) -> None:
        """Stream the worker output into the database in batches, inside ONE transaction, and publish the datasets."""
        doc_id, version, owner = job["document_id"], job["version"], job["owner"]
        target = Path(self.settings.data_dir) / "datasets" / str(doc_id) / str(version)
        produced = out.parent / "datasets"
        totals = {"ocr_pages": 0, "tables": 0, "images": 0, "chars": 0, "chunks": 0}
        outline: list[dict] = []
        statements = {
            "unit": ("INSERT INTO pages (document_id, version, page, width, height, rotation, source, ocr_confidence, text, "
                     "lines) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10::jsonb)",
                     lambda r: (doc_id, version, r["page"], r["width"], r["height"], r["rotation"], r["source"],
                                r["ocr_confidence"], r["text"],
                                json.dumps([{"text": ln["text"], "bbox": ln["bbox"]} for ln in r["lines"]], ensure_ascii=False))),
            "table": ("INSERT INTO tables (document_id, version, page, idx, bbox, rows) VALUES ($1,$2,$3,$4,$5::jsonb,$6::jsonb)",
                      lambda r: (doc_id, version, r["page"], r["idx"], json.dumps(r["bbox"]),
                                 json.dumps(r["rows"], ensure_ascii=False))),
            "image": ("INSERT INTO images (document_id, version, page, idx, bbox, width, height) VALUES ($1,$2,$3,$4,$5::jsonb,$6,$7)",
                      lambda r: (doc_id, version, r["page"], r["idx"], json.dumps(r["bbox"]), r["width"], r["height"])),
            "chunk": ("INSERT INTO chunks (id, document_id, version, owner, page, ordinal, text, bbox, section, source, locator) "
                      "VALUES ($1,$2,$3,$4,$5,$6,$7,$8::jsonb,$9,$10,$11::jsonb)",
                      lambda r: (uuid.uuid5(NS_CHUNK, f"{doc_id}:{version}:{r['page']}:{r['ordinal']}"), doc_id, version, owner,
                                 r["page"], r["ordinal"], r["text"], json.dumps(r["bbox"]), r["section"], r["source"],
                                 json.dumps(r["locator"], ensure_ascii=False) if r["locator"] else None)),
            "dataset": ("INSERT INTO datasets (document_id, version, idx, record) VALUES ($1,$2,$3,$4::jsonb)",
                        lambda r: (doc_id, version, r["idx"],
                                   json.dumps({k: v for k, v in r.items() if k != "t"}, ensure_ascii=False))),
        }
        async with self.db.tx() as conn:
            if await conn.fetchval("SELECT status FROM jobs WHERE id = $1 FOR UPDATE", job["id"]) != "processing":
                raise JobCancelled()
            await conn.execute("DELETE FROM documents WHERE document_id = $1 AND version = $2", doc_id, version)
            await conn.execute(
                "INSERT INTO documents (document_id, version, owner, sha256, page_count, metadata, outline, ocr_pages, "
                "table_count, image_count, chars, chunk_count, duration_s, format) "
                "VALUES ($1,$2,$3,$4,$5,'{}'::jsonb,'[]'::jsonb,0,0,0,0,0,0,$6)",
                doc_id, version, owner, sha, summary["page_count"], fmt)
            batches: dict[str, list] = {k: [] for k in statements}

            async def flush(kind: str) -> None:
                if batches[kind]:
                    await conn.executemany(statements[kind][0], batches[kind])
                    batches[kind] = []

            with open(out, encoding="utf-8") as fh:
                for line in fh:
                    r = json.loads(line)
                    kind = r["t"]
                    if kind == "outline":
                        if len(outline) < 2000:
                            outline.append({"page": r["page"], "text": r["text"]})
                        continue
                    if kind == "end":
                        continue
                    if kind == "unit":
                        totals["chars"] += len(r["text"])
                        totals["ocr_pages"] += r["source"] == "ocr"
                    elif kind in ("table", "image", "chunk"):
                        totals[kind + "s"] += 1
                    batches[kind].append(statements[kind][1](r))
                    if len(batches[kind]) >= BATCH:
                        await flush(kind)
            for kind in statements:
                await flush(kind)
            await conn.execute(
                "UPDATE documents SET metadata = $3::jsonb, outline = $4::jsonb, ocr_pages = $5, table_count = $6, "
                "image_count = $7, chars = $8, chunk_count = $9, duration_s = $10 WHERE document_id = $1 AND version = $2",
                doc_id, version, json.dumps(summary.get("metadata", {}), ensure_ascii=False),
                json.dumps(outline, ensure_ascii=False), totals["ocr_pages"], totals["tables"], totals["images"],
                totals["chars"], totals["chunks"], round(duration, 2))
            await conn.execute("UPDATE jobs SET status = 'done', stage = 'completado', pages_done = $2, pages_total = $2, "
                               "finished_at = now(), updated_at = now(), sha256 = $3 WHERE id = $1",
                               job["id"], summary["page_count"], sha)
            await self._outbox(conn, "docintel.chunks-ready", doc_id, version, owner,
                               {"chunk_count": totals["chunks"], "page_count": summary["page_count"],
                                "ocr_pages": totals["ocr_pages"], "sha256": sha})
            # inside the transaction: if the files cannot be published nothing is committed
            shutil.rmtree(target, ignore_errors=True)
            if produced.is_dir():
                target.parent.mkdir(parents=True, exist_ok=True)
                await asyncio.to_thread(shutil.move, str(produced), str(target))
        self.counters["pages_processed"] += summary["page_count"]
        self.counters["ocr_pages"] += totals["ocr_pages"]
        self.counters["chunks_created"] += totals["chunks"]

    # ================================================================ structured data
    async def datasets(self, owner, doc_id, version) -> list[dict] | None:
        async with self.db.acquire() as conn:
            if await self._doc(conn, owner, doc_id, version) is None:
                return None
            rows = await conn.fetch("SELECT record FROM datasets WHERE document_id = $1 AND version = $2 ORDER BY idx",
                                    doc_id, version)
        out = []
        for r in rows:
            record = json.loads(r["record"]) if isinstance(r["record"], str) else dict(r["record"])
            record.pop("file", None)  # internal path
            out.append({"document_id": str(doc_id), "version": version, **record})
        return out

    async def _dataset(self, owner, doc_id, version, idx: int) -> tuple[dict, str] | None:
        """(stored record, parquet path) of a dataset the owner can see; None when the document is not visible."""
        async with self.db.acquire() as conn:
            if await self._doc(conn, owner, doc_id, version) is None:
                return None
            row = await conn.fetchrow("SELECT record FROM datasets WHERE document_id = $1 AND version = $2 AND idx = $3",
                                      doc_id, version, idx)
        if row is None:
            raise QueryError("unknown_dataset", str(idx))
        record = json.loads(row["record"]) if isinstance(row["record"], str) else dict(row["record"])
        path = Path(self.settings.data_dir) / "datasets" / str(doc_id) / str(version) / f"{int(record['idx'])}.parquet"
        if not path.is_file():
            raise QueryError("dataset_unavailable")
        return record, str(path)

    def _query_dir(self) -> Path:
        path = Path(self.settings.work_dir)  # each query makes and removes its own temporary directory inside
        path.mkdir(parents=True, exist_ok=True)
        return path

    async def rows(self, owner, doc_id, version, idx: int, start: int, limit: int) -> dict | None:
        found = await self._dataset(owner, doc_id, version, idx)
        if found is None:
            return None
        record, path = found
        async with self._query_slots:
            rows = await asyncio.to_thread(read_rows, path, record, start, limit)
        return {"document_id": str(doc_id), "version": version, "dataset": idx, "sheet": record["sheet"],
                "columns": [{"letter": c["letter"], "name": c["name"]} for c in record["columns"]], "rows": rows,
                "first_row": record["first_row"], "last_row": record["last_row"]}

    async def query(self, owner, doc_id, version, query: TableQuery) -> dict | None:
        found = await self._dataset(owner, doc_id, version, query.dataset)
        if found is None:
            return None
        record, path = found
        async with self._query_slots:
            result = await asyncio.to_thread(run_query, path, record, query, memory_mib=self.settings.query_memory_mib,
                                             timeout_s=self.settings.query_timeout_s, temp_dir=str(self._query_dir()))
        return {"document_id": str(doc_id), "version": version, **result}

    async def _retry_or_fail(self, job, reason: str, detail: str) -> None:
        if job["attempts"] < self.settings.max_attempts:
            delay = self.settings.retry_backoff_s * job["attempts"]
            async with self.db.tx() as conn:
                await conn.execute("UPDATE jobs SET status = 'queued', stage = $2, error = $3, not_before = $4, updated_at = now() "
                                   "WHERE id = $1 AND status = 'processing'", job["id"], f"reintento {job['attempts']} de {self.settings.max_attempts - 1}",
                                   REASONS_ES.get(reason, reason), now() + timedelta(seconds=delay))
            self.counters["jobs_retried"] += 1
        else:
            await self._fail(job, reason, detail)

    async def _fail(self, job, reason: str, detail: str) -> None:
        async with self.db.tx() as conn:
            if not await conn.fetchval("UPDATE jobs SET status = 'error', stage = 'error', error = $2, finished_at = now(), "
                                       "updated_at = now() WHERE id = $1 AND status = 'processing' RETURNING id",
                                       job["id"], REASONS_ES.get(reason, reason)):
                return  # cancelled meanwhile
            await self._outbox(conn, "docintel.processing-failed", job["document_id"], job["version"], job["owner"],
                               {"reason": reason})
        self.counters["jobs_failed"] += 1
        log.warning("job %s failed: %s %s", job["id"], reason, detail[:200])

    async def retry(self, document_id: uuid.UUID, version: int, owner: str | None) -> dict | None:
        async with self.db.tx() as conn:
            r = await conn.fetchrow("UPDATE jobs SET status = 'queued', attempts = 0, error = NULL, stage = 'en cola', "
                                    "not_before = now(), updated_at = now() WHERE document_id = $1 AND version = $2 "
                                    "AND status IN ('error', 'cancelled') AND ($3::text IS NULL OR owner = $3) RETURNING *",
                                    document_id, version, owner)
        return job_dict(r) if r else None

    # ================================================================ reads
    async def jobs(self, owner: str | None, document_id: uuid.UUID | None, limit: int) -> list[dict]:
        async with self.db.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM jobs WHERE ($1::text IS NULL OR owner = $1) AND ($2::uuid IS NULL OR document_id = $2) "
                                    "ORDER BY created_at DESC LIMIT $3", owner, document_id, limit)
        return [job_dict(r) for r in rows]

    async def _doc(self, conn, owner, doc_id, version):
        d = await conn.fetchrow("SELECT * FROM documents WHERE document_id = $1 AND version = $2 AND ($3::text IS NULL OR owner = $3)",
                                doc_id, version, owner)
        return d

    async def document(self, owner, doc_id, version) -> dict | None:
        async with self.db.acquire() as conn:
            d = await self._doc(conn, owner, doc_id, version)
        if d is None:
            return None
        return {"document_id": str(d["document_id"]), "version": d["version"], "sha256": d["sha256"],
                "page_count": d["page_count"], "ocr_pages": d["ocr_pages"], "table_count": d["table_count"],
                "image_count": d["image_count"], "chars": d["chars"], "chunk_count": d["chunk_count"],
                "duration_s": d["duration_s"], "processed_at": iso(d["processed_at"]),
                "metadata": json.loads(d["metadata"]) if isinstance(d["metadata"], str) else d["metadata"],
                "outline": json.loads(d["outline"]) if isinstance(d["outline"], str) else d["outline"]}

    async def pages(self, owner, doc_id, version, page: int | None) -> list[dict] | None:
        async with self.db.acquire() as conn:
            if await self._doc(conn, owner, doc_id, version) is None:
                return None
            rows = await conn.fetch("SELECT * FROM pages WHERE document_id = $1 AND version = $2 AND ($3::int IS NULL OR page = $3) "
                                    "ORDER BY page", doc_id, version, page)
        return [{"page": r["page"], "width": r["width"], "height": r["height"], "rotation": r["rotation"], "source": r["source"],
                 "ocr_confidence": r["ocr_confidence"], "text": r["text"],
                 "lines": json.loads(r["lines"]) if isinstance(r["lines"], str) else r["lines"]} for r in rows]

    async def chunk_count(self, owner, doc_id, version) -> int | None:
        async with self.db.acquire() as conn:
            d = await self._doc(conn, owner, doc_id, version)
        return None if d is None else d["chunk_count"]

    async def chunks(self, owner, doc_id, version, offset: int = 0, limit: int | None = None) -> list[dict] | None:
        async with self.db.acquire() as conn:
            if await self._doc(conn, owner, doc_id, version) is None:
                return None
            rows = await conn.fetch("SELECT * FROM chunks WHERE document_id = $1 AND version = $2 ORDER BY page, ordinal "
                                    "OFFSET $3 LIMIT $4", doc_id, version, offset, limit)
        # 'locator' only where it exists (non-PDF): PDF chunks still conform to docintel.chunk@1.0.0
        return [{**({"locator": json.loads(r["locator"])} if r["locator"] else {}),
                 "id": str(r["id"]), "document_id": str(r["document_id"]), "version": r["version"], "owner": r["owner"],
                 "page": r["page"], "ordinal": r["ordinal"], "text": r["text"],
                 "bbox": json.loads(r["bbox"]) if isinstance(r["bbox"], str) else r["bbox"], "section": r["section"],
                 "source": r["source"]} for r in rows]

    async def tables(self, owner, doc_id, version) -> list[dict] | None:
        async with self.db.acquire() as conn:
            if await self._doc(conn, owner, doc_id, version) is None:
                return None
            rows = await conn.fetch("SELECT * FROM tables WHERE document_id = $1 AND version = $2 ORDER BY page, idx", doc_id, version)
        return [{"page": r["page"], "idx": r["idx"], "bbox": json.loads(r["bbox"]) if isinstance(r["bbox"], str) else r["bbox"],
                 "rows": json.loads(r["rows"]) if isinstance(r["rows"], str) else r["rows"]} for r in rows]

    async def events(self, after: int, limit: int) -> dict:
        async with self.db.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM outbox WHERE seq > $1 ORDER BY seq LIMIT $2", after, limit)
        items = [{"seq": r["seq"], "type": r["event_type"], "occurred_at": iso(r["occurred_at"]), "document_id": str(r["document_id"]),
                  "version": r["version"], "owner": r["owner"],
                  "data": json.loads(r["data"]) if isinstance(r["data"], str) else r["data"]} for r in rows]
        return {"items": items, "last_seq": items[-1]["seq"] if items else after}

    async def stats(self) -> dict:
        async with self.db.acquire() as conn:
            by = {r["status"]: r["n"] for r in await conn.fetch("SELECT status, count(*) AS n FROM jobs GROUP BY status")}
            agg = await conn.fetchrow("SELECT count(*) AS docs, coalesce(sum(page_count),0) AS pages, coalesce(sum(ocr_pages),0) AS ocr, "
                                      "coalesce(sum(table_count),0) AS tables, coalesce(sum(image_count),0) AS images, "
                                      "coalesce(sum(chunk_count),0) AS chunks, coalesce(avg(duration_s),0) AS avg_s FROM documents")
            offset = await conn.fetchval("SELECT last_seq FROM consumer_offsets WHERE source = 'M03'") or 0
        return {"generated_at": iso(now()),
                "jobs": {k: int(by.get(k, 0)) for k in ("queued", "processing", "done", "error", "cancelled")},
                "documents_processed": int(agg["docs"]), "pages": int(agg["pages"]), "ocr_pages": int(agg["ocr"]),
                "tables": int(agg["tables"]), "images": int(agg["images"]), "chunks": int(agg["chunks"]),
                "avg_processing_s": round(float(agg["avg_s"]), 2), "events_offset": int(offset)}
