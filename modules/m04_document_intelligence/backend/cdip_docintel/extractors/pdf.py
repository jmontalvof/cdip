"""PDF extractor: text lines with coordinates, tables, image boxes, OCR of scanned pages, page-bounded chunks.

Pages are processed one at a time and their parsed objects released; the raw lines go to a temporary file so that
the second pass (heading detection needs the median font size of the whole document) stays bounded in memory."""

from __future__ import annotations

import json
import os
import re
import shutil
import statistics
import subprocess
import tempfile

from .common import ExtractionError, Sink, progress, split_long

LETTER = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]")


def group_lines(words: list[dict], tol: float = 3.0) -> list[dict]:
    """Group words into lines by vertical position; each line keeps its bbox and median font size."""
    lines: list[dict] = []
    for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        line = next((ln for ln in lines if abs(ln["top"] - w["top"]) <= tol), None)
        if line is None:
            line = {"top": w["top"], "words": []}
            lines.append(line)
        line["words"].append(w)
    out = []
    for ln in sorted(lines, key=lambda ln: ln["top"]):
        ws = sorted(ln["words"], key=lambda w: w["x0"])
        text = " ".join(w["text"] for w in ws).strip()
        if not text:
            continue
        sizes = [w.get("size") or 0 for w in ws]
        out.append({"text": text, "bbox": [round(min(w["x0"] for w in ws), 2), round(min(w["top"] for w in ws), 2),
                                           round(max(w["x1"] for w in ws), 2), round(max(w["bottom"] for w in ws), 2)],
                    "size": round(statistics.median(sizes), 2) if sizes else 0.0})
    return out


def ocr_page(pdf_path: str, index: int, args, workdir: str) -> tuple[list[dict], float | None]:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(pdf_path)
    try:
        page = pdf[index]
        scale = args.dpi / 72.0
        image = page.render(scale=scale).to_pil()
        png = os.path.join(workdir, f"p{index}.png")
        image.save(png)
    finally:
        pdf.close()
    res = subprocess.run(["tesseract", png, "stdout", "-l", args.lang, "--psm", "3", "tsv"], capture_output=True,
                         timeout=args.page_timeout, check=False, env={"PATH": "/usr/bin:/bin", "OMP_THREAD_LIMIT": "1"})
    os.remove(png)
    if res.returncode != 0:
        raise RuntimeError(f"tesseract exit {res.returncode}")
    groups: dict[tuple, list[dict]] = {}
    confs = []
    for row in res.stdout.decode("utf-8", "replace").splitlines()[1:]:
        f = row.split("\t")
        if len(f) < 12 or f[0] != "5" or not f[11].strip():
            continue
        conf = float(f[10])
        if conf < 0:
            continue
        confs.append(conf)
        left, top, width, height = (int(x) / scale for x in f[6:10])
        groups.setdefault((int(f[2]), int(f[3]), int(f[4])), []).append(
            {"text": f[11].strip(), "x0": left, "top": top, "x1": left + width, "bottom": top + height, "size": height})
    lines = []
    for key in sorted(groups, key=lambda k: min(w["top"] for w in groups[k])):
        ws = sorted(groups[key], key=lambda w: w["x0"])
        lines.append({"text": " ".join(w["text"] for w in ws),
                      "bbox": [round(min(w["x0"] for w in ws), 2), round(min(w["top"] for w in ws), 2),
                               round(max(w["x1"] for w in ws), 2), round(max(w["bottom"] for w in ws), 2)],
                      "size": round(statistics.median(w["size"] for w in ws), 2)})
    return lines, (round(sum(confs) / len(confs), 1) if confs else None)


def paragraphs(lines: list[dict], heading_size: float) -> list[dict]:
    paras: list[dict] = []
    prev = None
    for ln in lines:
        is_heading = heading_size and ln["size"] >= heading_size and len(ln["text"]) <= 120 and LETTER.search(ln["text"])
        height = max(1.0, ln["bbox"][3] - ln["bbox"][1])
        new = prev is None or is_heading or prev.get("heading") or (ln["bbox"][1] - prev["bbox"][3]) > 0.9 * height
        if new:
            paras.append({"text": ln["text"], "bbox": list(ln["bbox"]), "heading": bool(is_heading)})
        else:
            p = paras[-1]
            p["text"] += " " + ln["text"]
            p["bbox"] = [min(p["bbox"][0], ln["bbox"][0]), min(p["bbox"][1], ln["bbox"][1]),
                         max(p["bbox"][2], ln["bbox"][2]), max(p["bbox"][3], ln["bbox"][3])]
        prev = paras[-1] if not is_heading else {"bbox": ln["bbox"], "heading": True}
    return paras


def chunk_page(page_no: int, paras: list[dict], source: str, section: str, size: int, overlap: int) -> tuple[list[dict], str]:
    chunks: list[dict] = []
    cur_text, cur_box = "", None

    def flush():
        nonlocal cur_text, cur_box
        if cur_text.strip():
            chunks.append({"page": page_no, "text": cur_text.strip(), "bbox": [round(v, 2) for v in cur_box],
                           "section": section, "source": source})
        tail = cur_text[-overlap:] if overlap else ""
        cur_text = tail[tail.find(" ") + 1:] if " " in tail else ""
        cur_box = list(cur_box) if (cur_text and cur_box) else None

    for p in paras:
        if p["heading"]:
            if cur_text.strip() and len(cur_text) > overlap:
                flush()
            section = p["text"][:200]
        for piece in (split_long(p["text"], size) if len(p["text"]) > size else [p["text"]]):
            if cur_text and len(cur_text) + len(piece) + 1 > size:
                flush()
            cur_text = (cur_text + "\n" + piece).strip() if cur_text else piece
            cur_box = p["bbox"] if cur_box is None else [min(cur_box[0], p["bbox"][0]), min(cur_box[1], p["bbox"][1]),
                                                        max(cur_box[2], p["bbox"][2]), max(cur_box[3], p["bbox"][3])]
    if cur_text.strip() and (not chunks or cur_text.strip() not in chunks[-1]["text"]):
        chunks.append({"page": page_no, "text": cur_text.strip(), "bbox": [round(v, 2) for v in cur_box],
                       "section": section, "source": source})
    return chunks, section


def extract(sink: Sink, args) -> dict:
    import pdfplumber
    from pypdf import PdfReader

    try:
        reader = PdfReader(args.input)
        encrypted = bool(reader.is_encrypted)
        if encrypted and not reader.decrypt(""):
            raise ExtractionError("encrypted", "el documento está cifrado con contraseña")
        xmp = reader.xmp_metadata is not None
        form_fields = sorted(str(k)[:80] for k in (reader.get_fields() or {}))[:200]
        del reader
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError("malformed", type(exc).__name__) from exc
    ocr_available = args.ocr and shutil.which("tesseract") is not None
    fonts, sizes, total_tables, total_images = set(), [], 0, 0
    with tempfile.TemporaryDirectory(dir=args.workdir) as workdir, pdfplumber.open(args.input, password="") as pdf:
        total = len(pdf.pages)
        if args.max_pages and total > args.max_pages:
            raise ExtractionError("too_many_pages", f"{total} páginas (máximo {args.max_pages})")
        info = {k: str(v)[:500] for k, v in (pdf.metadata or {}).items() if isinstance(v, (str, int, float))}
        progress(0, total, "extrayendo texto")
        raw_path = os.path.join(workdir, "pages.ndjson")
        with open(raw_path, "w", encoding="utf-8") as raw:
            for i, page in enumerate(pdf.pages):
                words = page.extract_words(keep_blank_chars=False, use_text_flow=False, extra_attrs=["size", "fontname"])
                for w in words:
                    fonts.add(str(w.get("fontname", ""))[:80])
                lines, source, conf = group_lines(words), "text", None
                if len(page.chars) < args.min_chars and ocr_available:
                    progress(i, total, f"OCR de la página {i + 1}")
                    try:
                        lines, conf = ocr_page(args.input, i, args, workdir)
                        source = "ocr" if lines else "empty"
                    except (subprocess.TimeoutExpired, RuntimeError, OSError):
                        source = "empty" if not lines else "text"
                elif not lines:
                    source = "empty"
                for t_idx, table in enumerate(page.find_tables()):
                    rows = [[(c or "").strip() for c in row] for row in table.extract()]
                    sink.emit("table", page=i + 1, idx=t_idx, bbox=[round(v, 2) for v in table.bbox], rows=rows)
                    total_tables += 1
                for im_idx, im in enumerate(page.images):
                    src = im.get("srcsize") or (None, None)
                    sink.emit("image", page=i + 1, idx=im_idx,
                              bbox=[round(float(im[k]), 2) for k in ("x0", "top", "x1", "bottom")],
                              width=int(src[0]) if src[0] else None, height=int(src[1]) if src[1] else None)
                    total_images += 1
                if source == "text":
                    sizes += [ln["size"] for ln in lines if ln["size"]]
                raw.write(json.dumps({"page": i + 1, "width": round(float(page.width), 2),
                                      "height": round(float(page.height), 2), "rotation": int(page.rotation or 0) % 360,
                                      "source": source, "ocr_confidence": conf, "lines": lines}, ensure_ascii=False) + "\n")
                page.close()  # release the parsed objects of this page
                progress(i + 1, total, "extrayendo texto")
        body = statistics.median(sizes) if sizes else 0.0
        heading_size = round(body * 1.25, 2) if body else 0.0
        section = ""
        with open(raw_path, encoding="utf-8") as raw:
            for line in raw:
                p = json.loads(line)
                paras = paragraphs(p["lines"], heading_size if p["source"] == "text" else 0.0)
                for para in paras:
                    if para["heading"]:
                        sink.emit("outline", page=p["page"], text=para["text"][:200])
                sink.unit(p["page"], p["source"], p["lines"], p["width"], p["height"], p["rotation"], p["ocr_confidence"])
                if p["source"] in ("text", "ocr"):
                    chunks, section = chunk_page(p["page"], paras, p["source"], section, args.chunk, args.overlap)
                    for c in chunks:
                        sink.chunk(c["page"], c["text"], c["source"], section=c["section"], bbox=c["bbox"])
    return {"page_count": total, "encrypted": encrypted,
            "metadata": {"info": info, "xmp": xmp, "fonts": sorted(f for f in fonts if f)[:100], "form_fields": form_fields,
                         "ocr_available": ocr_available, "body_font_size": body}}
