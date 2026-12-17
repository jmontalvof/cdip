"""M03 service-level tests against a REAL running container (cdip-m03-test-app) in the isolated environment.

Each phase is selected with M03_PHASE by scripts/m03_isolated_tests.sh, which performs the real disruptive action
between phases (container restart, SIGKILL during an upload, database stop/start). State shared between phases is
kept in /state/state.json.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import time
from pathlib import Path

import httpx
import pytest

import pdf_corpus as corpus
from cdip_documents import MiB
from cdip_documents.service import encode_metadata

# The test app runs with 0.5 CPU like production: use realistic client timeouts (explicit values still win).
for _name in ("get", "post", "delete", "patch"):
    setattr(httpx, _name, functools.partial(getattr(httpx, _name), timeout=60))

BASE = os.environ.get("M03_BASE", "http://cdip-m03-test-app:8000")
PHASE = os.environ["M03_PHASE"]
STATE = Path("/state/state.json")
BLOBS = Path("/blobs")
WHO = {"X-CDIP-Test-Subject": "user:persistencia"}
BIG = 100 * MiB - 4096  # just under the approved 100 MiB limit
phase = pytest.mark.skipif


def load() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save(data: dict) -> None:
    STATE.write_text(json.dumps(data, indent=1))


def wait_ready(timeout=90) -> dict:
    deadline = time.time() + timeout
    body = {}
    while time.time() < deadline:
        try:
            body = httpx.get(BASE + "/health/ready", timeout=5).json()
            if body["status"] == "ok":
                return body
        except httpx.HTTPError:
            pass
        time.sleep(1)
    raise AssertionError(f"not ready: {body}")


def metric(name: str) -> float:
    text = httpx.get(BASE + "/metrics").text
    return float(re.search(rf"^{name} (\S+)$", text, re.M).group(1))


def sha_of_download(doc_id: str, version: int = 1) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    with httpx.stream("GET", f"{BASE}/api/v1/documents/{doc_id}/versions/{version}/content", headers=WHO, timeout=300) as r:
        assert r.status_code == 200
        for chunk in r.iter_bytes():
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def chunks(data: bytes, size: int = 1024 * 1024, delay: float = 0.0):
    for i in range(0, len(data), size):
        if delay:
            time.sleep(delay)
        yield data[i:i + size]


# ---------------------------------------------------------------- phase: write (initial data + 100 MiB streaming)
@phase(PHASE != "write", reason="phase write")
def test_write_100mib_streaming_upload_and_download():
    wait_ready()
    data = corpus.large_valid_pdf(BIG, "streaming-100mib")
    assert len(data) <= 100 * MiB
    expected = hashlib.sha256(data).hexdigest()
    t0 = time.time()
    r = httpx.post(BASE + "/api/v1/documents", content=chunks(data), timeout=600, headers={
        **WHO, "X-CDIP-Metadata": encode_metadata({"title": "Documento de 100 MiB", "original_filename": "grande.pdf"}),
        "X-Content-SHA256": expected})
    upload_s = time.time() - t0
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["current"]["sha256"] == expected and doc["current"]["size_bytes"] == len(data)
    t0 = time.time()
    got, size = sha_of_download(doc["id"])
    download_s = time.time() - t0
    assert (got, size) == (expected, len(data))
    # CR-0009: there is no fixed size limit any more — a valid PDF above the former 100 MiB is accepted
    over = corpus.large_valid_pdf(BIG + 8 * MiB, "over-former-limit")
    r = httpx.post(BASE + "/api/v1/documents", content=chunks(over), timeout=600, headers={
        **WHO, "X-CDIP-Metadata": encode_metadata({"title": "Mayor de 100 MiB", "original_filename": "mayor.pdf"}),
        "X-Content-SHA256": hashlib.sha256(over).hexdigest()})
    assert r.status_code == 201 and r.json()["current"]["size_bytes"] == len(over) > 100 * MiB, r.text
    rss = metric("cdip_m03_process_max_rss_bytes")
    small, latencies = [], []
    for i in range(3):  # 0.5 CPU container: the PDF check subprocess needs ~1-3 s; generous client timeout
        t1 = time.time()
        resp = httpx.post(BASE + "/api/v1/documents", content=corpus.valid_pdf(2, f"persist-{i}"), timeout=60, headers={
            **WHO, "X-CDIP-Metadata": encode_metadata({"title": f"Documento {i}", "original_filename": f"d{i}.pdf"})})
        latencies.append(round(time.time() - t1, 2))
        assert resp.status_code == 201, resp.text
        small.append(resp.json())
    httpx.delete(f"{BASE}/api/v1/documents/{small[2]['id']}", headers=WHO)
    save({"big": {"id": doc["id"], "sha256": expected, "size": len(data)},
          "small": [{"id": d["id"], "sha256": d["current"]["sha256"]} for d in small],
          "deleted": small[2]["id"],
          "measures": {"upload_s": round(upload_s, 2), "download_s": round(download_s, 2),
                       "upload_mib_s": round(len(data) / MiB / upload_s, 1), "max_rss_mib": round(rss / MiB, 1),
                       "small_upload_latency_s": latencies}})
    print("MEASURES", json.dumps(load()["measures"]))
    assert rss < 128 * MiB, f"process RSS {rss / MiB:.1f} MiB while streaming 100 MiB"


# ---------------------------------------------------------------- phase: after_restart (container / database restart)
@phase(PHASE != "after_restart", reason="phase after_restart")
def test_everything_persists_after_restart():
    wait_ready()
    st = load()
    big = httpx.get(f"{BASE}/api/v1/documents/{st['big']['id']}", headers=WHO).json()
    assert big["state"] == "stored" and big["current"]["sha256"] == st["big"]["sha256"]
    assert sha_of_download(st["big"]["id"]) == (st["big"]["sha256"], st["big"]["size"])
    for d in st["small"]:
        body = httpx.get(f"{BASE}/api/v1/documents/{d['id']}", headers=WHO).json()
        assert body["current"]["sha256"] == d["sha256"]
        assert body["state"] == ("deleted" if d["id"] == st["deleted"] else "stored")
    rep = httpx.get(f"{BASE}/api/v1/documents/{st['big']['id']}/integrity", headers=WHO).json()
    assert rep["status"] == "ok"
    assert httpx.get(BASE + "/api/v1/consistency", headers=WHO).json()["consistent"] is True
    events = httpx.get(BASE + "/api/v1/events", headers=WHO).json()["items"]
    assert [e["type"] for e in events].count("document.stored") == 5  # 100 MiB + >100 MiB + 3 small


# ---------------------------------------------------------------- phase: interrupt (SIGKILL during a write)
@phase(PHASE != "interrupt_start", reason="phase interrupt_start")
def test_upload_interrupted_by_container_kill():
    wait_ready()
    st = load()
    st["before_interrupt"] = httpx.get(BASE + "/api/v1/stats", headers=WHO).json()
    save(st)
    data = corpus.large_valid_pdf(BIG, "interrupted")
    Path("/state/uploading").write_text("1")
    with pytest.raises(httpx.HTTPError):  # the orchestrator kills the container mid-transfer
        httpx.post(BASE + "/api/v1/documents", content=chunks(data, delay=0.15), timeout=600, headers={
            **WHO, "X-CDIP-Metadata": encode_metadata({"title": "Interrumpido", "original_filename": "i.pdf"})})


@phase(PHASE != "interrupt_verify", reason="phase interrupt_verify")
def test_interrupted_write_leaves_no_partial_document_or_file():
    wait_ready()
    st = load()
    assert sorted((BLOBS / "tmp").iterdir()) == []  # start-up reconciliation removed the partial file
    stats = httpx.get(BASE + "/api/v1/stats", headers=WHO).json()
    for key in ("documents", "versions", "blobs", "stored_bytes"):
        assert stats[key] == st["before_interrupt"][key], key
    report = httpx.get(BASE + "/api/v1/consistency", headers=WHO).json()
    assert report["consistent"] is True and report["files_without_metadata"] == 0 and report["tmp_files"] == 0
    titles = [d["title"] for d in httpx.get(BASE + "/api/v1/documents?limit=100", headers=WHO).json()["items"]]
    assert "Interrumpido" not in titles
    assert sha_of_download(st["big"]["id"])[0] == st["big"]["sha256"]


# ---------------------------------------------------------------- phase: database outage
@phase(PHASE != "db_down", reason="phase db_down")
def test_database_down_degrades_honestly():
    deadline = time.time() + 60
    ready = {}
    while time.time() < deadline:
        ready = httpx.get(BASE + "/health/ready", timeout=10).json()
        if ready["status"] == "degraded":
            break
        time.sleep(1)
    checks = {c["name"]: c["status"] for c in ready["checks"]}
    assert ready["status"] == "degraded" and checks["database"] == "down" and checks["storage"] == "ok"
    assert httpx.get(BASE + "/health/live").json()["status"] == "ok"
    r = httpx.get(BASE + "/api/v1/documents", headers=WHO, timeout=30)
    assert r.status_code == 503 and r.json()["error"]["code"] == "database_unavailable"
    up = httpx.post(BASE + "/api/v1/documents", content=corpus.valid_pdf(1, "db-down"), timeout=30, headers={
        **WHO, "X-CDIP-Metadata": encode_metadata({"title": "Sin base de datos", "original_filename": "x.pdf"})})
    assert up.status_code == 503
    assert sorted((BLOBS / "tmp").iterdir()) == []


@phase(PHASE != "db_up", reason="phase db_up")
def test_database_recovery_without_data_loss():
    t0 = time.time()
    wait_ready(120)
    st = load()
    st["measures"]["db_recovery_s"] = round(time.time() - t0, 1)
    save(st)
    assert sha_of_download(st["big"]["id"])[0] == st["big"]["sha256"]
    titles = [d["title"] for d in httpx.get(BASE + "/api/v1/documents?limit=100", headers=WHO).json()["items"]]
    assert "Sin base de datos" not in titles
    r = httpx.post(BASE + "/api/v1/documents", content=corpus.valid_pdf(1, "after-db"), headers={
        **WHO, "X-CDIP-Metadata": encode_metadata({"title": "Tras recuperar", "original_filename": "r.pdf"})})
    assert r.status_code == 201
    assert httpx.get(BASE + "/api/v1/consistency", headers=WHO).json()["consistent"] is True
