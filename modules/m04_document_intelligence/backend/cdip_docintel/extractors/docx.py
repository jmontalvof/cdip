"""DOCX extractor: paragraphs and tables of the body in reading order, split into sections by headings.
A "page" of a DOCX is a section (Word has no fixed pages); the locator gives the paragraph range."""

from __future__ import annotations

import re
import zipfile

from .common import ExtractionError, Sink, chunk_blocks, lines_of, open_zip_xml, progress

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
HEADING = re.compile(r"^(heading|t[íi]?tulo|title)\s*\d*$", re.I)
PARAGRAPHS_PER_SECTION = 60


def _text(el) -> str:
    out = []
    for node in el.iter():
        if node.tag == W + "t" and node.text:
            out.append(node.text)
        elif node.tag == W + "tab":
            out.append("\t")
        elif node.tag in (W + "br", W + "cr"):
            out.append(" ")
    return "".join(out).strip()


def _is_heading(p) -> bool:
    style = p.find(f"{W}pPr/{W}pStyle")
    return style is not None and bool(HEADING.match(style.get(W + "val", "")))


def extract(sink: Sink, args) -> dict:
    try:
        zf = zipfile.ZipFile(args.input)
        size = zf.getinfo("word/document.xml").file_size
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ExtractionError("malformed", type(exc).__name__) from exc
    section_no, title, blocks, paragraph, tables = 1, "", [], 0, 0

    def flush():
        nonlocal section_no, blocks
        if not blocks:
            return
        sink.unit(section_no, "section", lines_of(t for _, t in blocks))
        chunk_blocks(sink, section_no, blocks, "section", args.chunk,
                     lambda a, b: {"kind": "paragraphs", "section": title, "paragraph_start": a, "paragraph_end": b}, title)
        section_no, blocks = section_no + 1, []

    with zf:
        progress(0, 100, "leyendo el documento")
        depth_table, seen = 0, 0
        body = None
        for event, el in open_zip_xml(zf, "word/document.xml"):
            if event == "start":
                if el.tag == W + "tbl":
                    depth_table += 1
                elif el.tag == W + "body":
                    body = el
                continue
            if el.tag == W + "tbl":
                depth_table -= 1
                if depth_table:
                    continue
                rows = [[_text(c) for c in tr.findall(W + "tc")] for tr in el.findall(W + "tr")]
                sink.emit("table", page=section_no, idx=tables, bbox=[0, 0, 0, 0], rows=rows)
                tables += 1
                paragraph += 1
                blocks += [(paragraph, " | ".join(r)) for r in rows if any(r)]
            elif el.tag == W + "p" and not depth_table:
                paragraph += 1
                text = _text(el)
                if text and _is_heading(el):
                    flush()
                    title = text[:200]
                    sink.emit("outline", page=section_no, text=title)
                    blocks.append((paragraph, text))
                elif text:
                    blocks.append((paragraph, text))
                    if len(blocks) >= PARAGRAPHS_PER_SECTION:
                        flush()
            else:
                continue
            el.clear()
            if body is not None:  # drop processed siblings so memory stays flat
                while len(body) > 1:
                    del body[0]
            seen += 1
            if seen % 2000 == 0:
                progress(min(99, seen * 400 * 100 // max(size, 1)), 100, "extrayendo texto")
        flush()
    progress(100, 100, "extrayendo texto")
    return {"page_count": max(1, section_no - 1), "metadata": {"paragraphs": paragraph, "tables": tables}}
