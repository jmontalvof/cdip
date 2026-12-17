"""Shared helpers of the extractors: the NDJSON sink (records are written as they are produced, so memory does not
grow with the file), progress reporting, text chunking and safe XML parsing."""

from __future__ import annotations

import json
import re

BBOX0 = [0.0, 0.0, 0.0, 0.0]  # formats without page geometry


class ExtractionError(Exception):
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(reason)
        self.reason, self.detail = reason, detail


def progress(done: int, total: int, stage: str) -> None:
    print(f"PROGRESS {done} {total} {stage}", flush=True)


class Sink:
    """One JSON object per line: {"t": <kind>, ...}. The service persists them in batches."""

    def __init__(self, fh):
        self.fh = fh
        self.units = self.chunks = 0
        self._ordinals: dict[int, int] = {}

    def emit(self, t: str, /, **data) -> None:
        self.fh.write(json.dumps({"t": t, **data}, ensure_ascii=False) + "\n")

    def unit(self, page: int, source: str, lines: list[dict], width: float = 0.0, height: float = 0.0,
             rotation: int = 0, confidence: float | None = None) -> None:
        self.units += 1
        self.emit("unit", page=page, source=source, width=width, height=height, rotation=rotation,
                  ocr_confidence=confidence, lines=lines, text="\n".join(ln["text"] for ln in lines))

    def chunk(self, page: int, text: str, source: str, *, locator: dict | None = None, section: str = "",
              bbox: list | None = None) -> None:
        text = text.strip()
        if not text:
            return
        ordinal = self._ordinals.get(page, 0)
        self._ordinals[page] = ordinal + 1
        self.chunks += 1
        self.emit("chunk", page=page, ordinal=ordinal, text=text[:20000], source=source, locator=locator,
                  section=section[:200], bbox=bbox or BBOX0)


def split_long(text: str, size: int) -> list[str]:
    parts, cur = [], ""
    for sentence in re.split(r"(?<=[.!?;:])\s+", text):
        while len(sentence) > size:
            cut = sentence.rfind(" ", 0, size)
            cut = cut if cut > size // 2 else size
            parts.append((cur + " " + sentence[:cut]).strip() if cur else sentence[:cut].strip())
            cur, sentence = "", sentence[cut:].strip()
        if len(cur) + len(sentence) + 1 > size and cur:
            parts.append(cur.strip())
            cur = sentence
        else:
            cur = (cur + " " + sentence).strip()
    if cur:
        parts.append(cur)
    return parts


def chunk_blocks(sink: Sink, page: int, blocks: list[tuple[int, str]], source: str, size: int, locate, section: str = "") -> None:
    """Group (position, text) blocks into chunks of about ``size`` characters. ``locate(first, last)`` builds the
    locator from the positions (line, paragraph, shape...) covered by each chunk."""
    buf: list[str] = []
    first = last = 0
    length = 0

    def flush():
        nonlocal buf, length
        if buf:
            sink.chunk(page, "\n".join(buf), source, locator=locate(first, last), section=section)
        buf, length = [], 0

    for pos, text in blocks:
        for piece in (split_long(text, size) if len(text) > size else [text]):
            if buf and length + len(piece) + 1 > size:
                flush()
            if not buf:
                first = pos
            buf.append(piece)
            last = pos
            length += len(piece) + 1
    flush()


def lines_of(texts) -> list[dict]:
    return [{"text": t, "bbox": BBOX0} for t in texts if t.strip()]


def open_zip_xml(zf, name: str):
    """Stream-parse an XML part of a ZIP container with defusedxml (no DTD, entities or external resources)."""
    from defusedxml import ElementTree as DET

    return DET.iterparse(zf.open(name), events=("start", "end"), forbid_dtd=True)


def parse_zip_xml(zf, name: str):
    from defusedxml import ElementTree as DET

    with zf.open(name) as fh:
        return DET.parse(fh, forbid_dtd=True).getroot()


def decode_reader(path: str) -> str:
    """Encoding of a text file, decided from its first block (UTF-8, UTF-16 with BOM or Windows-1252)."""
    with open(path, "rb") as fh:
        raw = fh.read(1024 * 1024)
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    for cut in range(4):
        try:
            raw[:len(raw) - cut].decode("utf-8")
            return "utf-8-sig"
        except UnicodeDecodeError:
            continue
    return "cp1252"
