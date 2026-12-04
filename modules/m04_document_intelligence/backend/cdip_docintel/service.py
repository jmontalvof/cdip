"""M04 service: event consumption (M03), asynchronous jobs with real progress, controlled retries, persistence of
derived data and the docintel.* outbox consumed by M05."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import resource
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import DocintelSettings
from .db import Database
from .m03_client import IntegrityMismatch, RepositoryClient, RepositoryRejected, RepositoryUnavailable

log = logging.getLogger("cdip.docintel")
BACKEND_DIR = str(Path(__file__).resolve().parents[1])  # the worker imports only this package
NS_CHUNK = uuid.UUID("6f1d3c52-0b6e-4f39-9c1a-2a7b5c4d0e04")
PROCESS_EVENTS = ("document.stored", "document.version_added")
REASONS_ES = {"encrypted": "El documento está cifrado con contraseña y no se puede extraer.",
              "malformed": "La estructura del PDF no se puede interpretar.",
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
            await conn.execute("UPDATE jobs SET pages_done = $2, pages_total = $3, stage = $4, updated_at = now() WHERE id = $1",
                               job_id, done, total, stage[:120])

    async def run_one(self) -> bool:
        job = await self.claim()
        if job is None:
            return False
        s = self.settings
        work = Path(s.work_dir)
        work.mkdir(parents=True, exist_ok=True)
        pdf, out = work / f"{job['id']}.pdf", work / f"{job['id']}.json"
        started = time.monotonic()
        try:
            sha = job["sha256"]
            if not sha:
                versions = await self.repo.versions(str(job["document_id"]))
                sha = next((v["sha256"] for v in versions if v["version"] == job["version"]), "")
                if not sha:
                    raise PermanentError("gone")
            try:
                await self.repo.download(str(job["document_id"]), job["version"], sha, pdf)
            except RepositoryRejected as exc:
                raise PermanentError("gone", str(exc))
            except IntegrityMismatch as exc:
                raise PermanentError("integrity", str(exc))
            except RepositoryUnavailable as exc:
                raise TransientError("repository", str(exc))
            result = await self._run_worker(job["id"], pdf, out)
            if not result.get("ok"):
                raise PermanentError(result.get("reason", "malformed"), result.get("detail", ""))
            await self._persist(job, sha, result, time.monotonic() - started)
            self.counters["jobs_done"] += 1
            self.last_durations = (self.last_durations + [round(time.monotonic() - started, 2)])[-50:]
        except TransientError as exc:
            await self._retry_or_fail(job, exc.reason, exc.detail)
        except PermanentError as exc:
            await self._fail(job, exc.reason, exc.detail)
        except Exception as exc:  # never lose a job silently
            log.exception("job %s failed unexpectedly", job["id"])
            await self._retry_or_fail(job, "worker", type(exc).__name__)
        finally:
            for p in (pdf, out):
                p.unlink(missing_ok=True)
        return True

    async def _run_worker(self, job_id, pdf: Path, out: Path) -> dict:
        s = self.settings
        mem = s.worker_memory_mib * 1024 * 1024

        def limits():
            resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            os.nice(5)
        env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONPATH": BACKEND_DIR,
               "PYTHONDONTWRITEBYTECODE": "1", "OMP_THREAD_LIMIT": "1"}
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "cdip_docintel.extract_worker", str(pdf), str(out), "--lang", s.ocr_lang,
            "--dpi", str(s.ocr_dpi), "--min-chars", str(s.min_text_chars), "--ocr", "1" if s.ocr_enabled else "0",
            "--page-timeout", str(s.ocr_page_timeout_s), "--max-pages", str(s.max_pages), "--chunk", str(s.chunk_chars),
            "--overlap", str(s.chunk_overlap), "--workdir", str(pdf.parent),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, stdin=asyncio.subprocess.DEVNULL,
            env=env, preexec_fn=limits, close_fds=True)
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
            await asyncio.wait_for(asyncio.gather(read_progress(), proc.wait()), s.worker_timeout_s)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise PermanentError("timeout")
        if proc.returncode != 0 or not out.exists():
            raise TransientError("worker", f"exit {proc.returncode}")
        return json.loads(out.read_text(encoding="utf-8"))

    async def _persist(self, job, sha: str, r: dict, duration: float) -> None:
        doc_id, version, owner = job["document_id"], job["version"], job["owner"]
        chars = sum(len(p["text"]) for p in r["pages"])
        ocr_pages = sum(1 for p in r["pages"] if p["source"] == "ocr")
        async with self.db.tx() as conn:
            await conn.execute("DELETE FROM documents WHERE document_id = $1 AND version = $2", doc_id, version)
            await conn.execute(
                "INSERT INTO documents (document_id, version, owner, sha256, page_count, metadata, outline, ocr_pages, "
                "table_count, image_count, chars, chunk_count, duration_s) VALUES ($1,$2,$3,$4,$5,$6::jsonb,$7::jsonb,$8,$9,$10,$11,$12,$13)",
                doc_id, version, owner, sha, r["page_count"], json.dumps(r["metadata"], ensure_ascii=False),
                json.dumps(r["outline"], ensure_ascii=False), ocr_pages, len(r["tables"]), len(r["images"]), chars,
                len(r["chunks"]), round(duration, 2))
            await conn.executemany(
                "INSERT INTO pages (document_id, version, page, width, height, rotation, source, ocr_confidence, text, lines) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10::jsonb)",
                [(doc_id, version, p["page"], p["width"], p["height"], p["rotation"], p["source"], p["ocr_confidence"],
                  p["text"], json.dumps([{"text": ln["text"], "bbox": ln["bbox"]} for ln in p["lines"]], ensure_ascii=False))
                 for p in r["pages"]])
            if r["tables"]:
                await conn.executemany("INSERT INTO tables (document_id, version, page, idx, bbox, rows) VALUES ($1,$2,$3,$4,$5::jsonb,$6::jsonb)",
                                       [(doc_id, version, t["page"], t["idx"], json.dumps(t["bbox"]), json.dumps(t["rows"], ensure_ascii=False))
                                        for t in r["tables"]])
            if r["images"]:
                await conn.executemany("INSERT INTO images (document_id, version, page, idx, bbox, width, height) VALUES ($1,$2,$3,$4,$5::jsonb,$6,$7)",
                                       [(doc_id, version, i["page"], i["idx"], json.dumps(i["bbox"]), i["width"], i["height"])
                                        for i in r["images"]])
            if r["chunks"]:
                await conn.executemany(
                    "INSERT INTO chunks (id, document_id, version, owner, page, ordinal, text, bbox, section, source) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$8::jsonb,$9,$10)",
                    [(uuid.uuid5(NS_CHUNK, f"{doc_id}:{version}:{c['page']}:{c['ordinal']}"), doc_id, version, owner, c["page"],
                      c["ordinal"], c["text"], json.dumps(c["bbox"]), c["section"], c["source"]) for c in r["chunks"]])
            await conn.execute("UPDATE jobs SET status = 'done', stage = 'completado', pages_done = $2, pages_total = $2, "
                               "finished_at = now(), updated_at = now(), sha256 = $3 WHERE id = $1", job["id"], r["page_count"], sha)
            await self._outbox(conn, "docintel.chunks-ready", doc_id, version, owner,
                               {"chunk_count": len(r["chunks"]), "page_count": r["page_count"], "ocr_pages": ocr_pages,
                                "sha256": sha})
        self.counters["pages_processed"] += r["page_count"]
        self.counters["ocr_pages"] += ocr_pages
        self.counters["chunks_created"] += len(r["chunks"])

    async def _retry_or_fail(self, job, reason: str, detail: str) -> None:
        if job["attempts"] < self.settings.max_attempts:
            delay = self.settings.retry_backoff_s * job["attempts"]
            async with self.db.tx() as conn:
                await conn.execute("UPDATE jobs SET status = 'queued', stage = $2, error = $3, not_before = $4, updated_at = now() "
                                   "WHERE id = $1", job["id"], f"reintento {job['attempts']} de {self.settings.max_attempts - 1}",
                                   REASONS_ES.get(reason, reason), now() + timedelta(seconds=delay))
            self.counters["jobs_retried"] += 1
        else:
            await self._fail(job, reason, detail)

    async def _fail(self, job, reason: str, detail: str) -> None:
        async with self.db.tx() as conn:
            await conn.execute("UPDATE jobs SET status = 'error', stage = 'error', error = $2, finished_at = now(), "
                               "updated_at = now() WHERE id = $1", job["id"], REASONS_ES.get(reason, reason))
            await self._outbox(conn, "docintel.processing-failed", job["document_id"], job["version"], job["owner"],
                               {"reason": reason})
        self.counters["jobs_failed"] += 1
        log.warning("job %s failed: %s %s", job["id"], reason, detail[:200])

    async def retry(self, document_id: uuid.UUID, version: int, owner: str | None) -> dict | None:
        async with self.db.tx() as conn:
            r = await conn.fetchrow("UPDATE jobs SET status = 'queued', attempts = 0, error = NULL, stage = 'en cola', "
                                    "not_before = now(), updated_at = now() WHERE document_id = $1 AND version = $2 "
                                    "AND status = 'error' AND ($3::text IS NULL OR owner = $3) RETURNING *",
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

    async def chunks(self, owner, doc_id, version) -> list[dict] | None:
        async with self.db.acquire() as conn:
            if await self._doc(conn, owner, doc_id, version) is None:
                return None
            rows = await conn.fetch("SELECT * FROM chunks WHERE document_id = $1 AND version = $2 ORDER BY page, ordinal", doc_id, version)
        return [{"id": str(r["id"]), "document_id": str(r["document_id"]), "version": r["version"], "owner": r["owner"],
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
