"""PPTX extractor: one unit per slide, in presentation order (text, tables and speaker notes)."""

from __future__ import annotations

import posixpath
import re
import zipfile

from .common import ExtractionError, Sink, chunk_blocks, lines_of, parse_zip_xml, progress

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _rels(zf, part: str) -> dict[str, tuple[str, str]]:
    name = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
    if name not in zf.namelist():
        return {}
    out = {}
    for rel in parse_zip_xml(zf, name):
        if rel.get("TargetMode") != "External":  # external targets are never followed
            target = posixpath.normpath(posixpath.join(posixpath.dirname(part), rel.get("Target", "")))
            out[rel.get("Id", "")] = (rel.get("Type", "").rsplit("/", 1)[-1], target.lstrip("/"))
    return out


def _slides(zf) -> list[str]:
    rels = _rels(zf, "ppt/presentation.xml")
    root = parse_zip_xml(zf, "ppt/presentation.xml")
    ordered = [rels[s.get(R + "id")][1] for s in root.iter(P + "sldId") if s.get(R + "id") in rels]
    names = set(zf.namelist())
    ordered = [n for n in ordered if n in names]
    return ordered or sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                             key=lambda n: int(re.findall(r"\d+", n)[-1]))


def _paragraphs(root) -> list[str]:
    return [t for t in ("".join(x.text or "" for x in p.iter(A + "t")).strip() for p in root.iter(A + "p")) if t]


def extract(sink: Sink, args) -> dict:
    try:
        zf = zipfile.ZipFile(args.input)
        slides = _slides(zf)
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ExtractionError("malformed", type(exc).__name__) from exc
    tables = 0
    with zf:
        for number, part in enumerate(slides, start=1):
            progress(number - 1, len(slides), f"diapositiva {number}")
            root = parse_zip_xml(zf, part)
            texts = _paragraphs(root)
            title = texts[0][:200] if texts else f"Diapositiva {number}"
            for tbl in root.iter(A + "tbl"):
                rows = [["".join(x.text or "" for x in tc.iter(A + "t")).strip() for tc in tr.findall(A + "tc")]
                        for tr in tbl.findall(A + "tr")]
                sink.emit("table", page=number, idx=tables, bbox=[0, 0, 0, 0], rows=rows)
                tables += 1
            for kind, target in _rels(zf, part).values():
                if kind == "notesSlide" and target in zf.namelist():
                    notes = [t for t in _paragraphs(parse_zip_xml(zf, target)) if not t.isdigit()]
                    texts += [f"Notas: {t}" for t in notes]
            sink.emit("outline", page=number, text=title)
            sink.unit(number, "slide", lines_of(texts))
            chunk_blocks(sink, number, list(enumerate(texts, start=1)), "slide", args.chunk,
                         lambda a, b, n=number: {"kind": "slide", "slide": n}, title)
    progress(len(slides), len(slides), "extrayendo texto")
    return {"page_count": len(slides), "metadata": {"slides": len(slides), "tables": tables}}
