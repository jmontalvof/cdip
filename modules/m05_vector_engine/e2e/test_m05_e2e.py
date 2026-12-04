"""M05 operational E2E on the DEPLOYED platform (scripts/m05_e2e.sh): real M14 identities, real uploads to M03,
real extraction by M04, real bge-m3 embeddings and pgvector search in M05. Hosts are located through M00 (ARCH004).
Only synthetic laboratory documents are created, and they are deleted at the end."""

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

CORE = os.environ.get("E2E_CORE_URL", "http://cdip-core:8000")
OUT = Path(os.environ.get("E2E_OUT", "/out"))
SECRETS = Path("/run/secrets")
CONTRACTS = Path(os.environ.get("M05_CONTRACTS", "/module/contracts"))


def base_url(module_id: str) -> str:
    return httpx.get(f"{CORE}/api/v1/modules/{module_id}", timeout=10).json()["manifest"]["runtime"]["base_url"].rstrip("/")


M03, M05, IAM = base_url("M03"), base_url("M05"), base_url("M14")
EVIDENCE: dict = {}


def pdf(pages: list[list[str]]) -> bytes:
    """Minimal valid PDF (Helvetica, WinAnsi) with one text line per entry. Synthetic laboratory content."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    kids = []
    for lines in pages:
        ops = ["BT", "/F1 11 Tf", "72 770 Td", "14 TL"]
        for ln in lines:
            esc = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"({esc}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops).encode("cp1252")
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        content_no = len(objs)
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents {content_no} 0 R >>")
        kids.append(len(objs))
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>"
    out, offsets = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"), []
    for i, o in enumerate(objs, start=1):
        offsets.append(len(out))
        body = o if isinstance(o, bytes) else o.encode("latin-1")
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def secret(name: str) -> str:
    return (SECRETS / name).read_text().strip()


def H(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


def b64(obj) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


def validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(json.loads((CONTRACTS / f"vectors/v1/{name}.schema.json").read_text()), format_checker=FormatChecker())


@pytest.fixture(scope="session", autouse=True)
def evidence():
    yield
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "m05-e2e-evidence.json").write_text(json.dumps(EVIDENCE, indent=1, ensure_ascii=False))


@pytest.fixture(scope="session")
def ctx() -> dict:
    svc = H(secret("cdip_service_token_m02"))
    admin = httpx.post(IAM + "/api/v1/auth/login", headers=svc,
                       json={"username": "admin", "password": secret("cdip_admin_initial_password"), "client": "e2e-m05"}).json()["token"]
    existing = {u["username"]: u for u in httpx.get(IAM + "/api/v1/users", headers=H(admin)).json()["items"]}
    c = {"admin": admin}
    for name in ("e2e.vectores.a", "e2e.vectores.b"):
        pw = "Lab" + secrets.token_urlsafe(12) + "9"
        if name in existing:
            httpx.patch(f"{IAM}/api/v1/users/{existing[name]['id']}", headers=H(admin), json={"password": pw, "active": True})
        else:
            assert httpx.post(IAM + "/api/v1/users", headers=H(admin), json={"username": name, "display_name": "Laboratorio M05 (E2E)",
                                                                              "role": "USUARIO", "password": pw}).status_code == 201
        c[name] = httpx.post(IAM + "/api/v1/auth/login", headers=svc, json={"username": name, "password": pw, "client": "e2e-m05"}).json()["token"]
    return c


def wait_indexed(tok: str, doc: str, version: int, timeout_s: float = 300) -> dict:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        r = httpx.get(f"{M05}/api/v1/documents/{doc}", headers=H(tok), timeout=10)
        if r.status_code == 200 and r.json()["active_version"] == version:
            return r.json()
        time.sleep(1)
    pytest.fail(f"{doc} v{version} not active after {timeout_s}s: {r.text}")


def search(tok: str, query: str, mode: str = "hybrid", **kw) -> dict:
    r = httpx.post(M05 + "/api/v1/search", headers=H(tok), json={"query": query, "mode": mode, **kw}, timeout=60)
    assert r.status_code == 200, r.text
    validator("search-result").validate(r.json())
    return r.json()


def test_m05_running_and_ready():
    assert httpx.get(f"{CORE}/api/v1/modules/M05", timeout=10).json()["state"] == "running"
    checks = {c["name"]: c["status"] for c in httpx.get(M05 + "/health/ready", timeout=10).json()["checks"]}
    assert set(checks.values()) == {"ok"}, checks
    EVIDENCE["ready"] = checks


def test_end_to_end_index_search_version_and_isolation(ctx):
    a, b = ctx["e2e.vectores.a"], ctx["e2e.vectores.b"]
    tag = secrets.token_hex(3)
    v1 = pdf([[f"Normativa interna de archivo {tag}", "Los contratos firmados se conservan durante diez años desde su finalización."],
              ["Los soportes en papel se destruyen con trituradora de corte cruzado de nivel P-4."]])
    r = httpx.post(M03 + "/api/v1/documents", content=v1, timeout=60, headers={**H(a), "X-Content-SHA256": hashlib.sha256(v1).hexdigest(),
                   "X-CDIP-Metadata": b64({"title": f"Normativa E2E {tag}", "original_filename": "normativa.pdf"})})
    assert r.status_code == 201, r.text
    doc = r.json()["id"]
    t0 = time.time()
    wait_indexed(a, doc, 1)
    EVIDENCE["v1_indexed_s"] = round(time.time() - t0, 1)
    sem = search(a, "¿Durante cuánto tiempo se guardan los acuerdos firmados?", "semantic", document_ids=[doc])
    assert sem["items"][0]["page"] == 1 and "diez años" in sem["items"][0]["text"], sem
    hyb = search(a, "destrucción de documentos en papel", "hybrid", document_ids=[doc])
    assert hyb["items"][0]["page"] == 2 and hyb["items"][0]["version"] == 1
    EVIDENCE["search"] = {"semantic_top": {k: sem["items"][0][k] for k in ("page", "version", "score")}, "took_ms": sem["took_ms"]}
    # isolation: another user never retrieves it
    assert not any(x["document_id"] == doc for x in search(b, "contratos firmados diez años")["items"])
    assert httpx.get(f"{M05}/api/v1/documents/{doc}", headers=H(b)).status_code == 404
    # new version: automatic reprocessing (M04) + reindexing (M05) + activation; old content no longer served
    v2 = pdf([[f"Normativa interna de archivo {tag}", "Los contratos firmados se conservan durante quince años desde su finalización."],
              ["Los soportes en papel se destruyen con trituradora de corte cruzado de nivel P-4."]])
    r = httpx.post(f"{M03}/api/v1/documents/{doc}/versions", content=v2, timeout=60,
                   headers={**H(a), "X-CDIP-Version-Metadata": b64({"original_filename": "normativa-v2.pdf", "change_description": "Plazo actualizado (E2E)"})})
    assert r.status_code == 201, r.text
    t0 = time.time()
    st = wait_indexed(a, doc, 2)
    EVIDENCE["v2_reindexed_s"] = round(time.time() - t0, 1)
    assert st["indexed_versions"] == [{"version": 2, "chunks": st["indexed_versions"][0]["chunks"]}]
    top = search(a, "plazo de conservación de contratos", document_ids=[doc])["items"]
    assert "quince años" in top[0]["text"] and all(x["version"] == 2 for x in top)
    job = next(j for j in httpx.get(M05 + "/api/v1/jobs", params={"document_id": doc}, headers=H(a)).json()["items"] if j["version"] == 2)
    validator("index-job").validate(job)
    assert job["reused"] >= 1  # unchanged chunks reuse their embeddings (deduplication)
    EVIDENCE["version2"] = {"reused": job["reused"], "chunks_total": job["chunks_total"]}
    # deletion in M03 removes it from search
    assert httpx.delete(f"{M03}/api/v1/documents/{doc}", headers=H(a)).json()["state"] == "deleted"
    deadline = time.time() + 60
    while time.time() < deadline and search(a, "trituradora corte cruzado", "text", document_ids=[doc])["items"]:
        time.sleep(1)
    assert search(a, "trituradora corte cruzado", "text", document_ids=[doc])["items"] == []
    EVIDENCE["deleted_hidden"] = True


def test_stats_for_administrators_only(ctx):
    assert httpx.get(M05 + "/api/v1/stats", headers=H(ctx["e2e.vectores.b"])).status_code == 403
    st = httpx.get(M05 + "/api/v1/stats", headers=H(ctx["admin"])).json()
    validator("stats").validate(st)
    assert st["model"] == "bge-m3" and st["dimension"] == 1024 and st["searches_24h"] >= 1
    EVIDENCE["stats"] = st


def test_anonymous_is_rejected():
    assert httpx.post(M05 + "/api/v1/search", json={"query": "x"}).status_code == 401
