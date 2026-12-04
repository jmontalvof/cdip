"""Real PDF validation (not by extension) in a sandboxed subprocess.

``inspect_pdf`` runs ONLY inside a child process started by ``run_check`` with ``python -I`` and hard resource
limits (address space, CPU time, open files, no core dumps) plus a wall-clock timeout, so malformed or hostile
PDFs (decompression bombs, deep recursion) cannot affect the service. The PDF is only parsed by pypdf: nothing is
rendered, no JavaScript/action/embedded file is ever executed or extracted. Active content is only DETECTED and
reported as metadata.

Child protocol: argv[1] = file path; one JSON object on stdout:
    {"ok": true,  "pdf_version": "1.7", "page_count": 3, "encrypted": false, "active_content": {...}}
    {"ok": false, "reason": "<code>"}
This file must not import the cdip_documents package (it runs with -I as a plain script).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from pathlib import Path

HEADER_RE = re.compile(rb"^%PDF-(\d\.\d)")
TAIL_BYTES = 2048
SCAN_CHUNK = 1024 * 1024
ACTIVE_TOKENS = {
    "javascript": (b"/JavaScript", b"/JS"),
    "open_action": (b"/OpenAction",),
    "additional_actions": (b"/AA",),
    "launch": (b"/Launch",),
    "embedded_files": (b"/EmbeddedFile",),
    "rich_media": (b"/RichMedia",),
    "xfa": (b"/XFA",),
}
REASONS = ("not_pdf", "no_eof_marker", "malformed", "no_pages", "empty", "check_timeout", "check_failed")


def _scan_tokens(path: str) -> dict[str, bool]:
    found = {k: False for k in ACTIVE_TOKENS}
    overlap = b""
    with open(path, "rb") as fh:
        while True:
            data = fh.read(SCAN_CHUNK)
            if not data:
                break
            window = overlap + data
            for key, tokens in ACTIVE_TOKENS.items():
                if not found[key] and any(re.search(re.escape(t) + rb"(?![A-Za-z])", window) for t in tokens):
                    found[key] = True
            overlap = data[-32:]
    return found


def inspect_pdf(path: str) -> dict:
    size = os.path.getsize(path)
    if size == 0:
        return {"ok": False, "reason": "empty"}
    with open(path, "rb") as fh:
        head = fh.read(16)
        fh.seek(max(0, size - TAIL_BYTES))
        tail = fh.read()
    match = HEADER_RE.match(head)
    if not match:  # header must be at offset 0: rejects renamed files and prefix polyglots
        return {"ok": False, "reason": "not_pdf"}
    # The file must END with %%EOF (only trailing whitespace allowed): rejects truncated files and appended
    # polyglots (e.g. a ZIP archive concatenated after a valid PDF).
    if not tail.rstrip(b" \t\r\n\x00\x0c").endswith(b"%%EOF"):
        return {"ok": False, "reason": "no_eof_marker"}
    active = _scan_tokens(path)
    import logging

    logging.disable(logging.CRITICAL)
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    fh = open(path, "rb")  # a file object: pypdf reads lazily instead of copying the whole file into memory
    try:
        reader = PdfReader(fh, strict=False)
        encrypted = bool(reader.is_encrypted)
        page_count = None
        if encrypted:
            try:
                if reader.decrypt(""):
                    page_count = len(reader.pages)
            except Exception:
                page_count = None
        else:
            page_count = len(reader.pages)
            if page_count < 1:
                return {"ok": False, "reason": "no_pages"}
        root = reader.trailer.get("/Root") if not encrypted else None
        if root is not None:
            root = root.get_object()
            active["open_action"] = active["open_action"] or "/OpenAction" in root
            active["additional_actions"] = active["additional_actions"] or "/AA" in root
            names = root.get("/Names")
            if names is not None:
                names = names.get_object()
                active["javascript"] = active["javascript"] or "/JavaScript" in names
                active["embedded_files"] = active["embedded_files"] or "/EmbeddedFiles" in names
            acro = root.get("/AcroForm")
            if acro is not None:
                active["xfa"] = active["xfa"] or "/XFA" in acro.get_object()
    except (PdfReadError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError, AssertionError):
        return {"ok": False, "reason": "malformed"}
    finally:
        fh.close()
    return {"ok": True, "pdf_version": match.group(1).decode(), "page_count": page_count,
            "encrypted": encrypted, "active_content": active}


def _limits(memory_mib: int, cpu_s: int):
    def apply() -> None:  # runs in the child before exec
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (memory_mib * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
        resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))  # the checker may not write files
    return apply


async def run_check(path: Path, timeout_s: float, memory_mib: int, cpu_s: int) -> dict:
    """Validate a PDF in a resource-limited child process. Never raises for bad input."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-B", str(Path(__file__).resolve()), str(path),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}, preexec_fn=_limits(memory_mib, cpu_s), close_fds=True)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout_s)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return {"ok": False, "reason": "check_timeout"}
    if proc.returncode != 0:
        return {"ok": False, "reason": "check_failed"}
    try:
        result = json.loads(out.decode() or "{}")
    except ValueError:
        return {"ok": False, "reason": "check_failed"}
    if result.get("ok") is True:
        return result
    reason = result.get("reason")
    return {"ok": False, "reason": reason if reason in REASONS else "check_failed"}


if __name__ == "__main__":
    try:
        print(json.dumps(inspect_pdf(sys.argv[1])))
    except MemoryError:
        print(json.dumps({"ok": False, "reason": "check_failed"}))
    except Exception:
        print(json.dumps({"ok": False, "reason": "malformed"}))
