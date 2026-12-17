"""CR-0009 massive files through the DEPLOYED platform (run by scripts/massive_files_test.sh, never by pytest).

A laboratory user uploads, through the portal backend and in resumable blocks, a CSV larger than 500 MB, an XLSX
larger than 100 MB and a PDF larger than 100 MB; one upload is cut in the middle and resumed. Then it waits for the
real processing pipeline and asks for exact calculations, comparing them with the values computed while generating the
files. Only synthetic data; the documents are deleted at the end. Standard library only."""

from __future__ import annotations

import http.client
import json
import os
import random
import secrets
import sys
import time
import urllib.error
import urllib.request
import zipfile
from decimal import Decimal
from http.cookiejar import CookieJar
from pathlib import Path

BASE = "http://cdip-m02:8000"
CORE = "http://cdip-core:8000"
SECRETS = Path("/run/secrets")
WORK = Path("/tmp/massive")
USER = "e2e.masivo"
RESULT: dict = {"files": {}}


def call(opener, method: str, url: str, body=None, headers=None, raw: bytes | None = None, timeout: float = 600):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    h = {"X-CDIP-Request": "1", **({"Content-Type": "application/json"} if body is not None else {}), **(headers or {})}
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def j(opener, method, url, body=None, headers=None, ok=(200, 201), **kw):
    status, raw = call(opener, method, url, body, headers, **kw)
    assert status in ok, (method, url, status, raw[:400])
    return json.loads(raw) if raw else None


def lab_session():
    """Create (or reactivate) the laboratory user with the administrator, then sign in through the portal."""
    plain = urllib.request.build_opener()
    iam = j(plain, "GET", f"{CORE}/api/v1/modules/M14")["manifest"]["runtime"]["base_url"].rstrip("/")
    svc = {"Authorization": f"Bearer {(SECRETS / 'cdip_service_token_m02').read_text().strip()}"}
    admin = j(plain, "POST", f"{iam}/api/v1/auth/login", {"username": "admin", "client": "e2e-masivo",
              "password": (SECRETS / "cdip_admin_initial_password").read_text().strip()}, svc)["token"]
    ah = {"Authorization": f"Bearer {admin}"}
    password = "Lab" + secrets.token_urlsafe(12) + "7"
    found = next((u for u in j(plain, "GET", f"{iam}/api/v1/users", headers=ah)["items"] if u["username"] == USER), None)
    if found:
        j(plain, "PATCH", f"{iam}/api/v1/users/{found['id']}", {"password": password, "active": True}, ah)
        uid = found["id"]
    else:
        uid = j(plain, "POST", f"{iam}/api/v1/users", {"username": USER, "display_name": "Laboratorio masivo",
                                                       "role": "USUARIO", "password": password}, ah)["id"]
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    j(opener, "POST", f"{BASE}/api/v2/session/login", {"username": USER, "password": password})

    def disable():
        j(plain, "PATCH", f"{iam}/api/v1/users/{uid}", {"active": False}, ah)
    return opener, disable


# ------------------------------------------------------------------ synthetic files with known totals
def make_csv(path: Path, megabytes: int) -> dict:
    rng = random.Random(11)
    regions = ["Norte", "Sur", "Este", "Oeste"]
    total, north, rows, target = 0, 0, 0, megabytes * 1024 * 1024
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("fecha;region;pedido;unidades;importe;observaciones\n")
        written = 60
        while written < target:
            block = []
            for _ in range(20000):
                rows += 1
                cents = rng.randint(1, 5_000_000)
                region = regions[rows % 4]
                total += cents
                north += cents if region == "Norte" else 0
                block.append(f"2026-{1 + rows % 12:02d}-{1 + rows % 28:02d};{region};PED{rows:09d};{rng.randint(1, 99)};"
                             f"{cents // 100},{cents % 100:02d};entrega de laboratorio sin incidencias {rows % 977}\n")
            text = "".join(block)
            fh.write(text)
            written += len(text)
    return {"rows": rows, "total": Decimal(total) / 100, "north": Decimal(north) / 100}


def make_xlsx(path: Path, rows: int) -> dict:
    """A large workbook written directly as OOXML (entries stored uncompressed, so the file really is that big)."""
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ct = "http://schemas.openxmlformats.org/package/2006/content-types"
    rel = "http://schemas.openxmlformats.org/package/2006/relationships"
    office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    rng = random.Random(23)
    total = 0
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        z.writestr("[Content_Types].xml", f'<?xml version="1.0"?><Types xmlns="{ct}">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        z.writestr("_rels/.rels", f'<?xml version="1.0"?><Relationships xmlns="{rel}"><Relationship Id="rId1" '
                   f'Type="{office}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", f'<?xml version="1.0"?><workbook xmlns="{ns}" xmlns:r="{office}"><sheets>'
                   '<sheet name="Movimientos" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", f'<?xml version="1.0"?><Relationships xmlns="{rel}"><Relationship Id="rId1" '
                   f'Type="{office}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')

        def s(ref: str, text: str) -> str:
            return f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>'
        with z.open("xl/worksheets/sheet1.xml", "w", force_zip64=True) as sheet:
            sheet.write(f'<?xml version="1.0"?><worksheet xmlns="{ns}"><sheetData>'.encode())
            sheet.write(('<row r="1">' + s("A1", "cuenta") + s("B1", "concepto") + s("C1", "saldo") + "</row>").encode())
            block = []
            for n in range(2, rows + 2):
                cents = rng.randint(1, 900_000)
                total += cents
                block.append(f'<row r="{n}">{s(f"A{n}", f"CTA{n % 5000:05d}")}{s(f"B{n}", "movimiento de laboratorio")}'
                             f'<c r="C{n}"><v>{cents / 100}</v></c></row>')
                if len(block) >= 20000:
                    sheet.write("".join(block).encode())
                    block = []
            sheet.write(("".join(block) + "</sheetData></worksheet>").encode())
    return {"rows": rows, "total": Decimal(total) / 100}


def make_pdf(path: Path, pages: int) -> dict:
    """Valid PDF with one line of text and a large uncompressed image per page."""
    rng = random.Random(5)
    offsets: list[int] = []
    with open(path, "wb") as fh:
        def obj(body: bytes) -> int:
            offsets.append(fh.tell())
            fh.write(f"{len(offsets)} 0 obj\n".encode() + body + b"\nendobj\n")
            return len(offsets)

        def stream(head: str, data: bytes) -> bytes:
            return f"<< {head} /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream"
        fh.write(b"%PDF-1.7\n")
        obj(b"<< /Type /Catalog /Pages 2 0 R >>")
        offsets.append(0)  # object 2 (page tree) is written at the end
        obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
        kids = []
        for p in range(1, pages + 1):
            image = obj(stream("/Type /XObject /Subtype /Image /Width 600 /Height 620 /ColorSpace /DeviceRGB /BitsPerComponent 8",
                               rng.randbytes(600 * 620 * 3)))
            text = f"BT /F1 12 Tf 72 780 Td (Informe masivo de laboratorio, pagina numero {p} con codigo ZX{p:04d}) Tj ET"
            content = obj(stream("", f"q 450 0 0 465 72 200 cm /Im0 Do Q\n{text}".encode()))
            kids.append(obj(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> "
                            f"/XObject << /Im0 {image} 0 R >> >> /Contents {content} 0 R >>".encode()))
        offsets[1] = fh.tell()
        fh.write(f"2 0 obj\n<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>\nendobj\n".encode())
        xref = fh.tell()
        fh.write(f"xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n".encode())
        fh.write(b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets))
        fh.write(f"trailer\n<< /Size {len(offsets) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return {"pages": pages}


# ------------------------------------------------------------------ upload, processing, questions
def cut_block(cookie: str, sid: str, offset: int, block: bytes) -> None:
    """Send half a block and drop the connection, as a lost network would."""
    conn = http.client.HTTPConnection("cdip-m02", 8000, timeout=30)
    conn.putrequest("PUT", f"/api/v2/files/uploads/{sid}")
    for k, v in (("Cookie", cookie), ("X-CDIP-Request", "1"), ("Upload-Offset", str(offset)),
                 ("Content-Type", "application/octet-stream"), ("Content-Length", str(len(block)))):
        conn.putheader(k, v)
    conn.endheaders()
    conn.send(block[:len(block) // 2])
    time.sleep(1)
    conn.close()


def upload(opener, path: Path, interrupt: bool) -> dict:
    size = path.stat().st_size
    session = j(opener, "POST", f"{BASE}/api/v2/files/uploads", {"filename": path.name, "size_bytes": size})
    sid, chunk = session["id"], session["chunk_bytes"]
    url = f"{BASE}/api/v2/files/uploads/{sid}"
    cookie = "; ".join(f"{c.name}={c.value}" for h in opener.handlers
                       if isinstance(h, urllib.request.HTTPCookieProcessor) for c in h.cookiejar)
    started, offset, cut, resumed_at = time.time(), 0, False, None
    with open(path, "rb") as fh:
        while offset < size:
            fh.seek(offset)
            block = fh.read(chunk)
            if interrupt and not cut and offset > size // 2:
                cut = True
                cut_block(cookie, sid, offset, block)
                for _ in range(60):  # the server drops the partial block and keeps the confirmed position
                    time.sleep(1)
                    state = j(opener, "GET", url)
                    status, raw = call(opener, "PUT", url, raw=block, headers={"Upload-Offset": str(state["received_bytes"]),
                                       "Content-Type": "application/octet-stream"})
                    if status == 200:
                        resumed_at = state["received_bytes"]
                        offset = json.loads(raw)["received_bytes"]
                        break
                    assert status == 409, (status, raw)
                assert resumed_at == offset - len(block), (resumed_at, offset)
                continue
            status, raw = call(opener, "PUT", url, raw=block,
                               headers={"Upload-Offset": str(offset), "Content-Type": "application/octet-stream"})
            assert status == 200, (status, raw[:300])
            offset = json.loads(raw)["received_bytes"]
    sent = time.time() - started
    doc = j(opener, "POST", f"{url}/complete", {}, timeout=1800)
    assert doc["current"]["size_bytes"] == size
    return {"id": doc["id"], "mib": round(size / 1048576, 1), "upload_s": round(sent, 1),
            "store_s": round(time.time() - started - sent, 1), "resumed_at_byte": resumed_at}


def wait_ready(opener, doc: str, timeout_s: int = 5400) -> float:
    started = time.time()
    while time.time() - started < timeout_s:
        p = j(opener, "GET", f"{BASE}/api/v2/documents/{doc}/processing")
        if p["status"] == "ready":
            return round(time.time() - started, 1)
        assert p["status"] not in ("error", "cancelled"), p
        time.sleep(5)
    raise AssertionError(f"{doc} not ready after {timeout_s} s")


def ask(opener, doc: str, question: str) -> dict:
    conv = j(opener, "POST", f"{BASE}/api/v2/assistant/conversations", {"title": "Prueba masiva"})["id"]
    started = time.time()
    status, raw = call(opener, "POST", f"{BASE}/api/v2/assistant/conversations/{conv}/messages",
                       {"content": question, "task": "answer", "document_ids": [doc], "stream": True}, timeout=900)
    assert status == 200, (status, raw[:300])
    done = [json.loads(x) for x in raw.decode().splitlines() if x.strip()][-1]
    assert done["type"] == "done", done
    j(opener, "DELETE", f"{BASE}/api/v2/assistant/conversations/{conv}", ok=(200, 204))
    return {**done["message"], "seconds": round(time.time() - started, 1)}


def es(value: Decimal) -> str:
    text = f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return text.rstrip("0").rstrip(",")


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    opener, disable = lab_session()
    documents: list[str] = []
    try:
        for doc in j(opener, "GET", f"{BASE}/api/v2/files/documents?limit=100")["items"]:
            if doc["state"] == "stored":  # deleted documents stay listed until they are purged
                j(opener, "DELETE", f"{BASE}/api/v2/files/documents/{doc['id']}")
        plan = [("csv", "pedidos-masivos.csv", lambda p: make_csv(p, int(os.environ.get("CSV_MB", "520"))), True),
                ("xlsx", "movimientos-masivos.xlsx", lambda p: make_xlsx(p, int(os.environ.get("XLSX_ROWS", "700000"))), False),
                ("pdf", "informe-masivo.pdf", lambda p: make_pdf(p, int(os.environ.get("PDF_PAGES", "100"))), False)]
        for kind, name, make, interrupt in plan:
            path = WORK / name
            t0 = time.time()
            facts = make(path)
            out = {"generated_s": round(time.time() - t0, 1), **upload(opener, path, interrupt)}
            documents.append(out["id"])
            path.unlink()
            print(f"[{kind}] uploaded {out}", flush=True)
            out["processing_s"] = wait_ready(opener, out["id"])
            versions = f"{BASE}/api/v2/content/documents/{out['id']}/versions/1"
            info = j(opener, "GET", versions)
            out["units"], out["chunks"] = info["page_count"], info["chunk_count"]
            out["engine"] = info["metadata"].get("engine")
            if kind == "pdf":
                assert info["page_count"] == facts["pages"] and info["ocr_pages"] == 0, info
                page = j(opener, "GET", f"{versions}/pages?page={facts['pages']}")["items"][0]
                assert f"ZX{facts['pages']:04d}" in page["text"]
            else:
                dataset = j(opener, "GET", f"{versions}/datasets")["items"][0]
                out["rows"] = dataset["row_count"]
                assert dataset["row_count"] == facts["rows"], (dataset["row_count"], facts["rows"])
                column = "importe" if kind == "csv" else "saldo"
                answer = ask(opener, out["id"], f"¿Cuál es la suma de {column}?")
                out["sum_expected"], out["sum_s"] = es(facts["total"]), answer["seconds"]
                assert es(facts["total"]) in answer["content"], (es(facts["total"]), answer["content"][:400])
                out["citation"] = answer["citations"][0]["locator"].get("range")
                if kind == "csv":
                    answer = ask(opener, out["id"], "¿Cuál es la suma de importe de la región Norte?")
                    assert es(facts["north"]) in answer["content"], (es(facts["north"]), answer["content"][:400])
                    out["north_expected"] = es(facts["north"])
                last = j(opener, "GET", f"{versions}/datasets/0/rows?start={dataset['last_row']}&limit=5")["rows"]
                assert last[-1]["row"] == dataset["last_row"]
            RESULT["files"][kind] = out
            print(f"[{kind}] ok {out}", flush=True)
        RESULT["result"] = "PASS"
    finally:
        for doc in documents:
            call(opener, "DELETE", f"{BASE}/api/v2/files/documents/{doc}")
        disable()
        Path("/out/massive.json").write_text(json.dumps(RESULT, indent=1, default=str))
    print(json.dumps(RESULT, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
