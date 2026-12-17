"""CR-0009 integration tests with REAL PostgreSQL and file systems: resumable uploads, quotas, expiry, SHA-256,
multiformat validation and administrator storage settings. Runs inside scripts/m03_isolated_tests.sh.

M14 is replaced by an httpx transport only where an ADMINISTRADOR identity is needed (the test subject header has no
role); the real M14 is used by the E2E tests."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import threading
import time
import uuid
import zipfile

import httpx
import pytest

from cdip_documents import MiB
from cdip_documents.app import create_app
from cdip_documents.iam_client import Introspector
from test_inprocess import (BLOBS, SUBJECT_HEADER, Served, app_conn, conforms, fresh_settings, get, subject, upload)

KiB = 1024
BLOCK = 256 * KiB
XLSX_MT = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def ooxml_xlsx(sheet: bytes = b"<x/>", vba: bool = False, main_type: str | None = None) -> bytes:
    main = main_type or "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
                                          f'content-types"><Override PartName="/xl/workbook.xml" ContentType="{main}"/></Types>')
        z.writestr("xl/workbook.xml", "<x/>")
        z.writestr("xl/worksheets/sheet1.xml", sheet)
        if vba:
            z.writestr("xl/vbaProject.bin", b"\x00" * 16)
    return out.getvalue()


def csv_bytes(size: int) -> bytes:
    row = b"2026-01-01;Norte;125;4,50\n"
    return b"fecha;region;unidades;precio\n" + row * (size // len(row))


@pytest.fixture(scope="module")
def up(tmp_path_factory):
    s = fresh_settings(BLOBS / f"uploads-{uuid.uuid4().hex[:8]}", upload_chunk_bytes=BLOCK, storage_quota_bytes=200 * MiB,
                       max_parallel_uploads=3)
    with Served(s) as served:
        yield served


def H(who: str, **extra) -> dict:
    return {SUBJECT_HEADER: who, **extra}


def create(base, who, filename, data: bytes, **extra):
    body = {"filename": filename, "size_bytes": len(data), **extra}
    return httpx.post(base + "/api/v1/uploads", json=body, headers=H(who), timeout=60)


def put(base, who, sid, offset, block):
    return httpx.put(f"{base}/api/v1/uploads/{sid}", content=block, timeout=60,
                     headers=H(who, **{"Upload-Offset": str(offset), "Content-Type": "application/octet-stream"}))


def send_all(base, who, sid, data, start=0):
    for off in range(start, len(data), BLOCK):
        r = put(base, who, sid, off, data[off:off + BLOCK])
        assert r.status_code == 200, r.text
    return r.json()


def complete(base, who, sid):
    return httpx.post(f"{base}/api/v1/uploads/{sid}/complete", headers=H(who), timeout=120)


def part(served, sid):
    return served.app.state.uploads.path(uuid.UUID(sid))


def test_resumable_csv_upload_offsets_and_sha256(up):
    who, data = subject(), csv_bytes(900 * KiB)
    sha = hashlib.sha256(data).hexdigest()
    r = create(up.url, who, "ventas.csv", data, sha256=sha)
    assert r.status_code == 201, r.text
    s = r.json()
    assert conforms("documents.upload-session", s) == [] and s["received_bytes"] == 0 and s["chunk_bytes"] == BLOCK
    sid = s["id"]
    assert put(up.url, who, sid, 0, data[:BLOCK]).headers["upload-offset"] == str(BLOCK)
    r = put(up.url, who, sid, 0, data[:BLOCK])  # repeated block: told where to resume
    assert r.status_code == 409 and r.json()["error"]["code"] == "offset_mismatch" and r.json()["error"]["detail"] == str(BLOCK)
    assert put(up.url, who, sid, BLOCK, data[BLOCK:BLOCK * 3]).json()["error"]["code"] == "block_too_large"
    assert complete(up.url, who, sid).json()["error"]["code"] == "upload_incomplete"
    assert httpx.get(f"{up.url}/api/v1/uploads/{sid}", headers=H(who)).json()["received_bytes"] == BLOCK  # resume point
    assert send_all(up.url, who, sid, data, start=BLOCK)["received_bytes"] == len(data)
    r = complete(up.url, who, sid)
    assert r.status_code == 201, r.text
    doc = r.json()
    assert conforms("documents.document", doc) == []
    assert doc["current"]["media_type"] == "text/csv" and doc["current"]["sha256"] == sha
    dl = get(up.url, who, f"/api/v1/documents/{doc['id']}/versions/1/content")
    assert dl.content == data and dl.headers["content-type"].startswith("text/csv") and "documento.csv" in dl.headers["content-disposition"]
    done = httpx.get(f"{up.url}/api/v1/uploads/{sid}", headers=H(who)).json()
    assert done["state"] == "completed" and done["result_document_id"] == doc["id"] and not part(up, sid).exists()
    assert put(up.url, who, sid, len(data), b"x").json()["error"]["code"] == "upload_not_open"


def test_interrupted_block_is_discarded_and_upload_resumes(up):
    who, data = subject(), csv_bytes(700 * KiB)
    sid = create(up.url, who, "corte.csv", data).json()["id"]
    send_all(up.url, who, sid, data[:BLOCK])

    def broken():
        yield data[BLOCK:BLOCK + 64 * KiB]
        time.sleep(0.5)
        raise ConnectionError("client dropped")

    with pytest.raises(Exception):
        put(up.url, who, sid, BLOCK, broken())
    deadline = time.time() + 20
    while time.time() < deadline:
        r = put(up.url, who, sid, BLOCK, data[BLOCK:BLOCK * 2])
        if r.status_code == 200:
            break
        assert r.json()["error"]["code"] == "upload_busy", r.text
        time.sleep(0.3)
    assert r.status_code == 200 and part(up, sid).stat().st_size == BLOCK * 2
    send_all(up.url, who, sid, data, start=BLOCK * 2)
    doc = complete(up.url, who, sid).json()
    assert doc["current"]["sha256"] == hashlib.sha256(data).hexdigest()


def test_one_writer_per_session_and_owner_isolation(up):
    who, data = subject(), csv_bytes(400 * KiB)
    sid = create(up.url, who, "a.csv", data).json()["id"]
    release = threading.Event()

    def slow():
        yield data[:KiB]
        release.wait(20)
        yield data[KiB:BLOCK]

    out = {}
    t = threading.Thread(target=lambda: out.update(r=put(up.url, who, sid, 0, slow())))
    t.start()
    time.sleep(1.0)
    assert put(up.url, who, sid, 0, data[:BLOCK]).json()["error"]["code"] == "upload_busy"
    release.set()
    t.join(30)
    assert out["r"].status_code == 200
    other = subject()
    for r in (httpx.get(f"{up.url}/api/v1/uploads/{sid}", headers=H(other)), put(up.url, other, sid, BLOCK, b"x"),
              complete(up.url, other, sid), httpx.delete(f"{up.url}/api/v1/uploads/{sid}", headers=H(other))):
        assert r.status_code == 404
    assert httpx.delete(f"{up.url}/api/v1/uploads/{sid}", headers=H(who)).json()["state"] == "cancelled"
    assert not part(up, sid).exists()


def test_declared_size_checksum_and_parallel_limit(up):
    who, data = subject(), csv_bytes(100 * KiB)
    sid = create(up.url, who, "n.csv", data).json()["id"]
    assert put(up.url, who, sid, 0, data + b"extra").json()["error"]["code"] == "size_exceeded"
    assert httpx.get(f"{up.url}/api/v1/uploads/{sid}", headers=H(who)).json()["received_bytes"] == 0
    httpx.delete(f"{up.url}/api/v1/uploads/{sid}", headers=H(who))
    sid = create(up.url, who, "bad.csv", data, sha256="0" * 64).json()["id"]
    send_all(up.url, who, sid, data)
    r = complete(up.url, who, sid)
    assert r.status_code == 422 and r.json()["error"]["code"] == "checksum_mismatch"
    assert httpx.get(f"{up.url}/api/v1/uploads/{sid}", headers=H(who)).json()["state"] == "failed" and not part(up, sid).exists()
    ids = [create(up.url, who, f"p{i}.csv", data).json()["id"] for i in range(3)]
    r = create(up.url, who, "p4.csv", data)
    assert r.status_code == 429 and r.json()["error"]["code"] == "too_many_uploads"
    for i in ids:
        httpx.delete(f"{up.url}/api/v1/uploads/{i}", headers=H(who))


def test_multiformat_validation_on_completion(up):
    who = subject()

    def run(filename, data):
        sid = create(up.url, who, filename, data).json()["id"]
        send_all(up.url, who, sid, data)
        return complete(up.url, who, sid)

    ok = run("libro.xlsx", ooxml_xlsx(vba=True))
    assert ok.status_code == 201, ok.text
    cur = ok.json()["current"]
    assert cur["media_type"] == XLSX_MT and cur["active_content"]["macros"] is True and cur["page_count"] == 1
    for filename, data, reason in [
        ("m.xlsx", ooxml_xlsx(main_type="application/vnd.ms-excel.sheet.macroEnabled.main+xml"), "macro_enabled"),
        ("bomb.xlsx", ooxml_xlsx(sheet=b"0" * (30 * MiB)), "zip_bomb"),
        ("fake.docx", ooxml_xlsx(), "format_mismatch"),
        ("x.xml", b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa">]><l>&a;</l>', "xml_dtd"),
        ("bin.txt", b"\x00\x01\x02\x00", "not_text")]:
        r = run(filename, data)
        assert r.status_code == 422 and r.json()["error"]["detail"] == reason, (filename, r.text)
    assert create(up.url, who, "run.exe", b"MZ").status_code == 415
    for name, data in [("n.txt", b"hola mundo"), ("d.md", b"# t"), ("j.json", b'[{"a":1}]'), ("k.xml", b"<r/>")]:
        assert run(name, data).status_code == 201, name
    assert list((up.repo.store.root / "uploads").glob("*.part")) == []


def test_new_version_by_resumable_upload(up):
    who = subject()
    base = upload(up.url, who, b"a,b\n1,2\n", filename="t.csv").json()
    data = b"a,b\n3,4\n"
    r = create(up.url, who, "t.csv", data, document_id=base["id"], change_description="corrección")
    assert r.status_code == 201, r.text
    send_all(up.url, who, r.json()["id"], data)
    doc = complete(up.url, who, r.json()["id"]).json()
    assert doc["current_version"] == 2 and doc["current"]["change_description"] == "corrección"
    assert create(up.url, subject(), "t.csv", data, document_id=base["id"]).status_code == 404


def test_expiry_removes_session_and_orphan_parts(up):
    who, data = subject(), csv_bytes(300 * KiB)
    sid = create(up.url, who, "e.csv", data).json()["id"]
    send_all(up.url, who, sid, data[:BLOCK])
    orphan = up.repo.store.root / "uploads" / f"{uuid.uuid4().hex}.part"
    orphan.write_bytes(b"left by a crash")

    async def run():
        conn = await app_conn(up.repo.settings.db_name)
        try:
            await conn.execute("UPDATE upload_sessions SET expires_at = now() - interval '1 minute' WHERE id = $1", uuid.UUID(sid))
        finally:
            await conn.close()
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(
            up.app.state.uploads.expire("test-expiry", grace_s=0), up.loop))

    out = asyncio.run(run())
    assert out["expired"] == 1 and out["orphan_parts_removed"] >= 1
    assert httpx.get(f"{up.url}/api/v1/uploads/{sid}", headers=H(who)).json()["state"] == "expired"
    assert not part(up, sid).exists() and not orphan.exists()


def fake_m14(people: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=people.get(json.loads(request.content)["token"], {"active": False}))
    return Introspector("http://127.0.0.1:9", "s" * 40, cache_ttl_s=0, transport=httpx.MockTransport(handler))


def person(role: str, kind: str = "user") -> dict:
    return {"active": True, "kind": kind, "subject": f"user:{uuid.uuid4()}", "username": "t", "role": role}


def test_admin_settings_roles_quotas_persistence_and_audit():
    root = BLOBS / f"admin-{uuid.uuid4().hex[:8]}"
    s = fresh_settings(root, upload_chunk_bytes=BLOCK)
    people = {"adm": person("ADMINISTRADOR"), "usr": person("USUARIO"), "svc": person("SERVICIO", "service")}
    auth = lambda t: {"Authorization": f"Bearer {t}"}
    make = lambda: create_app(s, introspector=fake_m14(people))
    with Served(s, app=make()) as srv:
        url = srv.url + "/api/v1/admin/storage-settings"
        assert httpx.get(url).status_code == 401
        assert httpx.get(url, headers=auth("usr")).status_code == 403
        assert httpx.get(url, headers=auth("svc")).status_code == 403
        cur = httpx.get(url, headers=auth("adm")).json()
        assert conforms("documents.storage-settings", cur) == [] and cur["max_file_bytes"] is None and cur["revision"] == 0
        bad = httpx.put(url, json={**cur, "max_file_bytes": cur["storage_quota_bytes"] * 2}, headers=auth("adm"))
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_settings"
        assert httpx.put(url, json=cur, headers=auth("usr")).status_code == 403
        new = {**cur, "user_quota_bytes": 2 * MiB, "enabled_formats": ["pdf", "csv"], "max_file_bytes": MiB + 1}
        r = httpx.put(url, json=new, headers=auth("adm"))
        assert r.status_code == 200 and r.json()["revision"] == 1
        post = lambda name, size: httpx.post(srv.url + "/api/v1/uploads", json={"filename": name, "size_bytes": size},
                                             headers=auth("usr"))
        assert post("a.xlsx", 10).json()["error"]["code"] == "format_disabled"
        assert post("big.csv", MiB + 2).json()["error"]["code"] == "too_large"
        assert post("a.csv", MiB).status_code == 201
        assert post("b.csv", MiB).status_code == 201
        r = post("c.csv", 10)  # both megabytes are reserved: the 2 MiB user quota is full
        assert r.status_code == 507 and r.json()["error"]["code"] == "quota_exceeded"
        cfg = httpx.get(srv.url + "/api/v1/config").json()
        assert cfg["max_document_bytes"] == MiB + 1 and [f["format"] for f in cfg["formats"]] == ["pdf", "csv"]
        stats = httpx.get(srv.url + "/api/v1/stats", headers=auth("adm")).json()
        assert conforms("documents.stats", stats) == []

    with Served(s, app=make()) as srv:  # settings survive a restart and remain authoritative
        cur = httpx.get(srv.url + "/api/v1/admin/storage-settings", headers=auth("adm")).json()
        assert cur["revision"] == 1 and cur["user_quota_bytes"] == 2 * MiB

    async def audit():
        conn = await app_conn(s.db_name)
        try:
            return await conn.fetchval("SELECT count(*) FROM audit_log WHERE action = 'storage.settings_updated'")
        finally:
            await conn.close()
    assert asyncio.run(audit()) == 1
