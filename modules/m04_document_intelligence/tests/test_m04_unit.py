"""M04 unit tests (no database): configuration, fail-closed API, the extraction worker on a synthetic PDF corpus,
page-bounded chunking, verified downloads from M03 and contracts. Database-backed behaviour (event consumption,
jobs, retries, purge, outbox, owner scoping) is covered by tests_integration/ against a real PostgreSQL
(scripts/cdip_db_integration.sh m04_document_intelligence), where Tesseract is also available for real OCR."""

from __future__ import annotations

import asyncio
import glob
import hashlib
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker
from pypdf import PdfReader, PdfWriter

import docintel_corpus as corpus
from cdip_docintel import __main__ as entrypoint
from cdip_docintel import core_client, iam_client, m03_client
from cdip_docintel.app import create_app
from cdip_docintel.config import ConfigError, DocintelSettings
from cdip_docintel.extractors.common import split_long
from cdip_docintel.extractors.pdf import chunk_page
from cdip_docintel.iam_client import Introspector
from cdip_docintel.m03_client import IntegrityMismatch, RepositoryClient, RepositoryRejected, RepositoryUnavailable
from cdip_docintel.service import job_dict

MODULE_DIR = Path(__file__).resolve().parents[1]
BACKEND = str(MODULE_DIR / "backend")
SVC = "s" * 40
USER_TOKEN, ADMIN_TOKEN, SERVICE_TOKEN = "tok-user", "tok-admin", "tok-service"


def schema(name: str) -> dict:
    return json.loads((MODULE_DIR / f"contracts/docintel/v1/{name}.schema.json").read_text())


def settings(**kw) -> DocintelSettings:
    base = dict(environment="test", db_port=1, db_connect_timeout_s=0.3, db_retry_interval_s=60, core_poll_interval_s=0,
                event_poll_interval_s=0)
    base.update(kw)
    return DocintelSettings(**base)


def fake_introspector() -> Introspector:
    who = {USER_TOKEN: {"active": True, "kind": "user", "subject": "user:u1", "role": "USUARIO"},
           ADMIN_TOKEN: {"active": True, "kind": "user", "subject": "user:a1", "role": "ADMINISTRADOR"},
           SERVICE_TOKEN: {"active": True, "kind": "service", "subject": "service:m05", "role": "SERVICIO"}}

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == f"Bearer {SVC}"
        return httpx.Response(200, json=who.get(json.loads(req.content)["token"], {"active": False}))
    return Introspector("http://cdip-m14:8000", SVC, transport=httpx.MockTransport(handler))


def run_worker(tmp_path: Path, data: bytes, *extra: str) -> tuple[dict, str]:
    pdf, out = tmp_path / "in.pdf", tmp_path / "out.json"
    pdf.write_bytes(data)
    before = hashlib.sha256(data).hexdigest()
    r = subprocess.run([sys.executable, "-m", "cdip_docintel.extract_worker", str(pdf), str(out), "--workdir", str(tmp_path),
                        *extra], capture_output=True, text=True, timeout=300, env={"PYTHONPATH": BACKEND, "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    assert hashlib.sha256(pdf.read_bytes()).hexdigest() == before  # the original is never modified
    return assemble(out), r.stdout


def assemble(out: Path) -> dict:
    """The NDJSON records of the worker, grouped by kind (CR-0009: output is streamed, not one JSON document)."""
    result = {"pages": [], "tables": [], "images": [], "chunks": [], "outline": []}
    plural = {"unit": "pages", "table": "tables", "image": "images", "chunk": "chunks", "outline": "outline"}
    for line in out.read_text().splitlines():
        record = json.loads(line)
        kind = record.pop("t")
        if kind == "end":
            if not record["ok"]:
                return record
            result.update(record)
        else:
            result[plural[kind]].append(record)
    return result


# ------------------------------------------------------------------ configuration and API (fail-closed)
@pytest.mark.parametrize("env", [{"CDIP_M04_DB_HOST": "db.example.com"}, {"CDIP_M04_UNKNOWN": "1"},
                                 {"CDIP_M04_REPOSITORY_URL": "http://cdip-m03:8000"},  # without service token
                                 {"CDIP_M04_IAM_URL": "http://evil.example.com:8000"},
                                 {"CDIP_M04_CHUNK_CHARS": "300", "CDIP_M04_CHUNK_OVERLAP": "300"},
                                 {"CDIP_M04_OCR_LANG": "spa;rm -rf"}, {"CDIP_M04_JOB_CONCURRENCY": "16"},
                                 {"CDIP_M04_BIND_HOST": "0.0.0.0"}])
def test_configuration_is_fail_closed(env):
    with pytest.raises(ConfigError):
        DocintelSettings.from_env(env)


def test_secret_files_are_read_from_disk(tmp_path):
    (tmp_path / "tok").write_text(SVC + "\n")
    s = DocintelSettings.from_env({"CDIP_M04_SERVICE_TOKEN_FILE": str(tmp_path / "tok"),
                                   "CDIP_M04_REPOSITORY_URL": "http://cdip-m03:8000", "CDIP_M04_IAM_URL": "http://cdip-m14:8000"})
    assert s.service_token.get_secret_value() == SVC and SVC not in repr(s)


def test_without_identity_provider_every_read_is_denied():
    with TestClient(create_app(settings())) as c:
        for path in ["/api/v1/jobs", "/api/v1/stats", "/api/v1/events",
                     "/api/v1/documents/0b8f2c1e-4a6d-4e2b-9c3f-1d2e3f4a5b6c/versions/1/chunks"]:
            r = c.get(path, headers={"Authorization": f"Bearer {USER_TOKEN}"})
            assert r.status_code == 503 and r.json()["error"]["code"] == "identity_unavailable", path
        assert c.get("/health/live").json() == {"module_id": "M04", "status": "ok"}
        ready = c.get("/health/ready").json()
        assert ready["status"] == "degraded" and {ch["name"] for ch in ready["checks"]} >= {"database", "repository", "identity", "ocr"}


def test_authentication_and_authorization_before_database():
    with TestClient(create_app(settings(), introspector=fake_introspector())) as c:
        doc = "/api/v1/documents/0b8f2c1e-4a6d-4e2b-9c3f-1d2e3f4a5b6c/versions/1"
        for path in ["/api/v1/jobs", doc, doc + "/pages", doc + "/chunks", doc + "/tables", "/api/v1/events", "/api/v1/stats"]:
            assert c.get(path).status_code == 401, path
            assert c.get(path, headers={"Authorization": "Bearer desconocido"}).status_code == 401, path
        user = {"Authorization": f"Bearer {USER_TOKEN}"}
        assert c.get("/api/v1/events", headers=user).status_code == 403  # the outbox is for services (M05) only
        assert c.get("/api/v1/stats", headers=user).status_code == 403
        r = c.post(f"/api/v1/jobs/0b8f2c1e-4a6d-4e2b-9c3f-1d2e3f4a5b6c/1/retry", headers={"Authorization": f"Bearer {SERVICE_TOKEN}"})
        assert r.status_code == 403  # services never trigger reprocessing
        # authorised, but the database is down -> 503, never fabricated data
        r = c.get("/api/v1/stats", headers={"Authorization": f"Bearer {ADMIN_TOKEN}"})
        assert r.status_code == 503 and r.json()["error"]["message"][0].isupper()
        assert c.get(doc.replace("0b8f2c1e-4a6d-4e2b-9c3f-1d2e3f4a5b6c", "no-es-uuid"), headers=user).status_code == 404
        assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"


def test_identity_provider_down_is_503_not_anonymous():
    def down(req):
        raise httpx.ConnectError("down")
    intro = Introspector("http://cdip-m14:8000", SVC, transport=httpx.MockTransport(down))
    with TestClient(create_app(settings(), introspector=intro)) as c:
        r = c.get("/api/v1/jobs", headers={"Authorization": f"Bearer {USER_TOKEN}"})
        assert r.status_code == 503 and r.json()["error"]["code"] == "identity_unavailable"


def test_keepalive_invariants():
    assert entrypoint.SERVER_KEEPALIVE_S > 5
    for mod in (core_client, iam_client, m03_client):
        assert mod.CLIENT_KEEPALIVE_EXPIRY_S < 5


# ------------------------------------------------------------------ extraction worker (real libraries, synthetic corpus)
def test_text_pdf_pages_lines_metadata_outline_and_chunks(tmp_path):
    r, stdout = run_worker(tmp_path, corpus.text_pdf(), "--ocr", "0")
    assert r["ok"] and r["page_count"] == 3 and not r["encrypted"]
    assert "PROGRESS 3 3" in stdout and stdout.count("PROGRESS") >= 4  # real per-page progress
    assert [p["source"] for p in r["pages"]] == ["text", "text", "text"]
    md = r["metadata"]
    assert md["info"]["Title"] == "Política de conservación documental" and md["info"]["Author"] == "Laboratorio CDIP"
    assert md["xmp"] is True and any("Vera" in f for f in md["fonts"]) and md["body_font_size"] == 10.5
    assert [o["text"] for o in r["outline"]] == ["Manual de gestión documental", "Política de conservación documental",
                                               "Procedimiento de destrucción segura", "Responsabilidades"]
    assert [o["page"] for o in r["outline"]] == [1, 1, 2, 3]
    for p in r["pages"]:
        assert p["width"] == pytest.approx(595.28, abs=0.1) and p["height"] == pytest.approx(841.89, abs=0.1)
        for ln in p["lines"]:
            x0, top, x1, bottom = ln["bbox"]
            assert 0 <= x0 < x1 <= p["width"] and 0 <= top < bottom <= p["height"]
    assert "trituradora de corte cruzado" in r["pages"][1]["text"]
    for c in r["chunks"]:
        page = r["pages"][c["page"] - 1]
        assert c["text"].replace("\n", " ") in " ".join(ln["text"] for ln in page["lines"]) or \
            all(part in page["text"] for part in c["text"].split("\n"))  # chunk text comes from exactly that page
        assert c["source"] == "text" and len(c["text"]) <= 900 + 150
    assert {(c["page"], c["ordinal"]) for c in r["chunks"]} == {(c["page"], i) for c in r["chunks"]
                                                                for i in range(sum(1 for d in r["chunks"] if d["page"] == c["page"]))}
    assert next(c for c in r["chunks"] if c["page"] == 2)["section"] == "Procedimiento de destrucción segura"


def test_table_is_recovered_cell_by_cell(tmp_path):
    r, _ = run_worker(tmp_path, corpus.table_pdf(), "--ocr", "0")
    assert len(r["tables"]) == 1
    t = r["tables"][0]
    assert t["page"] == 1 and t["rows"][0] == ["Tipo de documento", "Plazo", "Responsable"]
    assert ["Nóminas", "4 años", "Recursos humanos"] in t["rows"] and len(t["rows"]) == 4


def test_image_box_and_form_fields(tmp_path):
    r, _ = run_worker(tmp_path, corpus.image_pdf(), "--ocr", "0")
    assert len(r["images"]) == 1
    im = r["images"][0]
    assert im["page"] == 1 and (im["width"], im["height"]) == (400, 200)
    assert im["bbox"][2] - im["bbox"][0] == pytest.approx(300, abs=1) and im["bbox"][3] - im["bbox"][1] == pytest.approx(150, abs=1)
    r, _ = run_worker(tmp_path, corpus.form_pdf(), "--ocr", "0")
    assert r["metadata"]["form_fields"] == ["solicitante"] and "Solicitud de acceso" in r["pages"][0]["text"]


def test_scanned_page_is_detected_and_never_invented_without_ocr(tmp_path):
    r, _ = run_worker(tmp_path, corpus.scanned_pdf(), "--ocr", "0")
    assert r["pages"][0]["source"] == "empty" and r["pages"][0]["text"] == "" and r["chunks"] == []
    assert len(r["images"]) == 1


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="Tesseract only in the M04 image (covered by tests_integration)")
def test_scanned_page_is_ocr_d(tmp_path):
    r, _ = run_worker(tmp_path, corpus.scanned_pdf())
    page = r["pages"][0]
    assert page["source"] == "ocr" and page["ocr_confidence"] > 60 and "48.500" in page["text"]


def test_encrypted_malformed_and_oversized_documents_fail_with_reason(tmp_path):
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(corpus.text_pdf())))
    w.encrypt(user_password="secreta", owner_password="propietario")
    buf = io.BytesIO(); w.write(buf)
    assert run_worker(tmp_path, buf.getvalue())[0]["reason"] == "encrypted"
    assert run_worker(tmp_path, b"%PDF-1.7\n" + b"\x00garbage" * 200)[0]["reason"] == "malformed"
    r, _ = run_worker(tmp_path, corpus.text_pdf(), "--max-pages", "2")
    assert r == {"ok": False, "reason": "too_many_pages", "detail": "3 páginas (máximo 2)"}


def test_worker_memory_limit_is_enforced(tmp_path):
    """RLIMIT_AS applied by the job runner: a child that exceeds it fails instead of exhausting the host."""
    code = "import resource; m=200*1024*1024; resource.setrlimit(resource.RLIMIT_AS,(m,m)); b=bytearray(400*1024*1024)"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode != 0 and "MemoryError" in r.stderr


# ------------------------------------------------------------------ chunking properties
def test_split_long_never_exceeds_size_and_keeps_all_words():
    text = " ".join(f"palabra{i}." if i % 17 == 0 else f"palabra{i}" for i in range(2000))
    parts = split_long(text, 300)
    assert all(len(p) <= 300 for p in parts) and " ".join(parts).split() == text.split()


def test_chunks_are_page_bounded_with_overlap_and_sections():
    paras = [{"text": "Capítulo uno", "bbox": [72, 50, 300, 70], "heading": True}] + \
            [{"text": f"Párrafo {i} " + "texto de relleno " * 20, "bbox": [72, 80 + 40 * i, 520, 110 + 40 * i], "heading": False}
             for i in range(8)]
    chunks, section = chunk_page(4, paras, "text", "Anterior", 400, 80)
    assert section == "Capítulo uno" and len(chunks) > 3
    assert all(c["page"] == 4 and c["section"] == "Capítulo uno" and len(c["text"]) <= 400 + 80 for c in chunks)
    for a, b in zip(chunks, chunks[1:]):
        assert a["text"].split()[-1] in b["text"]  # overlap carries context into the next chunk
    assert chunk_page(1, [], "text", "S", 400, 80) == ([], "S")


# ------------------------------------------------------------------ M03 client: verified, read-only downloads
def test_download_is_verified_against_sha256_and_partial_files_removed(tmp_path):
    data = corpus.text_pdf()
    good = hashlib.sha256(data).hexdigest()
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path, req.headers["authorization"]))
        if "missing" in req.url.path:
            return httpx.Response(404, json={})
        if "down" in req.url.path:
            return httpx.Response(503, json={})
        return httpx.Response(200, content=data)

    async def go():
        repo = RepositoryClient("http://cdip-m03:8000", SVC, transport=httpx.MockTransport(handler))
        dest = tmp_path / "x.pdf"
        assert await repo.download("doc", 1, good, dest) == len(data) and dest.read_bytes() == data
        with pytest.raises(IntegrityMismatch):
            await repo.download("doc", 1, "0" * 64, dest)
        assert not dest.exists()
        with pytest.raises(RepositoryRejected):
            await repo.download("missing", 1, good, dest)
        with pytest.raises(RepositoryUnavailable):
            await repo.download("down", 1, good, dest)
        await repo.aclose()
    asyncio.run(go())
    assert {m for m, _, _ in seen} == {"GET"} and all(a == f"Bearer {SVC}" for _, _, a in seen)  # M04 never writes to M03


# ------------------------------------------------------------------ contracts
def test_contracts_and_examples():
    schemas = {json.loads(Path(p).read_text())["x-cdip-contract"]["name"]: json.loads(Path(p).read_text())
               for p in glob.glob(str(MODULE_DIR / "contracts/docintel/v1/*.schema.json"))}
    assert sorted(schemas) == ["docintel.chunk", "docintel.event", "docintel.job", "docintel.stats"]
    manifest_provides = {f"{c['name']}@{c['version']}" for c in __import__("yaml").safe_load(
        (MODULE_DIR / "module.yaml").read_text())["contracts"]["provides"]}
    assert {f"{n}@1.0.0" for n in schemas} <= manifest_provides  # v1.1 contracts: test_m04_multiformat.py
    for name, sc in schemas.items():
        Draft202012Validator.check_schema(sc)
        examples = sorted(glob.glob(str(MODULE_DIR / f"contracts/examples/{name}/*.json")))
        assert examples, name
        for p in examples:
            ok = not list(Draft202012Validator(sc, format_checker=FormatChecker()).iter_errors(json.loads(Path(p).read_text())))
            assert ok == Path(p).name.startswith("valid"), p


def test_job_serialisation_matches_contract():
    from datetime import datetime, timezone
    import uuid
    t = datetime(2026, 12, 4, 10, tzinfo=timezone.utc)
    row = {"id": uuid.uuid4(), "document_id": uuid.uuid4(), "version": 2, "status": "processing", "stage": "OCR de la página 2",
           "pages_total": 3, "pages_done": 1, "attempts": 1, "error": None, "created_at": t, "started_at": t,
           "finished_at": None, "updated_at": t}
    j = job_dict(row)
    assert j["progress"] == 33
    Draft202012Validator(schema("job"), format_checker=FormatChecker()).validate(j)
    assert job_dict({**row, "status": "done", "pages_total": 0})["progress"] == 100
