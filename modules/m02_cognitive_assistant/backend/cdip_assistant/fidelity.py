"""Fidelity validation of an edited copy against the original version (directive §11, steps 4–8).

1. Structure: QPDF check of the draft and a full open with pdfium.
2. Document-level properties compared one by one: document information, XMP, PDF version, encryption, outlines
   (bookmarks), links, form fields, optional content (layers), output intents (colour profiles), attachments and fonts.
3. Page geometry of every kept page (media/crop boxes).
4. Visual comparison: each kept page of the original and of the draft is rendered with pdfium at the same scale (with
   the user's extra rotation applied to the original), and every pixel that changes OUTSIDE the zones declared by the
   edit operations is counted. Any such change fails the validation.

The result is a compact report (stored with the new version in the repository, ≤ 16 KB).
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any

import pikepdf
from pikepdf import Name, Pdf

from .pdfedit import PDFIUM_LOCK, PageRecord, _box, _fields, _page_fonts

DIFF_THRESHOLD = 16           # max per-channel difference that counts as a changed pixel (pdfium renders deterministically)
MAX_OUTSIDE_RATIO = 0.0       # changed pixels allowed outside the zones (strict)
ZONE_MARGIN_PX = 3


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _props(path: Path) -> dict[str, Any]:
    with Pdf.open(path) as pdf:
        root = pdf.Root
        info = {}
        if pdf.trailer.get("/Info") is not None:
            for k, v in pdf.docinfo.items():
                try:
                    info[str(k)] = str(v)
                except Exception:
                    info[str(k)] = repr(v)
        xmp = root.get("/Metadata")
        outlines = []
        try:
            with pdf.open_outline() as ol:
                stack = list(ol.root)
                while stack and len(outlines) < 5000:
                    it = stack.pop(0)
                    outlines.append(it.title)
                    stack[0:0] = list(it.children)
        except Exception:
            pass
        links = 0
        annots_by_page = []
        fonts: dict[int, set[str]] = {}
        boxes = []
        for i, page in enumerate(pdf.pages):
            ann = page.obj.get("/Annots", [])
            per = [str(a.get("/Subtype")) for a in ann]
            annots_by_page.append(per)
            links += per.count("/Link")
            fonts[i] = {str(f.get("/BaseFont", "?")) for _, f in _page_fonts(page)}
            boxes.append([round(v, 2) for v in _box(page)])
        acro = root.get("/AcroForm")
        fields = sorted(str(f.get("/T", "")) for f in _fields(acro) if f.get("/T") is not None)
        ocgs = []
        if "/OCProperties" in root:
            ocgs = sorted(str(o.get("/Name", "")) for o in root.OCProperties.get("/OCGs", []))
        intents = [str(o.get("/OutputConditionIdentifier", "")) for o in root.get("/OutputIntents", [])]
        try:
            attachments = sorted(pdf.attachments.keys())
        except Exception:
            attachments = []
        return {"info": info, "xmp_sha256": hashlib.sha256(xmp.read_bytes()).hexdigest() if xmp is not None else None,
                "pdf_version": pdf.pdf_version, "encrypted": pdf.is_encrypted, "outlines": outlines, "links": links,
                "annots": annots_by_page, "fields": fields, "ocgs": ocgs, "intents": intents,
                "attachments": attachments, "fonts": fonts, "boxes": boxes, "pages": len(pdf.pages)}


def _structure(path: Path) -> list[str]:
    try:
        with Pdf.open(path) as pdf:
            problems = [str(p) for p in pdf.check_pdf_syntax()]
    except pikepdf.PdfError as exc:
        return [f"no se puede abrir: {exc}"[:200]]
    return problems[:20]


def _zone_box(z: list[float], crop: tuple[float, float, float, float], rot: int, scale: float, size: tuple[int, int]):
    """PDF user-space rectangle -> pixel box in a page rendered with total rotation `rot` (clockwise)."""
    left, bottom, right, top = crop
    W, H = (right - left) * scale, (top - bottom) * scale
    pts = []
    for x, y in ((z[0], z[1]), (z[2], z[1]), (z[0], z[3]), (z[2], z[3])):
        u, v = (x - left) * scale, (top - y) * scale  # unrotated image coordinates
        if rot == 90:
            u, v = H - v, u
        elif rot == 180:
            u, v = W - u, H - v
        elif rot == 270:
            u, v = v, W - u
        pts.append((u, v))
    x0 = max(0, int(min(p[0] for p in pts)) - ZONE_MARGIN_PX)
    y0 = max(0, int(min(p[1] for p in pts)) - ZONE_MARGIN_PX)
    x1 = min(size[0], int(max(p[0] for p in pts)) + ZONE_MARGIN_PX + 1)
    y1 = min(size[1], int(max(p[1] for p in pts)) + ZONE_MARGIN_PX + 1)
    return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None


def _visual(original: Path, draft: Path, pages: list[PageRecord], scale: float, max_pages: int) -> dict[str, Any]:
    import pypdfium2 as pdfium
    from PIL import Image, ImageChops, ImageDraw

    kept = [(i, r) for i, r in enumerate(pages) if r.origin is not None]
    changed = [k for k in kept if k[1].zones or k[1].rotation]
    if len(kept) > max_pages:  # very long documents: every changed page + an even sample of the rest
        rest = [k for k in kept if k not in changed]
        step = max(1, len(rest) // max(1, max_pages - len(changed)))
        kept = sorted(changed + rest[::step][: max(0, max_pages - len(changed))])
        sampled = True
    else:
        sampled = False
    results = []
    worst = 0
    with PDFIUM_LOCK:
        a_doc, b_doc = pdfium.PdfDocument(str(original)), pdfium.PdfDocument(str(draft))
        try:
            for i, rec in kept:
                pa, pb = a_doc[rec.origin], b_doc[i]
                ia = pa.render(scale=scale, rotation=rec.rotation, may_draw_forms=True).to_pil().convert("RGB")
                ib = pb.render(scale=scale, may_draw_forms=True).to_pil().convert("RGB")
                rot = pb.get_rotation()
                crop = tuple(pb.get_cropbox())
                pa.close()
                pb.close()
                if ia.size != ib.size:
                    results.append({"page": i + 1, "outside_changed_px": ia.size[0] * ia.size[1], "inside_changed_px": 0,
                                    "detail": "tamaño de página distinto"})
                    worst = max(worst, ia.size[0] * ia.size[1])
                    continue
                r, g, b = ImageChops.difference(ia, ib).split()
                diff = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v > DIFF_THRESHOLD else 0)
                total_changed = diff.histogram()[255]
                mask = Image.new("L", diff.size, 255)
                draw = ImageDraw.Draw(mask)
                for z in rec.zones:
                    box = _zone_box(z, crop, rot, scale, diff.size)
                    if box:
                        draw.rectangle(box, fill=0)
                outside = ImageChops.multiply(diff, mask).histogram()[255]
                worst = max(worst, outside)
                results.append({"page": i + 1, "outside_changed_px": outside, "inside_changed_px": total_changed - outside})
        finally:
            a_doc.close()
            b_doc.close()
    total_px = sum(1 for _ in results)
    return {"pages_compared": total_px, "sampled": sampled, "scale": scale, "pages": results,
            "outside_changes": sum(1 for r in results if r["outside_changed_px"] > 0), "max_outside_px": worst}


def validate(original: Path, draft: Path, pages: list[PageRecord], operations: list[str], *, scale: float = 1.0,
             max_pages: int = 300) -> dict[str, Any]:
    t0 = time.monotonic()
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str = "", severity: str = "error") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail[:300], "severity": "info" if ok else severity})

    problems = _structure(draft)
    errors_s = [p for p in problems if not p.startswith("WARNING")]
    check("estructura", not errors_s, "; ".join(errors_s) if errors_s else "estructura PDF válida (QPDF)")
    if problems and not errors_s:
        check("avisos de estructura", False, "; ".join(problems), "warning")
    a, b = _props(original), _props(draft)
    kept_origins = [r.origin for r in pages if r.origin is not None]
    deleted = sorted(set(range(a["pages"])) - set(kept_origins))
    check("número de páginas", b["pages"] == len(pages), f"{a['pages']} → {b['pages']}")
    info_a = {k: v for k, v in a["info"].items()}
    check("metadatos del documento", info_a == b["info"],
          "conservados" if info_a == b["info"] else "difieren: " + ", ".join(sorted({k for k, _ in set(info_a.items()) ^ set(b["info"].items())}))[:200])
    check("metadatos XMP", a["xmp_sha256"] == b["xmp_sha256"], "conservados" if a["xmp_sha256"] == b["xmp_sha256"] else "modificados")
    check("versión PDF", b["pdf_version"] >= a["pdf_version"], f"{a['pdf_version']} → {b['pdf_version']}")
    check("cifrado", a["encrypted"] == b["encrypted"], "sin cambios" if a["encrypted"] == b["encrypted"] else "cambiado")
    check("marcadores", a["outlines"] == b["outlines"], f"{len(a['outlines'])} marcadores" +
          ("" if a["outlines"] == b["outlines"] else f" → {len(b['outlines'])}"), "warning" if deleted else "error")
    links_kept = sum(a["annots"][o].count("/Link") for o in kept_origins)
    links_draft = sum(b["annots"][i].count("/Link") for i, r in enumerate(pages) if r.origin is not None)
    check("enlaces", links_kept == links_draft, f"{links_draft} enlaces en las páginas conservadas")
    lost_annots = [i + 1 for i, r in enumerate(pages) if r.origin is not None
                   and not _is_prefix(a["annots"][r.origin], b["annots"][i])]
    check("anotaciones existentes", not lost_annots,
          "conservadas" if not lost_annots else f"cambiadas en las páginas {lost_annots[:10]}")
    merged = any(r.source == "merge" for r in pages)

    def same(x: list, y: list) -> bool:  # merged pages may ADD fields/layers; nothing original may disappear
        return set(x) <= set(y) if merged else x == y
    check("campos de formulario", same(a["fields"], b["fields"]), f"{len(b['fields'])} campos",
          "warning" if deleted else "error")
    check("capas (contenido opcional)", same(a["ocgs"], b["ocgs"]), f"{len(b['ocgs'])} capas")
    check("perfiles de color (OutputIntents)", a["intents"] == b["intents"], f"{len(b['intents'])} perfiles")
    check("adjuntos", a["attachments"] == b["attachments"], f"{len(b['attachments'])} adjuntos")
    missing_fonts = []
    for i, r in enumerate(pages):
        if r.origin is not None and not a["fonts"][r.origin] <= b["fonts"][i]:
            missing_fonts.append(i + 1)
    check("fuentes", not missing_fonts, "todas las fuentes originales presentes" if not missing_fonts
          else f"faltan fuentes en las páginas {missing_fonts[:10]}")
    bad_boxes = [i + 1 for i, r in enumerate(pages) if r.origin is not None and a["boxes"][r.origin] != b["boxes"][i]]
    check("geometría de página", not bad_boxes, "sin cambios" if not bad_boxes else f"cambia en {bad_boxes[:10]}")
    try:
        visual = _visual(original, draft, pages, scale, max_pages)
        ok = visual["max_outside_px"] <= MAX_OUTSIDE_RATIO
        check("comparación visual fuera de las zonas editadas", ok,
              f"{visual['pages_compared']} páginas comparadas" + (" (muestreo)" if visual["sampled"] else "")
              + ("" if ok else f"; cambios inesperados en {visual['outside_changes']} páginas"))
    except Exception as exc:  # a render failure is a validation failure, never a pass
        visual = {"pages_compared": 0, "error": type(exc).__name__}
        check("comparación visual fuera de las zonas editadas", False, "no se pudo renderizar el documento")
    errors = [c for c in checks if not c["ok"] and c["severity"] == "error"]
    warnings = [c for c in checks if not c["ok"] and c["severity"] == "warning"]
    return {
        "passed": not errors, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "engine": "pikepdf/QPDF + pdfium", "original_sha256": sha256(original), "draft_sha256": sha256(draft),
        "operations": operations[-50:], "pages_before": a["pages"], "pages_after": b["pages"],
        "deleted_pages": [d + 1 for d in deleted][:200],
        "new_pages": [i + 1 for i, r in enumerate(pages) if r.origin is None][:200],
        "checks": checks, "errors": len(errors), "warnings": len(warnings),
        "visual": {k: v for k, v in visual.items() if k != "pages"},
        "visual_pages": [p for p in visual.get("pages", []) if p["outside_changed_px"] or p["inside_changed_px"]][:60],
        "duration_ms": int((time.monotonic() - t0) * 1000),
    }


def _is_prefix(before: list[str], after: list[str]) -> bool:
    """Existing annotations must all still be there, in order; new ones are only appended."""
    return after[: len(before)] == before


__all__ = ["validate", "sha256", "Name"]
