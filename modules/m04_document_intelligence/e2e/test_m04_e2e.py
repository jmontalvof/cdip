"""M04 operational E2E against the DEPLOYED platform (scripts/m04_e2e.sh): real M14 identities, real uploads to M03,
real processing by cdip-m04 (extraction, Tesseract OCR, tables, chunking), the docintel outbox and per-user isolation.
Hosts of other modules are located through M00's registry (ARCH004). Only laboratory documents and users are created."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from pathlib import Path

import httpx
import pytest
from jsonschema import Draft202012Validator, FormatChecker

import docintel_corpus as corpus

CORE = os.environ.get("E2E_CORE_URL", "http://cdip-core:8000")
OUT = Path(os.environ.get("E2E_OUT", "/out"))
SECRETS = Path("/run/secrets")
CONTRACTS = Path(os.environ.get("M04_CONTRACTS", "/module/contracts"))


def base_url(module_id: str) -> str:
    return httpx.get(f"{CORE}/api/v1/modules/{module_id}", timeout=10).json()["manifest"]["runtime"]["base_url"].rstrip("/")


M03, M04, IAM = base_url("M03"), base_url("M04"), base_url("M14")
EVIDENCE: dict = {"m03": M03, "m04": M04}


def secret(name: str) -> str:
    return (SECRETS / name).read_text().strip()


def validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(json.loads((CONTRACTS / f"docintel/v1/{name}.schema.json").read_text()), format_checker=FormatChecker())


def b64(obj) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


def H(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="session", autouse=True)
def evidence():
    yield
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "m04-e2e-evidence.json").write_text(json.dumps(EVIDENCE, indent=1, ensure_ascii=False))


@pytest.fixture(scope="session")
def users() -> dict[str, str]:
    """Two laboratory users created/reset by the real administrator; logged in through the portal service identity."""
    svc = H(secret("cdip_service_token_m02"))
    admin = httpx.post(IAM + "/api/v1/auth/login", headers=svc,
                       json={"username": "admin", "password": secret("cdip_admin_initial_password"), "client": "e2e-m04"})
    assert admin.status_code == 200, admin.text
    a = H(admin.json()["token"])
    existing = {u["username"]: u for u in httpx.get(IAM + "/api/v1/users", headers=a).json()["items"]}
    tokens = {}
    for name in ("e2e.docintel.a", "e2e.docintel.b"):
        pw = "Lab" + secrets.token_urlsafe(12) + "9"
        if name in existing:
            httpx.patch(f"{IAM}/api/v1/users/{existing[name]['id']}", headers=a, json={"password": pw, "active": True})
        else:
            assert httpx.post(IAM + "/api/v1/users", headers=a, json={"username": name, "display_name": "Laboratorio M04 (E2E)",
                                                                      "role": "USUARIO", "password": pw}).status_code == 201
        r = httpx.post(IAM + "/api/v1/auth/login", headers=svc, json={"username": name, "password": pw, "client": "e2e-m04"})
        assert r.status_code == 200, r.text
        tokens[name] = r.json()["token"]
    tokens["admin"] = admin.json()["token"]
    return tokens


def upload(tok: str, data: bytes, title: str) -> str:
    r = httpx.post(M03 + "/api/v1/documents", content=data, timeout=60,
                   headers={**H(tok), "X-Content-SHA256": hashlib.sha256(data).hexdigest(),
                            "X-CDIP-Metadata": b64({"title": title, "original_filename": title + ".pdf"})})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def wait_done(tok: str, doc: str, version: int = 1, timeout_s: float = 240) -> tuple[dict, list[int]]:
    seen: list[int] = []
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        items = httpx.get(M04 + "/api/v1/jobs", params={"document_id": doc}, headers=H(tok), timeout=10).json()["items"]
        job = next((j for j in items if j["version"] == version), None)
        if job:
            validator("job").validate(job)
            seen.append(job["progress"])
            if job["status"] in ("done", "error"):
                return job, seen
        time.sleep(0.3)
    pytest.fail(f"job {doc} v{version} not finished in {timeout_s}s")


def test_m04_has_no_host_ports_and_is_running_in_m00():
    m = httpx.get(f"{CORE}/api/v1/modules/M04", timeout=10).json()
    assert m["state"] == "running", m["state"]
    checks = {c["name"]: c["status"] for c in httpx.get(M04 + "/health/ready", timeout=10).json()["checks"]}
    assert checks == {"database": "ok", "repository": "ok", "identity": "ok", "ocr": "ok", "core": "ok"}
    EVIDENCE["ready"] = checks


def test_anonymous_and_invalid_tokens_are_rejected():
    assert httpx.get(M04 + "/api/v1/jobs").status_code == 401
    assert httpx.get(M04 + "/api/v1/jobs", headers=H("token-inventado")).status_code == 401


def test_upload_process_text_tables_ocr_and_chunks(users):
    a = users["e2e.docintel.a"]
    marker = secrets.token_hex(4)
    docs = {"text": upload(a, corpus.text_pdf(marker), f"Manual E2E {marker}"),
            "table": upload(a, corpus.table_pdf(), "Plazos E2E"),
            "scanned": upload(a, corpus.scanned_pdf(), "Acta escaneada E2E")}
    results = {}
    for kind, doc in docs.items():
        job, seen = wait_done(a, doc)
        assert job["status"] == "done" and job["progress"] == 100, job
        results[kind] = {"document_id": doc, "pages": job["pages_total"], "attempts": job["attempts"], "progress_seen": sorted(set(seen))}
    d = httpx.get(f"{M04}/api/v1/documents/{docs['text']}/versions/1", headers=H(a)).json()
    assert d["page_count"] == 3 and d["metadata"]["xmp"] is True and any("Vera" in f for f in d["metadata"]["fonts"])
    assert [o["text"] for o in d["outline"]][1:] == ["Política de conservación documental", "Procedimiento de destrucción segura",
                                                     "Responsabilidades"]
    chunks = httpx.get(f"{M04}/api/v1/documents/{docs['text']}/versions/1/chunks", headers=H(a)).json()["items"]
    for c in chunks:
        validator("chunk").validate(c)
    assert {c["page"] for c in chunks} == {1, 2, 3} and any(marker in c["text"] for c in chunks if c["page"] == 1)
    tables = httpx.get(f"{M04}/api/v1/documents/{docs['table']}/versions/1/tables", headers=H(a)).json()["items"]
    assert ["Nóminas", "4 años", "Recursos humanos"] in tables[0]["rows"]
    page = httpx.get(f"{M04}/api/v1/documents/{docs['scanned']}/versions/1/pages", headers=H(a)).json()["items"][0]
    assert page["source"] == "ocr" and page["ocr_confidence"] > 60 and "48.500" in page["text"], page
    results["ocr"] = {"confidence": page["ocr_confidence"], "text": page["text"][:200]}
    results["chunks_text_doc"] = len(chunks)
    EVIDENCE["processing"] = results
    users["_docs"] = docs  # shared with later tests


def test_original_is_unchanged_in_m03(users):
    a, docs = users["e2e.docintel.a"], users["_docs"]
    for doc in docs.values():
        meta = httpx.get(f"{M03}/api/v1/documents/{doc}", headers=H(a)).json()
        content = httpx.get(f"{M03}/api/v1/documents/{doc}/versions/1/content", headers=H(a)).content
        assert hashlib.sha256(content).hexdigest() == meta["current"]["sha256"]


def test_new_version_is_processed_independently(users):
    a, doc = users["e2e.docintel.a"], users["_docs"]["text"]
    r = httpx.post(f"{M03}/api/v1/documents/{doc}/versions", content=corpus.text_pdf("segunda-version"), timeout=60,
                   headers={**H(a), "X-CDIP-Version-Metadata": b64({"original_filename": "manual-v2.pdf",
                                                                     "change_description": "Nueva versión (E2E M04)"})})
    assert r.status_code == 201, r.text
    job, _ = wait_done(a, doc, version=2)
    assert job["status"] == "done"
    v2 = httpx.get(f"{M04}/api/v1/documents/{doc}/versions/2/chunks", headers=H(a)).json()["items"]
    v1 = httpx.get(f"{M04}/api/v1/documents/{doc}/versions/1/chunks", headers=H(a)).json()["items"]
    assert any("segunda-version" in c["text"] for c in v2) and not any("segunda-version" in c["text"] for c in v1)
    EVIDENCE["version2"] = {"document_id": doc, "chunks": len(v2)}


def test_user_isolation_and_admin_scope(users):
    b, docs = users["e2e.docintel.b"], users["_docs"]
    for doc in docs.values():
        assert httpx.get(f"{M04}/api/v1/documents/{doc}/versions/1/chunks", headers=H(b)).status_code == 404
    assert not any(j["document_id"] in docs.values()
                   for j in httpx.get(M04 + "/api/v1/jobs", headers=H(b)).json()["items"])
    assert httpx.get(M04 + "/api/v1/stats", headers=H(b)).status_code == 403
    st = httpx.get(M04 + "/api/v1/stats", headers=H(users["admin"])).json()
    validator("stats").validate(st)
    assert st["jobs"]["done"] >= 4 and st["ocr_pages"] >= 1
    assert httpx.get(M04 + "/api/v1/events", headers=H(b)).status_code == 403
    EVIDENCE["stats"] = st


def test_outbox_for_vector_engine(users):
    docs = users["_docs"]
    ev = httpx.get(M04 + "/api/v1/events", params={"after": 0, "limit": 1000}, headers=H(secret("cdip_service_token_m05"))).json()
    for e in ev["items"]:
        validator("event").validate(e)
    ready = {(e["document_id"], e["version"]) for e in ev["items"] if e["type"] == "docintel.chunks-ready"}
    assert {(d, 1) for d in docs.values()} <= ready and (docs["text"], 2) in ready
    EVIDENCE["outbox_last_seq"] = ev["last_seq"]


def test_cleanup_laboratory_documents(users):
    a = users["e2e.docintel.a"]
    for doc in users["_docs"].values():
        assert httpx.delete(f"{M03}/api/v1/documents/{doc}", headers=H(a)).json()["state"] == "deleted"
