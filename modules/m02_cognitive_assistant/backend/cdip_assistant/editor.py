"""Editor sessions: working copies of a stored version, kept in the container tmpfs until the user confirms.

Flow (directive §11): analyse → (operations on the copy, each declaring its zones) → validate (fidelity.py) →
preview (the browser renders the draft) → confirm → save as a NEW version in the repository with its change description
and validation report. The repository then triggers re-extraction and re-indexing; the new version only becomes the
searchable one when indexing completes (M05), so obsolete content is never served as current.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import Request

from . import fidelity
from .bff import Gateway, UpstreamDown
from .config import AssistantSettings
from .pdfedit import ALL_OPERATIONS, Draft, EditError, PageRecord, analyse, extract_pages

log = logging.getLogger("cdip.assistant")
MAX_UNDO = 10
MAX_IMAGE_BYTES = 5 * 1024 * 1024


class EditorFailure(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


@dataclass
class Session:
    id: str
    owner: str
    author: str
    document_id: str
    version: int
    title: str
    filename: str
    dir: Path
    analysis: dict[str, Any]
    draft: Draft
    history: list[str] = field(default_factory=list)
    undo: list[tuple[Path, list[dict[str, Any]], list[str]]] = field(default_factory=list)
    validation: tuple[str, dict[str, Any]] | None = None
    created: float = field(default_factory=time.monotonic)
    touched: float = field(default_factory=time.monotonic)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def original(self) -> Path:
        return self.dir / "original.pdf"

    def state_key(self) -> str:
        h = hashlib.sha256(self.draft.path.read_bytes())
        h.update(json.dumps([p.to_dict() for p in self.draft.pages]).encode())
        return h.hexdigest()

    def view(self) -> dict[str, Any]:
        v = self.validation[1] if self.validation and self.validation[0] == self.state_key() else None
        return {"id": self.id, "document_id": self.document_id, "version": self.version, "title": self.title,
                "pages": len(self.draft.pages), "page_map": [p.to_dict() for p in self.draft.pages],
                "analysis": self.analysis, "history": self.history, "can_undo": bool(self.undo),
                "modified": bool(self.history), "validation": v}


class EditorService:
    def __init__(self, settings: AssistantSettings, gateway: Gateway):
        self.s = settings
        self.gw = gateway
        self.sessions: dict[str, Session] = {}
        self.sem = asyncio.Semaphore(settings.editor_concurrency)
        self.counters = {"sessions": 0, "operations": 0, "refused": 0, "validations": 0, "validations_failed": 0,
                         "versions_saved": 0, "split_documents": 0}

    # ------------------------------------------------------------------ lifecycle
    def _dir(self) -> Path:
        self.s.editor_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        return self.s.editor_dir

    def get(self, sid: str, owner: str) -> Session:
        sess = self.sessions.get(sid)
        if sess is None or sess.owner != owner:  # another user's session does not exist for this user
            raise EditorFailure(404, "not_found", "La sesión de edición no existe o ha caducado.")
        sess.touched = time.monotonic()
        return sess

    def close(self, sess: Session) -> None:
        self.sessions.pop(sess.id, None)
        shutil.rmtree(sess.dir, ignore_errors=True)

    def sweep(self) -> int:
        now = time.monotonic()
        expired = [s for s in self.sessions.values() if now - s.touched > self.s.editor_ttl_s]
        for s in expired:
            self.close(s)
        return len(expired)

    async def sweep_forever(self) -> None:
        while True:
            await asyncio.sleep(60)
            try:
                self.sweep()
            except Exception:
                log.exception("editor sweep error")

    async def _download(self, request: Request, doc_id: str, version: int, dest: Path) -> None:
        tok = self.gw.token(request)
        base = self.s.repository_url
        if not base or not tok:
            raise EditorFailure(503, "service_unavailable", "El repositorio de documentos no está disponible.")
        size = 0
        try:
            async with self.gw.client.stream("GET", f"{base}/api/v1/documents/{doc_id}/versions/{version}/content",
                                             headers={"Authorization": f"Bearer {tok}", "X-Correlation-ID": request.state.cid}) as r:
                if r.status_code == 404:
                    raise EditorFailure(404, "not_found", "El documento o la versión no existen.")
                if r.status_code in (401, 403):
                    raise EditorFailure(r.status_code, "forbidden", "No tienes acceso a este documento.")
                if r.status_code != 200:
                    raise EditorFailure(503, "service_unavailable", "No se ha podido obtener el documento.")
                with dest.open("wb") as f:
                    async for chunk in r.aiter_bytes():
                        size += len(chunk)
                        if size > self.s.editor_max_bytes:
                            raise EditorFailure(413, "too_large", "El documento supera el tamaño máximo del editor "
                                                f"({self.s.editor_max_bytes // (1024 * 1024)} MB).")
                        f.write(chunk)
        except EditorFailure:
            dest.unlink(missing_ok=True)
            raise
        except Exception as exc:
            dest.unlink(missing_ok=True)
            raise EditorFailure(503, "service_unavailable", "No se ha podido obtener el documento.") from exc

    async def create(self, request: Request, owner: str, author: str, document_id: str, version: int | None) -> Session:
        self.sweep()
        mine = [s for s in self.sessions.values() if s.owner == owner]
        if len(mine) >= self.s.editor_max_sessions_per_user:
            raise EditorFailure(429, "too_many_sessions", "Tienes demasiadas ediciones abiertas. Cierra alguna antes de "
                                f"abrir otra (máximo {self.s.editor_max_sessions_per_user}).")
        if len(self.sessions) >= self.s.editor_max_sessions:
            raise EditorFailure(429, "busy", "El editor está ocupado. Inténtalo de nuevo en unos minutos.")
        try:
            r = await self.gw.call(request, "files", "GET", f"documents/{document_id}")
        except UpstreamDown as exc:
            raise EditorFailure(503, "service_unavailable", "El repositorio de documentos no está disponible.") from exc
        if r.status_code != 200:
            raise EditorFailure(404 if r.status_code in (403, 404) else 503, "not_found", "El documento no existe.")
        doc = r.json()
        version = version or doc.get("current_version")
        if not version:
            raise EditorFailure(409, "no_content", "El documento no tiene contenido.")
        rv = await self.gw.call(request, "files", "GET", f"documents/{document_id}/versions")
        meta = next((v for v in rv.json().get("items", []) if v.get("version") == version), None) if rv.status_code == 200 else None
        if meta is None:
            raise EditorFailure(404, "not_found", "La versión no existe.")
        sid = str(uuid.uuid4())
        d = self._dir() / sid
        d.mkdir(mode=0o700)
        try:
            await self._download(request, document_id, version, d / "original.pdf")
            async with self.sem:
                analysis = await asyncio.to_thread(analyse, d / "original.pdf", self.s.editor_max_pages)
                draft = await asyncio.to_thread(Draft.start, d / "original.pdf", d / "draft.pdf") \
                    if analysis.get("pages") else None
        except Exception:
            shutil.rmtree(d, ignore_errors=True)
            raise
        if draft is None:
            shutil.rmtree(d, ignore_errors=True)
            raise EditorFailure(422, "not_editable", analysis.get("reason") or "El documento no se puede abrir.")
        sess = Session(sid, owner, author, document_id, version, doc.get("title", "Documento"),
                       meta.get("original_filename") or "documento.pdf", d, analysis, draft)
        self.sessions[sid] = sess
        self.counters["sessions"] += 1
        return sess

    # ------------------------------------------------------------------ operations
    async def apply(self, request: Request, sess: Session, op: dict[str, Any]) -> Session:
        kind = op.get("op")
        if kind not in ALL_OPERATIONS or kind == "split":
            raise EditorFailure(422, "invalid_operation", "Operación no válida.")
        if not sess.analysis.get("editable"):
            raise EditorFailure(409, "not_editable", sess.analysis.get("reason") or "El documento no se puede editar.")
        async with sess.lock:
            merge_path = None
            if kind == "add_image":
                raw = op.pop("image_base64", None)
                try:
                    data = base64.b64decode(raw or "", validate=True)
                except (ValueError, TypeError) as exc:
                    raise EditorFailure(422, "invalid_image", "Imagen no válida.") from exc
                if not data or len(data) > MAX_IMAGE_BYTES:
                    raise EditorFailure(422, "invalid_image", "La imagen está vacía o supera 5 MB.")
                op["image_bytes"] = data
            if kind == "merge":
                other, ver = str(op.get("document_id", "")), op.get("version")
                try:
                    uuid.UUID(other)
                except ValueError as exc:
                    raise EditorFailure(422, "invalid_request", "Documento no válido.") from exc
                if not ver:
                    r = await self.gw.call(request, "files", "GET", f"documents/{other}")
                    if r.status_code != 200:
                        raise EditorFailure(404, "not_found", "El documento a combinar no existe.")
                    ver = r.json().get("current_version")
                merge_path = sess.dir / "merge.pdf"
                await self._download(request, other, int(ver), merge_path)
            snap = sess.dir / f"undo-{len(sess.history)}-{uuid.uuid4().hex[:6]}.pdf"
            shutil.copyfile(sess.draft.path, snap)
            pages_before = [p.to_dict() for p in sess.draft.pages]
            try:
                async with self.sem:
                    summary = await asyncio.to_thread(sess.draft.apply, op, sess.analysis["operations"], sess.author, merge_path)
            except EditError as exc:
                snap.unlink(missing_ok=True)
                sess.draft.pages = [PageRecord.from_dict(p) for p in pages_before]
                self.counters["refused"] += 1
                raise EditorFailure(422, exc.code, exc.message) from exc
            finally:
                if merge_path:
                    merge_path.unlink(missing_ok=True)
            sess.undo.append((snap, pages_before, list(sess.history)))
            if len(sess.undo) > MAX_UNDO:
                old = sess.undo.pop(0)
                old[0].unlink(missing_ok=True)
            sess.history.append(summary)
            self.counters["operations"] += 1
        return sess

    async def undo(self, sess: Session) -> Session:
        async with sess.lock:
            if not sess.undo:
                raise EditorFailure(409, "nothing_to_undo", "No hay cambios que deshacer.")
            snap, pages, history = sess.undo.pop()
            shutil.move(snap, sess.draft.path)
            sess.draft.pages = [PageRecord.from_dict(p) for p in pages]
            sess.history = history
        return sess

    # ------------------------------------------------------------------ validation / confirmation
    async def validate(self, sess: Session) -> dict[str, Any]:
        key = sess.state_key()
        if sess.validation and sess.validation[0] == key:
            return sess.validation[1]
        async with self.sem:
            report = await asyncio.to_thread(fidelity.validate, sess.original, sess.draft.path, sess.draft.pages,
                                             sess.history, scale=self.s.validate_scale, max_pages=self.s.validate_max_pages)
        self.counters["validations"] += 1
        if not report["passed"]:
            self.counters["validations_failed"] += 1
        sess.validation = (key, report)
        return report

    @staticmethod
    def compact(report: dict[str, Any]) -> dict[str, Any]:
        """Report stored with the version in the repository (≤ 16 KB)."""
        out = dict(report)
        for key in ("visual_pages", "deleted_pages", "new_pages"):
            if len(json.dumps(out, ensure_ascii=False)) > 15000:
                out[key] = out.get(key, [])[:5]
        if len(json.dumps(out, ensure_ascii=False)) > 15000:
            out["checks"] = [c for c in out["checks"] if not c["ok"]][:10]
            out["operations"] = out["operations"][-10:]
        return out

    async def commit(self, request: Request, sess: Session, description: str) -> dict[str, Any]:
        if not sess.history:
            raise EditorFailure(409, "no_changes", "No hay cambios que guardar.")
        report = await self.validate(sess)
        if not report["passed"]:
            raise EditorFailure(409, "validation_failed", "La validación de fidelidad no se ha superado; los cambios no se "
                                "guardan. Revisa el informe de validación.")
        desc = (description.strip() or "; ".join(sess.history))[:500]
        meta = {"original_filename": sess.filename, "change_description": desc,
                "validation": {"source": "editor", **self.compact(report)}}
        result = await self._upload(request, f"documents/{sess.document_id}/versions", sess.draft.path,
                                    {"X-CDIP-Version-Metadata": _b64(meta)})
        self.counters["versions_saved"] += 1
        self.close(sess)
        return result

    async def split(self, request: Request, sess: Session, ranges: list[tuple[int, int]]) -> list[dict[str, Any]]:
        if not ranges or len(ranges) > 20:
            raise EditorFailure(422, "invalid_range", "Indica entre 1 y 20 rangos de páginas.")
        if "split" not in sess.analysis.get("operations", []):
            raise EditorFailure(409, "operation_not_allowed", "Esta operación no está disponible para este documento.")
        out_dir = sess.dir / f"split-{uuid.uuid4().hex[:6]}"
        out_dir.mkdir()
        try:
            async with self.sem:
                try:
                    parts = await asyncio.to_thread(extract_pages, sess.draft.path, ranges, out_dir)
                except EditError as exc:
                    raise EditorFailure(422, exc.code, exc.message) from exc
                reports = []
                for (path, _), (a, b) in zip(parts, ranges):
                    recs = sess.draft.pages[a - 1:b]
                    reports.append(await asyncio.to_thread(fidelity.validate, sess.original, path, recs, [f"División: páginas {a}-{b}"],
                                                           scale=self.s.validate_scale, max_pages=self.s.validate_max_pages))
            if not all(r["passed"] for r in reports):
                raise EditorFailure(409, "validation_failed", "La validación de fidelidad de alguna parte no se ha superado.")
            created = []
            stem = sess.filename.rsplit(".", 1)[0]
            for (path, _), (a, b), rep in zip(parts, ranges, reports):
                meta = {"title": f"{sess.title} (págs. {a}-{b})"[:300], "original_filename": f"{stem}_p{a}-{b}.pdf"[:255]}
                doc = await self._upload(request, "documents", path, {"X-CDIP-Metadata": _b64(meta)})
                created.append({"document": doc, "pages": [a, b], "validation": {"passed": rep["passed"], "checks": len(rep["checks"])}})
                self.counters["split_documents"] += 1
            return created
        finally:
            shutil.rmtree(out_dir, ignore_errors=True)

    async def _upload(self, request: Request, path: str, file: Path, extra: dict[str, str]) -> dict[str, Any]:
        tok = self.gw.token(request)
        base = self.s.repository_url
        if not base or not tok:
            raise EditorFailure(503, "service_unavailable", "El repositorio de documentos no está disponible.")
        data = file.read_bytes()
        headers = {"Authorization": f"Bearer {tok}", "X-Correlation-ID": request.state.cid, "Content-Type": "application/pdf",
                   "X-Content-SHA256": hashlib.sha256(data).hexdigest(), **extra}
        try:
            r = await self.gw.client.post(f"{base}/api/v1/{path}", content=data, headers=headers,
                                          timeout=self.s.upload_timeout_s)
        except Exception as exc:
            raise EditorFailure(503, "service_unavailable", "El repositorio de documentos no está disponible.") from exc
        if r.status_code != 201:
            msg = "No se ha podido guardar el documento."
            try:
                m = r.json().get("error", {}).get("message")
                if isinstance(m, str) and "cdip-" not in m:
                    msg = m
            except ValueError:
                pass
            raise EditorFailure(r.status_code if 400 <= r.status_code < 500 else 503, "save_failed", msg)
        return r.json()


def _b64(obj: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj, ensure_ascii=False).encode()).decode().rstrip("=")
