"""Content validation of NON-PDF formats (CR-0009) in a sandboxed subprocess (same isolation as pdfcheck.py).

Run as ``python -I -B filecheck.py <path> <format> <zip_max_ratio> <zip_max_entries>``; prints one JSON object:
    {"ok": true, "page_count": n|null, "active_content": {...}, "details": {...}}
    {"ok": false, "reason": "<code>"}

Nothing is executed, rendered or extracted to disk:
- OOXML (XLSX, DOCX, PPTX): only the ZIP central directory and [Content_Types].xml are read. Encrypted entries,
  too many entries and entries whose expansion ratio exceeds the limit (decompression bombs) are rejected. The main
  part type must match the extension; macro-enabled types (XLSM/DOCM/PPTM) are rejected; VBA projects, embedded
  objects, ActiveX and external links are only DETECTED and reported.
- XLS (BIFF/OLE2): the compound-file signature and a Workbook/Book stream are required; VBA is detected.
- Text formats (CSV, TXT, MD, JSON, XML): no binary content, a known encoding, JSON must start with an object or an
  array, and XML may not declare a DTD or entities (no entity expansion, no external resources).
This file must not import the cdip_documents package (it runs with -I as a plain script).
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import zipfile
from pathlib import Path

SAMPLE = 1024 * 1024
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
BINARY_MAGIC = (b"PK\x03\x04", b"%PDF-", OLE_MAGIC, b"\x7fELF", b"MZ", b"\x1f\x8b", b"7z\xbc\xaf", b"Rar!")
MAIN_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
}
MAIN_PARTS = {"xlsx": "/xl/workbook.xml", "docx": "/word/document.xml", "pptx": "/ppt/presentation.xml"}
MACRO_TYPE = re.compile(r"macroEnabled", re.I)
REASONS = ("format_mismatch", "macro_enabled", "zip_encrypted", "zip_bomb", "too_many_entries", "malformed", "not_text",
           "xml_dtd", "empty", "check_timeout", "check_failed")
NO_ACTIVE = {"macros": False, "embedded_objects": False, "external_links": False, "activex": False}


def fail(reason: str) -> dict:
    return {"ok": False, "reason": reason}


def check_ooxml(path: str, fmt: str, max_ratio: float, max_entries: int) -> dict:
    with open(path, "rb") as fh:
        if fh.read(4) != b"PK\x03\x04":
            return fail("format_mismatch")
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, ValueError):
        return fail("malformed")
    with zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            return fail("too_many_entries")
        total = 0
        for i in infos:
            if i.flag_bits & 0x1:
                return fail("zip_encrypted")
            total += i.file_size
            if i.file_size > 1024 * 1024 and i.file_size > max_ratio * max(i.compress_size, 1):
                return fail("zip_bomb")
        names = {i.filename for i in infos}
        if "[Content_Types].xml" not in names:
            return fail("format_mismatch")
        info = zf.getinfo("[Content_Types].xml")
        if info.file_size > 4 * 1024 * 1024:
            return fail("malformed")
        raw = zf.read(info)
    if re.search(rb"<!(DOCTYPE|ENTITY)", raw):
        return fail("xml_dtd")
    import xml.etree.ElementTree as ET  # no DTD (checked above): expat never expands or fetches anything

    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return fail("malformed")
    overrides = {o.get("PartName", ""): o.get("ContentType", "") for o in root if o.tag.endswith("Override")}
    main = overrides.get(MAIN_PARTS[fmt], "")
    if MACRO_TYPE.search(main):
        return fail("macro_enabled")
    if main != MAIN_TYPES[fmt]:
        return fail("format_mismatch")
    lower = [n.lower() for n in names]
    active = {"macros": any(n.endswith("vbaproject.bin") for n in lower),
              "embedded_objects": any("/embeddings/" in n for n in lower),
              "external_links": any(n.startswith("xl/externallinks/") for n in lower),
              "activex": any("/activex/" in n for n in lower)}
    count = None
    if fmt == "pptx":
        count = sum(1 for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)) or None
    elif fmt == "xlsx":
        count = sum(1 for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)) or None
    return {"ok": True, "page_count": count, "active_content": active,
            "details": {"entries": len(infos), "uncompressed_bytes": total}}


def check_xls(path: str) -> dict:
    """One pass over the compound file: a Workbook/Book stream must exist; a VBA project is only reported."""
    book, vba, tail = False, False, b""
    with open(path, "rb") as fh:
        if fh.read(8) != OLE_MAGIC:
            return fail("format_mismatch")
        fh.seek(0)
        while (block := fh.read(SAMPLE)):
            window = tail + block
            book = book or any(n.encode("utf-16-le") in window for n in ("Workbook", "Book\x00"))
            vba = vba or "_VBA_PROJECT".encode("utf-16-le") in window
            tail = block[-32:]
    if not book:
        return fail("format_mismatch")
    return {"ok": True, "page_count": None, "active_content": {**NO_ACTIVE, "macros": vba}, "details": {}}


def decode_sample(raw: bytes) -> tuple[str, str] | None:
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        enc = "utf-16"
        try:
            return raw.decode(enc, "ignore"), enc
        except UnicodeError:
            return None
    if b"\x00" in raw:
        return None
    for cut in range(0, 4):  # the sample may end inside a multi-byte character
        try:
            return raw[:len(raw) - cut].decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            continue
    text = raw.decode("cp1252", "replace")
    return text, "cp1252"


def check_text(path: str, fmt: str) -> dict:
    with open(path, "rb") as fh:
        raw = fh.read(SAMPLE)
    if not raw.strip():
        return fail("empty")
    if raw.startswith(BINARY_MAGIC):
        return fail("format_mismatch")
    decoded = decode_sample(raw)
    if decoded is None:
        return fail("not_text")
    text, encoding = decoded
    controls = sum(1 for ch in text if ord(ch) < 32 and ch not in "\t\r\n\f")
    if controls > max(8, len(text) // 100):
        return fail("not_text")
    body = text.lstrip("﻿ \t\r\n")
    if fmt == "json" and not body.startswith(("{", "[")):
        return fail("format_mismatch")
    if fmt == "xml":
        if not body.startswith("<"):
            return fail("format_mismatch")
        from xml.parsers import expat

        p = expat.ParserCreate()
        bad = []
        p.StartDoctypeDeclHandler = lambda *a: bad.append("dtd")
        p.EntityDeclHandler = lambda *a: bad.append("entity")
        p.ExternalEntityRefHandler = lambda *a: bad.append("external") or 0
        stop = []

        def start(*a):  # the prolog (where a DTD must live) ends at the root element
            stop.append(1)
            raise StopIteration
        p.StartElementHandler = start
        try:
            p.Parse(raw if encoding != "utf-16" else text.encode("utf-8"), False)
        except StopIteration:
            pass
        except expat.ExpatError:
            if not stop:
                return fail("malformed")
        if bad:
            return fail("xml_dtd")
    return {"ok": True, "page_count": None, "active_content": dict(NO_ACTIVE), "details": {"encoding": encoding}}


def inspect(path: str, fmt: str, max_ratio: float, max_entries: int) -> dict:
    if Path(path).stat().st_size == 0:
        return fail("empty")
    if fmt in MAIN_TYPES:
        return check_ooxml(path, fmt, max_ratio, max_entries)
    if fmt == "xls":
        return check_xls(path)
    if fmt in ("csv", "txt", "md", "json", "xml"):
        return check_text(path, fmt)
    return fail("format_mismatch")


def _limits(memory_mib: int, cpu_s: int):
    def apply() -> None:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (memory_mib * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
        resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    return apply


async def run_file_check(path: Path, fmt: str, timeout_s: float, memory_mib: int, cpu_s: int, max_ratio: float,
                         max_entries: int) -> dict:
    """Validate a non-PDF file in a resource-limited child process. Never raises for bad input."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-B", str(Path(__file__).resolve()), str(path), fmt, str(max_ratio), str(max_entries),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"},
        preexec_fn=_limits(memory_mib, cpu_s), close_fds=True)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout_s)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return fail("check_timeout")
    if proc.returncode != 0:
        return fail("check_failed")
    try:
        result = json.loads(out.decode() or "{}")
    except ValueError:
        return fail("check_failed")
    if result.get("ok") is True:
        return result
    reason = result.get("reason")
    return fail(reason if reason in REASONS else "check_failed")


if __name__ == "__main__":
    try:
        print(json.dumps(inspect(sys.argv[1], sys.argv[2], float(sys.argv[3]), int(sys.argv[4]))))
    except MemoryError:
        print(json.dumps(fail("check_failed")))
    except Exception:
        print(json.dumps(fail("malformed")))
