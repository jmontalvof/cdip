"""M05 service: consumption of docintel.* (M04) and documents.* (M03) events, indexing jobs with embedding
deduplication, version activation (only the active version is served), removal of obsolete indexes, automatic
reindexing on model change, and semantic / full-text / hybrid search restricted to the caller's documents."""

from __future__ import annotations

import hashlib
import logging
import time
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from .clients import EmbeddingUnavailable, Embedder, SourceClient, SourceRejected, SourceUnavailable
from .config import VectorSettings
from .db import Database

log = logging.getLogger("cdip.vectors")
REASONS_ES = {"source": "La inteligencia documental no está disponible; se reintentará automáticamente.",
              "embedding": "El motor de embeddings local no está disponible; se reintentará automáticamente.",
              "gone": "Los fragmentos de esa versión ya no existen.",
              "internal": "Error interno durante la indexación; se reintentará automáticamente."}
# M03 lifecycle → searchable state (deleted/quarantined/corrupted documents are never served)
M03_STATE = {"document.stored": "stored", "document.version_added": "stored", "document.restored": "stored",
             "document.released": "stored", "document.updated": None, "document.archived": "archived",
             "document.deleted": "hidden", "document.quarantined": "hidden", "document.integrity_failed": "hidden"}


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if dt else None


def normalise(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def content_hash(model: str, text: str) -> str:
    return hashlib.sha256(f"{model}\n{normalise(text)}".encode("utf-8")).hexdigest()


def vec(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


def job_dict(r: Any) -> dict[str, Any]:
    total, done = r["chunks_total"], r["chunks_done"]
    pct = 100 if r["status"] == "done" else (int(done * 100 / total) if total else 0)
    return {"id": str(r["id"]), "document_id": str(r["document_id"]), "version": r["version"], "status": r["status"],
            "reason": r["reason"], "stage": r["stage"], "chunks_total": total, "chunks_done": done, "progress": min(pct, 100),
            "reused": r["reused"], "model": r["model"], "attempts": r["attempts"], "error": r["error"],
            "created_at": iso(r["created_at"]), "started_at": iso(r["started_at"]), "finished_at": iso(r["finished_at"]),
            "updated_at": iso(r["updated_at"])}


BLOCK = 256  # fragments read from M04 and indexed at a time


class TransientError(Exception):
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(reason)
        self.reason, self.detail = reason, detail


class VectorService:
    def __init__(self, settings: VectorSettings, db: Database, docintel: SourceClient | None,
                 repository: SourceClient | None, embedder: Embedder | None):
        self.settings, self.db, self.docintel, self.repository, self.embedder = settings, db, docintel, repository, embedder
        self.counters = {"events_m04": 0, "events_m03": 0, "jobs_done": 0, "jobs_failed": 0, "jobs_retried": 0,
                         "embeddings_computed": 0, "embeddings_reused": 0, "searches": 0}
        self.search_latencies: list[int] = []

    # ================================================================ events
    async def _offset(self, source: str) -> int:
        async with self.db.acquire() as conn:
            return await conn.fetchval("SELECT last_seq FROM consumer_offsets WHERE source = $1", source) or 0

    async def _consume(self, source: str, client: SourceClient, apply) -> int:
        page = await client.events(await self._offset(source))
        for ev in page["items"]:
            async with self.db.tx() as conn:
                await apply(conn, ev)
                await conn.execute("INSERT INTO consumer_offsets (source, last_seq) VALUES ($1, $2) "
                                   "ON CONFLICT (source) DO UPDATE SET last_seq = EXCLUDED.last_seq", source, ev["seq"])
        return len(page["items"])

    async def consume_docintel(self) -> int:
        n = await self._consume("M04", self.docintel, self._apply_docintel)
        self.counters["events_m04"] += n
        return n

    async def consume_repository(self) -> int:
        n = await self._consume("M03", self.repository, self._apply_repository)
        self.counters["events_m03"] += n
        return n

    async def _ensure_doc(self, conn, doc_id: uuid.UUID, owner: str) -> None:
        await conn.execute("INSERT INTO documents (document_id, owner) VALUES ($1, $2) ON CONFLICT (document_id) DO NOTHING",
                           doc_id, owner)

    async def _apply_docintel(self, conn, ev: dict) -> None:
        doc_id, owner = uuid.UUID(ev["document_id"]), ev["owner"]
        if ev["type"] == "docintel.chunks-ready":
            await self._ensure_doc(conn, doc_id, owner)
            await self._enqueue(conn, doc_id, ev["version"], owner, "nueva versión procesada")
            await conn.execute("UPDATE documents SET latest_version = GREATEST(coalesce(latest_version, 0), $2), updated_at = now() "
                               "WHERE document_id = $1", doc_id, ev["version"])
        elif ev["type"] == "docintel.document-removed":
            await self._remove(conn, doc_id)

    async def _apply_repository(self, conn, ev: dict) -> None:
        doc_id, etype = uuid.UUID(ev["document_id"]), ev["type"]
        if etype == "document.purged":
            await self._remove(conn, doc_id)
            return
        state = M03_STATE.get(etype)
        if state is None:
            return
        await self._ensure_doc(conn, doc_id, ev.get("data", {}).get("owner", ""))
        await conn.execute("UPDATE documents SET state = $2, updated_at = now() WHERE document_id = $1", doc_id, state)

    @staticmethod
    async def _remove(conn, doc_id: uuid.UUID) -> None:
        await conn.execute("DELETE FROM documents WHERE document_id = $1", doc_id)  # cascades chunks
        await conn.execute("UPDATE index_jobs SET status = 'cancelled', stage = 'documento eliminado', updated_at = now() "
                           "WHERE document_id = $1 AND status IN ('queued', 'indexing', 'error')", doc_id)

    @staticmethod
    async def _enqueue(conn, doc_id, version: int, owner: str, reason: str) -> None:
        await conn.execute(
            "INSERT INTO index_jobs (id, document_id, version, owner, reason, status) VALUES ($1,$2,$3,$4,$5,'queued') "
            "ON CONFLICT (document_id, version) DO UPDATE SET status = 'queued', reason = EXCLUDED.reason, attempts = 0, "
            "error = NULL, stage = 'en cola', chunks_done = 0, not_before = now(), updated_at = now() "
            "WHERE index_jobs.status <> 'indexing'", uuid.uuid4(), doc_id, version, owner, reason)

    # ================================================================ jobs
    async def requeue_interrupted(self) -> int:
        async with self.db.tx() as conn:
            rows = await conn.fetch("UPDATE index_jobs SET status = 'queued', stage = 'reanudado tras reinicio', updated_at = now() "
                                    "WHERE status = 'indexing' RETURNING id")
        return len(rows)

    async def reindex_stale_model(self) -> int:
        """Automatic reindexing when the configured embedding model changes."""
        async with self.db.tx() as conn:
            rows = await conn.fetch("SELECT DISTINCT c.document_id, c.version, c.owner FROM chunks c WHERE c.model <> $1",
                                    self.settings.embed_model)
            for r in rows:
                await self._enqueue(conn, r["document_id"], r["version"], r["owner"], "cambio de modelo de embeddings")
        return len(rows)

    async def reindex(self, document_id: uuid.UUID | None, owner: str | None) -> int:
        """Requeue the active version of one document (or all, admin) for reindexing."""
        async with self.db.tx() as conn:
            rows = await conn.fetch("SELECT document_id, coalesce(latest_version, active_version) AS v, owner FROM documents "
                                    "WHERE ($1::uuid IS NULL OR document_id = $1) AND ($2::text IS NULL OR owner = $2) "
                                    "AND coalesce(latest_version, active_version) IS NOT NULL", document_id, owner)
            for r in rows:
                await self._enqueue(conn, r["document_id"], r["v"], r["owner"], "reindexación solicitada")
        return len(rows)

    async def claim(self) -> Any | None:
        async with self.db.tx() as conn:
            return await conn.fetchrow(
                "UPDATE index_jobs SET status = 'indexing', attempts = attempts + 1, started_at = now(), stage = 'leyendo fragmentos', "
                "chunks_done = 0, reused = 0, error = NULL, updated_at = now() WHERE id = (SELECT id FROM index_jobs "
                "WHERE status = 'queued' AND not_before <= now() ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *")

    async def run_one(self) -> bool:
        job = await self.claim()
        if job is None:
            return False
        try:
            await self._index(job)
            self.counters["jobs_done"] += 1
        except TransientError as exc:
            await self._retry_or_fail(job, exc.reason, exc.detail)
        except SourceRejected:
            await self._finish_error(job, "gone")
        except Exception as exc:
            log.exception("index job %s failed unexpectedly", job["id"])
            await self._retry_or_fail(job, "internal", type(exc).__name__)
        return True

    async def _index(self, job) -> None:
        """Index block by block (bounded memory whatever the size of the document). The new version is served only
        when ALL its blocks are indexed (activation at the end)."""
        s, doc_id, version, owner = self.settings, job["document_id"], job["version"], job["owner"]
        offset = done = reused = 0
        seen: list[uuid.UUID] = []
        while True:
            try:
                page = await self.docintel.chunks(str(doc_id), version, offset, BLOCK)
            except SourceUnavailable as exc:
                raise TransientError("source", str(exc))
            chunks = page["items"]
            total = page.get("total", len(chunks))
            async with self.db.tx() as conn:
                if not await conn.fetchval("UPDATE index_jobs SET chunks_total = $2, model = $3, stage = 'calculando "
                                           "embeddings', updated_at = now() WHERE id = $1 AND status = 'indexing' RETURNING id",
                                           job["id"], total, s.embed_model):
                    return  # cancelled or document removed
            if chunks:
                reused += await self._index_block(job, chunks, done)
                done += len(chunks)
                offset += len(chunks)
                seen += [uuid.UUID(c["id"]) for c in chunks]
            if not chunks or "total" not in page or offset >= total:
                break
        self.counters["embeddings_reused"] += reused
        async with self.db.tx() as conn:
            if not await conn.fetchval("SELECT 1 FROM index_jobs WHERE id = $1 AND status = 'indexing' FOR UPDATE", job["id"]):
                return
            await conn.execute("DELETE FROM chunks WHERE document_id = $1 AND version = $2 AND NOT (id = ANY($3::uuid[]))",
                               doc_id, version, seen)
            # activation: the newest fully indexed version becomes the one served; older indexes are obsolete
            active = await conn.fetchval(
                "UPDATE documents SET active_version = $2, updated_at = now() WHERE document_id = $1 "
                "AND (active_version IS NULL OR active_version <= $2) RETURNING active_version", doc_id, version)
            if active is not None and not s.keep_old_versions:
                await conn.execute("DELETE FROM chunks WHERE document_id = $1 AND version < $2", doc_id, version)
            await conn.execute("UPDATE index_jobs SET status = 'done', stage = $2, chunks_done = chunks_total, reused = $3, "
                               "finished_at = now(), updated_at = now() WHERE id = $1", job["id"],
                               "activa" if active is not None else "indexada (versión anterior)", reused)

    async def _index_block(self, job, chunks: list[dict], done: int) -> int:
        """Embed and store one block; returns how many embeddings were reused."""
        s, doc_id, version, owner = self.settings, job["document_id"], job["version"], job["owner"]
        hashes = [content_hash(s.embed_model, c["text"]) for c in chunks]
        async with self.db.acquire() as conn:
            cached = {r["content_hash"]: r["e"] for r in await conn.fetch(
                "SELECT content_hash, embedding::text AS e FROM embedding_cache WHERE content_hash = ANY($1::text[])", hashes)}
        vectors: dict[str, str] = dict(cached)
        # identical texts inside the block are embedded once
        missing = list({h: c["text"] for h, c in zip(hashes, chunks) if h not in vectors}.items())
        reused = len(chunks) - len(missing)
        for i in range(0, len(missing), s.embed_batch):
            batch = missing[i:i + s.embed_batch]
            try:
                emb = await self.embedder.embed([normalise(t) for _, t in batch])
            except EmbeddingUnavailable as exc:
                raise TransientError("embedding", str(exc))
            async with self.db.tx() as conn:
                for (h, _), e in zip(batch, emb):
                    vectors[h] = vec(e)
                    await conn.execute("INSERT INTO embedding_cache (content_hash, model, embedding) VALUES ($1,$2,$3::vector) "
                                       "ON CONFLICT (content_hash) DO NOTHING", h, s.embed_model, vectors[h])
                await conn.execute("UPDATE index_jobs SET chunks_done = $2, updated_at = now() WHERE id = $1 "
                                   "AND status = 'indexing'", job["id"], done + min(reused + i + len(batch), len(chunks)))
            self.counters["embeddings_computed"] += len(batch)
        async with self.db.tx() as conn:
            if await conn.fetchval("SELECT 1 FROM documents WHERE document_id = $1 FOR SHARE", doc_id) is None:
                return reused  # removed meanwhile: its job is already cancelled
            await conn.executemany(
                "INSERT INTO chunks (id, document_id, version, owner, page, ordinal, section, source, bbox, text, content_hash, "
                "model, embedding, tsv, locator) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb,$10,$11,$12,$13::vector, "
                "to_tsvector($14::regconfig, $10), $15::jsonb) ON CONFLICT (id) DO UPDATE SET text = EXCLUDED.text, "
                "section = EXCLUDED.section, source = EXCLUDED.source, bbox = EXCLUDED.bbox, content_hash = EXCLUDED.content_hash, "
                "model = EXCLUDED.model, embedding = EXCLUDED.embedding, tsv = EXCLUDED.tsv, locator = EXCLUDED.locator",
                [(uuid.UUID(c["id"]), doc_id, version, owner, c["page"], c["ordinal"], c.get("section"), c["source"],
                  _json(c["bbox"]), c["text"], h, s.embed_model, vectors[h], s.text_search_config,
                  _json(c["locator"]) if c.get("locator") else None)
                 for c, h in zip(chunks, hashes)])
            await conn.execute("UPDATE index_jobs SET chunks_done = $2, updated_at = now() WHERE id = $1 AND status = 'indexing'",
                               job["id"], done + len(chunks))
            if cached:
                await conn.execute("UPDATE embedding_cache SET hits = hits + 1 WHERE content_hash = ANY($1::text[])",
                                   list(cached))
        return reused

    async def cancel(self, document_id: uuid.UUID, version: int, owner: str | None) -> dict | None:
        """Stop a queued or running indexing job; blocks already written are never served (version not activated)."""
        async with self.db.tx() as conn:
            r = await conn.fetchrow("UPDATE index_jobs SET status = 'cancelled', stage = 'cancelado por el usuario', "
                                    "finished_at = now(), updated_at = now() WHERE document_id = $1 AND version = $2 "
                                    "AND status IN ('queued', 'indexing') AND ($3::text IS NULL OR owner = $3) RETURNING *",
                                    document_id, version, owner)
        return job_dict(r) if r else None

    async def _retry_or_fail(self, job, reason: str, detail: str) -> None:
        if job["attempts"] < self.settings.max_attempts:
            async with self.db.tx() as conn:
                await conn.execute("UPDATE index_jobs SET status = 'queued', stage = $2, error = $3, not_before = $4, "
                                   "updated_at = now() WHERE id = $1 AND status = 'indexing'", job["id"],
                                   f"reintento {job['attempts']} de {self.settings.max_attempts - 1}", REASONS_ES[reason],
                                   now() + timedelta(seconds=self.settings.retry_backoff_s * job["attempts"]))
            self.counters["jobs_retried"] += 1
        else:
            await self._finish_error(job, reason)
        log.warning("index job %s: %s %s", job["id"], reason, detail[:200])

    async def _finish_error(self, job, reason: str) -> None:
        async with self.db.tx() as conn:
            await conn.execute("UPDATE index_jobs SET status = 'error', stage = 'error', error = $2, finished_at = now(), "
                               "updated_at = now() WHERE id = $1 AND status = 'indexing'", job["id"], REASONS_ES[reason])
        self.counters["jobs_failed"] += 1

    # ================================================================ search
    async def search(self, query: str, mode: str, owner: str | None, document_ids: list[uuid.UUID] | None,
                     version: int | None, limit: int, caller_kind: str) -> dict:
        s = self.settings
        started = time.monotonic()
        pool = limit * 4
        semantic: list[Any] = []
        textual: list[Any] = []
        where = ("d.state IN ('stored', 'archived') AND ($1::text IS NULL OR c.owner = $1) "
                 "AND ($2::uuid[] IS NULL OR c.document_id = ANY($2)) "
                 "AND (CASE WHEN $3::int IS NULL THEN c.version = d.active_version ELSE c.version = $3 END)")
        cols = ("c.id, c.document_id, c.version, c.page, c.ordinal, c.section, c.source, c.bbox::text AS bbox, c.text, "
                "c.locator::text AS locator")
        if mode in ("semantic", "hybrid"):
            try:
                qv = vec((await self.embedder.embed([normalise(query)]))[0])
            except EmbeddingUnavailable:
                if mode == "semantic":
                    raise
                qv = None  # hybrid degrades to full-text when the runtime is down; reported in the response
            if qv is not None:
                async with self.db.tx() as conn:
                    await conn.execute("SET LOCAL hnsw.ef_search = 100")
                    await conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
                    semantic = await conn.fetch(
                        f"SELECT {cols}, 1 - (c.embedding <=> $4::vector) AS score FROM chunks c JOIN documents d "
                        f"USING (document_id) WHERE {where} ORDER BY c.embedding <=> $4::vector LIMIT $5",
                        owner, document_ids, version, qv, pool)
        else:
            qv = None
        if mode in ("text", "hybrid"):
            async with self.db.acquire() as conn:
                textual = await conn.fetch(
                    f"SELECT {cols}, ts_rank_cd(c.tsv, qq.q) AS score FROM chunks c JOIN documents d USING (document_id), "
                    f"(SELECT string_agg(quote_literal(l), ' | ')::tsquery AS q FROM unnest(tsvector_to_array(to_tsvector($4::regconfig, $5))) l) qq "
                    f"WHERE {where} AND qq.q IS NOT NULL AND c.tsv @@ qq.q ORDER BY score DESC LIMIT $6",
                    owner, document_ids, version, s.text_search_config, query, pool)
        items = self._fuse(semantic, textual, mode, limit)
        took = int((time.monotonic() - started) * 1000)
        self.counters["searches"] += 1
        self.search_latencies = (self.search_latencies + [took])[-200:]
        try:
            async with self.db.tx() as conn:
                await conn.execute("INSERT INTO search_log (mode, results, latency_ms, caller_kind) VALUES ($1,$2,$3,$4)",
                                   mode, len(items), took, caller_kind)
        except Exception:  # telemetry never breaks a search
            log.warning("search_log insert failed")
        return {"query": query, "mode": mode, "model": s.embed_model,
                "degraded": mode == "hybrid" and qv is None, "took_ms": took, "items": items}

    def _fuse(self, semantic, textual, mode: str, limit: int) -> list[dict]:
        k = self.settings.rrf_k
        rows: dict[uuid.UUID, dict] = {}
        for kind, result in (("semantic", semantic), ("text", textual)):
            for rank, r in enumerate(result, start=1):
                item = rows.setdefault(r["id"], {
                    "chunk_id": str(r["id"]), "document_id": str(r["document_id"]), "version": r["version"], "page": r["page"],
                    "ordinal": r["ordinal"], "section": r["section"], "source": r["source"], "bbox": _loads(r["bbox"]),
                    "text": r["text"], "score": 0.0, "semantic_score": None, "text_score": None,
                    # only non-PDF fragments carry a locator: PDF results still conform to search-result@1.0.0
                    **({"locator": _loads(r["locator"])} if r["locator"] else {})})
                item[f"{kind}_score"] = round(float(r["score"]), 6)
                item["score"] += 1.0 / (k + rank) if mode == "hybrid" else float(r["score"])
        out = sorted(rows.values(), key=lambda x: x["score"], reverse=True)[:limit]
        for x in out:
            x["score"] = round(x["score"], 6)
        return out

    # ================================================================ reads
    async def jobs(self, owner: str | None, document_id: uuid.UUID | None, limit: int) -> list[dict]:
        async with self.db.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM index_jobs WHERE ($1::text IS NULL OR owner = $1) "
                                    "AND ($2::uuid IS NULL OR document_id = $2) ORDER BY created_at DESC LIMIT $3",
                                    owner, document_id, limit)
        return [job_dict(r) for r in rows]

    async def document(self, owner: str | None, document_id: uuid.UUID) -> dict | None:
        async with self.db.acquire() as conn:
            d = await conn.fetchrow("SELECT * FROM documents WHERE document_id = $1 AND ($2::text IS NULL OR owner = $2)",
                                    document_id, owner)
            if d is None:
                return None
            per = await conn.fetch("SELECT version, count(*) AS n FROM chunks WHERE document_id = $1 GROUP BY version ORDER BY version",
                                   document_id)
        return {"document_id": str(d["document_id"]), "state": d["state"], "active_version": d["active_version"],
                "latest_version": d["latest_version"], "indexed_versions": [{"version": r["version"], "chunks": r["n"]} for r in per],
                "up_to_date": d["active_version"] is not None and d["active_version"] == d["latest_version"],
                "updated_at": iso(d["updated_at"])}

    async def stats(self) -> dict:
        async with self.db.acquire() as conn:
            by = {r["status"]: r["n"] for r in await conn.fetch("SELECT status, count(*) AS n FROM index_jobs GROUP BY status")}
            agg = await conn.fetchrow(
                "SELECT (SELECT count(*) FROM chunks) AS chunks, (SELECT count(*) FROM documents WHERE active_version IS NOT NULL) AS docs, "
                "(SELECT count(*) FROM documents WHERE state = 'hidden') AS hidden, (SELECT count(*) FROM embedding_cache) AS cache, "
                "(SELECT coalesce(sum(hits), 0) FROM embedding_cache) AS hits, "
                "(SELECT count(*) FROM search_log WHERE at > now() - interval '24 hours') AS q24, "
                "(SELECT coalesce(avg(latency_ms), 0) FROM search_log WHERE at > now() - interval '24 hours') AS lat")
            offsets = {r["source"]: r["last_seq"] for r in await conn.fetch("SELECT * FROM consumer_offsets")}
        return {"generated_at": iso(now()), "model": self.settings.embed_model, "dimension": self.settings.embed_dim,
                "jobs": {k: int(by.get(k, 0)) for k in ("queued", "indexing", "done", "error", "cancelled")},
                "documents_indexed": int(agg["docs"]), "documents_hidden": int(agg["hidden"]), "chunks": int(agg["chunks"]),
                "embeddings_cached": int(agg["cache"]), "embeddings_reused": int(agg["hits"]),
                "searches_24h": int(agg["q24"]), "avg_search_ms_24h": round(float(agg["lat"]), 1),
                "offsets": {"M03": int(offsets.get("M03", 0)), "M04": int(offsets.get("M04", 0))}}


def _json(v) -> str:
    import json
    return json.dumps(v)


def _loads(v):
    import json
    return json.loads(v) if isinstance(v, str) else v
