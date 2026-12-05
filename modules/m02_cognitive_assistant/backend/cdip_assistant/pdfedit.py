"""Selective PDF editing on a COPY of a stored version (directive §11). Libraries: pikepdf (MPL-2.0, on QPDF Apache-2.0)
for the object-level changes and pypdfium2 (Apache-2.0/BSD-3) to locate text. PyMuPDF (AGPL) is deliberately not used.

Principles:
- The document is NEVER rebuilt or re-rendered: every operation adds or changes the minimum set of objects (a page
  entry in the page tree, an annotation, an appended content stream wrapped in q/Q, one rewritten text operator).
  Fonts, images, vectors, layers, forms, bookmarks, links, metadata, XMP and colour profiles are carried over by QPDF
  untouched.
- Every operation declares the zones where it is allowed to change pixels; fidelity.py renders the original and the
  draft and rejects any change outside those zones.
- Restrictions are never bypassed: encrypted documents with edit restrictions, signed documents and XFA forms only
  offer the operations that cannot break them (none, in this version) and say so.
"""

from __future__ import annotations

import io
import re
import threading
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pikepdf
from pikepdf import Array, Dictionary, Name, Pdf, Stream, String

# pdfium is not thread-safe: every use goes through this lock (fidelity.py shares it).
PDFIUM_LOCK = threading.Lock()

ALL_OPERATIONS = ("rotate", "delete", "reorder", "insert_blank", "merge", "split", "add_text", "add_image", "highlight",
                  "note", "freetext", "replace_text")
STRUCTURAL = {"rotate", "delete", "reorder", "insert_blank", "merge", "split"}
CONTENT = {"add_text", "add_image", "replace_text"}
ANNOTATION = {"highlight", "note", "freetext"}


class EditError(Exception):
    """A refused or impossible operation. `message` is shown to the end user (es-ES)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# ---------------------------------------------------------------------------------------------- page records
@dataclass
class PageRecord:
    """Where a draft page comes from and which areas the edits may change."""
    origin: int | None                  # 0-based page index in the ORIGINAL document; None for new pages
    rotation: int = 0                   # extra rotation applied by the user (0/90/180/270)
    zones: list[list[float]] = field(default_factory=list)  # [x0, y0, x1, y1] in PDF user space of this page
    source: str = ""                    # for new pages: "blank" or "merge"

    def to_dict(self) -> dict[str, Any]:
        return {"origin": self.origin, "rotation": self.rotation, "zones": self.zones, "source": self.source}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PageRecord":
        return cls(d["origin"], d.get("rotation", 0), [list(z) for z in d.get("zones", [])], d.get("source", ""))


# ---------------------------------------------------------------------------------------------- analysis
def _fields(acro: Any):
    stack = list(acro.get("/Fields", [])) if acro is not None else []
    seen = 0
    while stack and seen < 20000:
        f = stack.pop()
        seen += 1
        yield f
        stack.extend(f.get("/Kids", []))


def analyse(path: Path, max_pages: int) -> dict[str, Any]:
    """Inspect a PDF and decide which operations keep fidelity. Never modifies the file."""
    warnings: list[str] = []
    blocked: dict[str, str] = {}
    try:
        pdf = Pdf.open(path)
    except pikepdf.PasswordError:
        return {"editable": False, "pages": 0, "operations": [], "warnings": [],
                "reason": "El documento está protegido con contraseña de apertura. No se puede editar."}
    except pikepdf.PdfError:
        return {"editable": False, "pages": 0, "operations": [], "warnings": [],
                "reason": "El archivo no es un PDF válido o está dañado. No se puede editar."}
    with pdf:
        n = len(pdf.pages)
        root = pdf.Root
        acro = root.get("/AcroForm")
        signed = any(f.get("/FT") == Name.Sig and f.get("/V") is not None for f in _fields(acro)) or \
            bool(acro is not None and int(acro.get("/SigFlags", 0)) & 1)
        xfa = acro is not None and acro.get("/XFA") is not None
        fields = sum(1 for f in _fields(acro) if f.get("/FT") is not None)
        perms = None
        if pdf.is_encrypted:
            a = pdf.allow
            perms = {"modify": bool(a.modify_other), "annotate": bool(a.modify_annotation),
                     "assemble": bool(a.modify_assembly), "extract": bool(a.extract)}
        fonts, unembedded = _fonts(pdf)
        pdfa = _pdfa(pdf)
        info = {"pages": n, "pdf_version": pdf.pdf_version, "encrypted": pdf.is_encrypted, "permissions": perms,
                "signed": signed, "xfa": xfa, "form_fields": fields, "fonts": len(fonts),
                "fonts_not_embedded": sorted(unembedded)[:20], "tagged": "/StructTreeRoot" in root,
                "layers": "/OCProperties" in root, "outlines": "/Outlines" in root, "pdfa": pdfa,
                "output_intents": len(root.get("/OutputIntents", [])), "attachments": _attachments(pdf)}
    if signed:
        reason = ("El documento tiene firma digital. Cualquier modificación invalidaría la firma, por lo que la edición "
                  "está desactivada. Puedes descargarlo o subir una versión editada externamente.")
        return {"editable": False, "operations": [], "warnings": [], "reason": reason, **info}
    if xfa:
        return {"editable": False, "operations": [], "warnings": [], **info,
                "reason": "El documento contiene un formulario dinámico (XFA) que no puede editarse con fidelidad."}
    if n > max_pages:
        return {"editable": False, "operations": [], "warnings": [], **info,
                "reason": f"El documento tiene {n} páginas; el editor admite como máximo {max_pages}."}
    if perms is not None:
        if not perms["modify"]:
            for op in CONTENT | {"insert_blank", "merge", "rotate"}:
                blocked[op] = "restricted"
        if not perms["assemble"]:
            for op in STRUCTURAL:
                blocked[op] = "restricted"
        if not perms["annotate"]:
            for op in ANNOTATION:
                blocked[op] = "restricted"
        if blocked:
            warnings.append("El documento tiene restricciones de edición establecidas por su autor; solo se ofrecen "
                            "las operaciones permitidas. Las restricciones no se eluden.")
    if fields:
        warnings.append(f"El documento tiene un formulario con {fields} campos: se conservan sin cambios. Eliminar o "
                        "reordenar páginas con campos puede afectar al formulario.")
    if unembedded:
        warnings.append("Algunas fuentes no están incrustadas; su aspecto depende del visor. No se modifican.")
    if pdfa:
        warnings.append(f"El documento declara conformidad PDF/A ({pdfa}). Añadir texto, imágenes o anotaciones puede "
                        "afectar a esa conformidad; la validación lo indica.")
    if info["tagged"]:
        warnings.append("El documento es accesible (etiquetado). Las páginas añadidas o el texto nuevo no se etiquetan.")
    ops = [op for op in ALL_OPERATIONS if op not in blocked]
    return {"editable": bool(ops), "operations": ops, "warnings": warnings, "reason": None, **info}


def _fonts(pdf: Pdf) -> tuple[set[str], set[str]]:
    names: set[str] = set()
    unembedded: set[str] = set()
    for page in pdf.pages:
        for _, font in _page_fonts(page):
            base = str(font.get("/BaseFont", "?"))
            names.add(base)
            if not _embedded(font):
                unembedded.add(base.lstrip("/"))
    return names, unembedded


def _page_fonts(page) -> list[tuple[str, Any]]:
    res = page.obj.get("/Resources")
    fonts = res.get("/Font") if res is not None else None
    if fonts is None:
        return []
    return [(str(k), v) for k, v in fonts.items()]


def _embedded(font) -> bool:
    if font.get("/Subtype") == Name.Type3:
        return True
    desc = font.get("/FontDescriptor")
    if font.get("/Subtype") == Name.Type0:
        kids = font.get("/DescendantFonts", [])
        desc = kids[0].get("/FontDescriptor") if len(kids) else None
    return desc is not None and any(k in desc for k in ("/FontFile", "/FontFile2", "/FontFile3"))


def _pdfa(pdf: Pdf) -> str | None:
    try:
        meta = pdf.Root.get("/Metadata")
        if meta is None:
            return None
        raw = meta.read_bytes()[:200000].decode("utf-8", "ignore")
    except Exception:
        return None
    part = re.search(r"pdfaid:part(?:>|=\")\s*(\d)", raw)
    conf = re.search(r"pdfaid:conformance(?:>|=\")\s*([A-Za-z])", raw)
    return f"PDF/A-{part.group(1)}{(conf.group(1).lower() if conf else '')}" if part else None


def _attachments(pdf: Pdf) -> int:
    try:
        return len(pdf.attachments)
    except Exception:
        return 0


# ---------------------------------------------------------------------------------------------- helpers
def _now_pdf() -> str:
    return datetime.now(timezone.utc).strftime("D:%Y%m%d%H%M%SZ")


def _box(page) -> tuple[float, float, float, float]:
    box = page.obj.get("/CropBox") or page.obj.get("/MediaBox")
    if box is None:
        box = page.mediabox
    x0, y0, x1, y1 = (float(v) for v in box)
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def _check_page(n: int, page: int) -> int:
    if not isinstance(page, int) or not 1 <= page <= n:
        raise EditError("invalid_page", f"La página {page} no existe (el documento tiene {n}).")
    return page - 1


def _rect(r: Any) -> list[float]:
    if not isinstance(r, (list, tuple)) or len(r) != 4 or not all(isinstance(v, (int, float)) for v in r):
        raise EditError("invalid_rect", "Rectángulo no válido.")
    x0, y0, x1, y1 = (float(v) for v in r)
    return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]


def _color(c: Any, default: tuple[float, float, float]) -> tuple[float, float, float]:
    if c is None:
        return default
    if isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c):
        return tuple(int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[return-value]
    raise EditError("invalid_color", "Color no válido (formato #RRGGBB).")


def _winansi(text: str) -> bytes:
    try:
        return text.encode("cp1252")
    except UnicodeEncodeError as exc:
        raise EditError("unsupported_chars", "El texto contiene caracteres no admitidos por la fuente estándar "
                        f"(«{text[exc.start:exc.end]}»).") from exc


def _pdf_str(b: bytes) -> bytes:
    return b"(" + b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)").replace(b"\r", b"\\r").replace(b"\n", b"\\n") + b")"


def _helvetica(pdf: Pdf) -> Dictionary:
    return pdf.make_indirect(Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica,
                                        Encoding=Name.WinAnsiEncoding))


def _append_content(pdf: Pdf, page, ops: bytes) -> None:
    """Add drawing on top of the page without touching its existing content streams: the original content is wrapped
    in q ... Q (two new tiny streams) so that its graphics state cannot leak into the addition."""
    page.contents_add(Stream(pdf, b"q\n"), prepend=True)
    page.contents_add(Stream(pdf, b"Q\n" + ops), prepend=False)


def _wrap(text: str, size: float, width: float) -> list[str]:
    max_chars = max(1, int(width / (size * 0.5)))
    lines: list[str] = []
    for para in text.splitlines() or [""]:
        line = ""
        for word in para.split(" "):
            cand = f"{line} {word}".strip() if line else word
            if len(cand) <= max_chars:
                line = cand
            else:
                if line:
                    lines.append(line)
                while len(word) > max_chars:
                    lines.append(word[:max_chars])
                    word = word[max_chars:]
                line = word
        lines.append(line)
    return lines


def _annot_base(pdf: Pdf, subtype: Name, rect: list[float], contents: str, author: str, color) -> Dictionary:
    d = Dictionary(Type=Name.Annot, Subtype=subtype, Rect=Array(rect), F=4, M=String(_now_pdf()),
                   NM=String(f"cdip-{datetime.now(timezone.utc).timestamp():.6f}"), C=Array(list(color)))
    if contents:
        d.Contents = String(contents)
    if author:
        d.T = String(author)
    return d


def _add_annot(pdf: Pdf, page, annot: Dictionary) -> None:
    ref = pdf.make_indirect(annot)
    ref.P = page.obj
    if "/Annots" not in page.obj:
        page.obj.Annots = pdf.make_indirect(Array())
    page.obj.Annots.append(ref)


def _form_xobject(pdf: Pdf, rect: list[float], ops: bytes, resources: Dictionary | None = None) -> Stream:
    s = Stream(pdf, ops)
    s.Type, s.Subtype = Name.XObject, Name.Form
    s.BBox = Array(rect)
    s.Resources = resources if resources is not None else Dictionary()
    return s


# ---------------------------------------------------------------------------------------------- the editor
class Draft:
    """A working copy. `apply` mutates the copy on disk and the page records; the original is never opened for write."""

    def __init__(self, path: Path, pages: list[PageRecord]):
        self.path = path
        self.pages = pages

    @classmethod
    def start(cls, original: Path, path: Path) -> "Draft":
        path.write_bytes(original.read_bytes())
        with Pdf.open(original) as pdf:
            n = len(pdf.pages)
        return cls(path, [PageRecord(i) for i in range(n)])

    def apply(self, op: dict[str, Any], allowed: list[str], author: str, merge_source: Path | None = None) -> str:
        kind = op.get("op")
        if kind not in ALL_OPERATIONS or kind == "split":
            raise EditError("invalid_operation", "Operación no válida.")
        if kind not in allowed:
            raise EditError("operation_not_allowed", "Esta operación no está disponible para este documento.")
        with Pdf.open(self.path) as pdf:
            summary = getattr(self, f"_op_{kind}")(pdf, op, author, merge_source)
            tmp = self.path.with_suffix(".tmp")
            save(pdf, tmp)
        tmp.replace(self.path)
        return summary

    # -- structural
    def _op_rotate(self, pdf: Pdf, op, author, _):
        angle = op.get("angle")
        if angle not in (90, 180, 270, -90):
            raise EditError("invalid_angle", "El giro debe ser de 90, 180 o 270 grados.")
        pages = op.get("pages") or []
        if not pages:
            raise EditError("invalid_page", "Indica las páginas a girar.")
        for p in pages:
            i = _check_page(len(pdf.pages), p)
            pdf.pages[i].rotate(angle % 360, relative=True)
            rec = self.pages[i]
            rec.rotation = (rec.rotation + angle) % 360
        return f"Giro de {angle % 360}° en las páginas {', '.join(map(str, pages))}"

    def _op_delete(self, pdf: Pdf, op, author, _):
        pages = sorted({_check_page(len(pdf.pages), p) for p in (op.get("pages") or [])}, reverse=True)
        if not pages:
            raise EditError("invalid_page", "Indica las páginas a eliminar.")
        if len(pages) >= len(pdf.pages):
            raise EditError("empty_document", "No se pueden eliminar todas las páginas.")
        for i in pages:
            del pdf.pages[i]
            del self.pages[i]
        return f"Eliminación de las páginas {', '.join(str(i + 1) for i in sorted(pages))}"

    def _op_reorder(self, pdf: Pdf, op, author, _):
        order = op.get("order")
        n = len(pdf.pages)
        if not isinstance(order, list) or sorted(order) != list(range(1, n + 1)):
            raise EditError("invalid_order", "El nuevo orden debe incluir cada página exactamente una vez.")
        if order == list(range(1, n + 1)):
            raise EditError("no_change", "El orden no ha cambiado.")
        _set_order(pdf, order)
        self.pages = [self.pages[i - 1] for i in order]
        return "Nuevo orden de páginas: " + ", ".join(map(str, order))

    def _op_insert_blank(self, pdf: Pdf, op, author, _):
        n = len(pdf.pages)
        at = op.get("at", n + 1)
        if not isinstance(at, int) or not 1 <= at <= n + 1:
            raise EditError("invalid_page", "Posición no válida.")
        ref = pdf.pages[min(at, n) - 1]
        x0, y0, x1, y1 = _box(ref)
        page = pdf.make_indirect(Dictionary(Type=Name.Page, MediaBox=Array([0, 0, x1 - x0, y1 - y0]),
                                            Resources=Dictionary(), Contents=Stream(pdf, b"")))
        pdf.pages.insert(at - 1, pikepdf.Page(page))
        self.pages.insert(at - 1, PageRecord(None, source="blank"))
        return f"Página en blanco insertada en la posición {at}"

    def _op_merge(self, pdf: Pdf, op, author, merge_source: Path | None):
        if merge_source is None:
            raise EditError("invalid_operation", "Falta el documento a combinar.")
        n = len(pdf.pages)
        at = op.get("at", n + 1)
        if not isinstance(at, int) or not 1 <= at <= n + 1:
            raise EditError("invalid_page", "Posición no válida.")
        try:
            other = Pdf.open(merge_source)
        except pikepdf.PdfError as exc:
            raise EditError("invalid_source", "El documento a combinar no se puede abrir.") from exc
        with other:
            if other.is_encrypted and not other.allow.extract:
                raise EditError("restricted", "El documento a combinar no permite extraer sus páginas.")
            m = len(other.pages)
            sel = op.get("pages") or list(range(1, m + 1))
            idx = [_check_page(m, p) for p in sel]
            if len(idx) + n > 2000:
                raise EditError("too_many_pages", "El resultado superaría el máximo de páginas.")
            # add_pages_from carries the form fields of the copied pages (renamed on collision) and their layers.
            pdf.add_pages_from(other, idx, forms="preserve", layers="preserve", outlines="ignore")
            m2 = len(idx)
            if at != n + 1:
                order = list(range(1, at)) + list(range(n + 1, n + m2 + 1)) + list(range(at, n + 1))
                _set_order(pdf, order)
            for k in range(m2):
                self.pages.insert(at - 1 + k, PageRecord(None, source="merge"))
        return f"Combinación de {len(idx)} páginas de otro documento en la posición {at}"

    # -- content additions (on top of the page, existing streams untouched)
    def _op_add_text(self, pdf: Pdf, op, author, _):
        i = _check_page(len(pdf.pages), op.get("page"))
        text = str(op.get("text", ""))
        if not text.strip() or len(text) > 2000:
            raise EditError("invalid_text", "El texto está vacío o es demasiado largo.")
        size = float(op.get("size", 12))
        if not 4 <= size <= 96:
            raise EditError("invalid_size", "El tamaño de letra debe estar entre 4 y 96 puntos.")
        x, y = float(op.get("x", 0)), float(op.get("y", 0))
        r, g, b = _color(op.get("color"), (0, 0, 0))
        page = pdf.pages[i]
        x0, y0, x1, y1 = _box(page)
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            raise EditError("invalid_rect", "La posición está fuera de la página.")
        width = float(op.get("width") or (x1 - x - 10))
        lines = _wrap(text, size, max(width, size * 2))
        font = page.add_resource(_helvetica(pdf), Name.Font, prefix="CDIPF")
        lead = size * 1.2
        body = [b"BT", f"{font} {size:.2f} Tf {r:.3f} {g:.3f} {b:.3f} rg {lead:.2f} TL".encode(), f"{x:.2f} {y:.2f} Td".encode()]
        for k, line in enumerate(lines):
            body.append((b"" if k == 0 else b"T* ") + _pdf_str(_winansi(line)) + b" Tj")
        body.append(b"ET\n")
        _append_content(pdf, page, b"\n".join(body))
        w = max(len(line) for line in lines) * size * 0.6
        self.pages[i].zones.append([x - 2, y - lead * (len(lines) - 1) - size * 0.3 - 2, x + w + 2, y + size + 2])
        return f"Texto añadido en la página {i + 1}"

    def _op_add_image(self, pdf: Pdf, op, author, _):
        from PIL import Image  # imported lazily: only the editor needs Pillow
        i = _check_page(len(pdf.pages), op.get("page"))
        rect = _rect(op.get("rect"))
        data = op.get("image_bytes")
        if not isinstance(data, (bytes, bytearray)) or not data:
            raise EditError("invalid_image", "Imagen no válida.")
        try:
            img = Image.open(io.BytesIO(data))
            img.load()
        except Exception as exc:
            raise EditError("invalid_image", "La imagen no se puede leer (formatos admitidos: PNG y JPEG).") from exc
        if img.format not in ("PNG", "JPEG") or img.width * img.height > 25_000_000:
            raise EditError("invalid_image", "Formato o tamaño de imagen no admitido (PNG o JPEG, máx. 25 Mpx).")
        smask = None
        if img.format == "JPEG" and img.mode in ("RGB", "L"):
            stream = Stream(pdf, bytes(data))
            stream.Filter = Name.DCTDecode
            cs = Name.DeviceRGB if img.mode == "RGB" else Name.DeviceGray
        else:
            rgba = img.convert("RGBA")
            rgb = rgba.convert("RGB")
            stream = Stream(pdf, zlib.compress(rgb.tobytes(), 6))
            stream.Filter = Name.FlateDecode
            cs = Name.DeviceRGB
            alpha = rgba.getchannel("A")
            if alpha.getextrema() != (255, 255):
                smask = Stream(pdf, zlib.compress(alpha.tobytes(), 6))
                smask.Type, smask.Subtype, smask.Width, smask.Height = Name.XObject, Name.Image, img.width, img.height
                smask.ColorSpace, smask.BitsPerComponent, smask.Filter = Name.DeviceGray, 8, Name.FlateDecode
        stream.Type, stream.Subtype, stream.Width, stream.Height = Name.XObject, Name.Image, img.width, img.height
        stream.ColorSpace, stream.BitsPerComponent = cs, 8
        if smask is not None:
            stream.SMask = smask
        page = pdf.pages[i]
        name = page.add_resource(pdf.make_indirect(stream), Name.XObject, prefix="CDIPI")
        x0, y0, x1, y1 = rect
        _append_content(pdf, page, f"q {x1 - x0:.3f} 0 0 {y1 - y0:.3f} {x0:.3f} {y0:.3f} cm {name} Do Q\n".encode())
        self.pages[i].zones.append([x0 - 2, y0 - 2, x1 + 2, y1 + 2])
        return f"Imagen añadida en la página {i + 1}"

    # -- annotations (the page content is not touched)
    def _op_highlight(self, pdf: Pdf, op, author, _):
        i = _check_page(len(pdf.pages), op.get("page"))
        rects = [_rect(r) for r in (op.get("rects") or [])][:200]
        if not rects:
            raise EditError("invalid_rect", "Selecciona el texto a resaltar.")
        r, g, b = _color(op.get("color"), (1.0, 0.92, 0.23))
        bbox = [min(q[0] for q in rects), min(q[1] for q in rects), max(q[2] for q in rects), max(q[3] for q in rects)]
        quads: list[float] = []
        for x0, y0, x1, y1 in rects:
            quads += [x0, y1, x1, y1, x0, y0, x1, y0]
        gs = Dictionary(GS0=Dictionary(Type=Name.ExtGState, BM=Name.Multiply, CA=1, ca=0.45))
        ops = b"/GS0 gs " + f"{r:.3f} {g:.3f} {b:.3f} rg ".encode() + \
            b" ".join(f"{x0:.2f} {y0:.2f} {x1 - x0:.2f} {y1 - y0:.2f} re".encode() for x0, y0, x1, y1 in rects) + b" f\n"
        ap = _form_xobject(pdf, bbox, ops, Dictionary(ExtGState=gs))
        a = _annot_base(pdf, Name.Highlight, bbox, str(op.get("comment", ""))[:2000], author, (r, g, b))
        a.QuadPoints = Array(quads)
        a.AP = Dictionary(N=pdf.make_indirect(ap))
        _add_annot(pdf, pdf.pages[i], a)
        self.pages[i].zones.append([bbox[0] - 2, bbox[1] - 2, bbox[2] + 2, bbox[3] + 2])
        return f"Resaltado en la página {i + 1}"

    def _op_note(self, pdf: Pdf, op, author, _):
        i = _check_page(len(pdf.pages), op.get("page"))
        text = str(op.get("text", "")).strip()
        if not text or len(text) > 4000:
            raise EditError("invalid_text", "El comentario está vacío o es demasiado largo.")
        x, y = float(op.get("x", 0)), float(op.get("y", 0))
        rect = [x, y - 20, x + 20, y]
        ops = b"1 0.85 0.2 rg 0.45 0.35 0 RG 1 w 0.5 0.5 19 19 re B 0.45 0.35 0 RG 4 14 m 16 14 l 4 10 m 16 10 l 4 6 m 12 6 l S\n"
        ap = _form_xobject(pdf, [0, 0, 20, 20], ops)
        a = _annot_base(pdf, Name.Text, rect, text, author, (1, 0.85, 0.2))
        a.Name, a.Open = Name.Comment, False
        a.AP = Dictionary(N=pdf.make_indirect(ap))
        _add_annot(pdf, pdf.pages[i], a)
        self.pages[i].zones.append([x - 2, y - 22, x + 22, y + 2])
        return f"Comentario en la página {i + 1}"

    def _op_freetext(self, pdf: Pdf, op, author, _):
        i = _check_page(len(pdf.pages), op.get("page"))
        text = str(op.get("text", "")).strip()
        if not text or len(text) > 2000:
            raise EditError("invalid_text", "El texto está vacío o es demasiado largo.")
        rect = _rect(op.get("rect"))
        size = float(op.get("size", 10))
        if not 4 <= size <= 48:
            raise EditError("invalid_size", "El tamaño de letra debe estar entre 4 y 48 puntos.")
        x0, y0, x1, y1 = rect
        w, h = x1 - x0, y1 - y0
        if w < 20 or h < size + 4:
            raise EditError("invalid_rect", "El recuadro es demasiado pequeño para el texto.")
        lines = _wrap(text, size, w - 6)
        body = [b"1 1 0.88 rg 0.6 0.5 0.1 RG 0.75 w", f"0.5 0.5 {w - 1:.2f} {h - 1:.2f} re B".encode(), b"BT",
                f"/Helv {size:.2f} Tf 0 0 0 rg {size * 1.2:.2f} TL 3 {h - size - 2:.2f} Td".encode()]
        for k, line in enumerate(lines):
            if (k + 1) * size * 1.2 > h:
                break
            body.append((b"" if k == 0 else b"T* ") + _pdf_str(_winansi(line)) + b" Tj")
        body.append(b"ET\n")
        ap = _form_xobject(pdf, [0, 0, w, h], b"\n".join(body), Dictionary(Font=Dictionary(Helv=_helvetica(pdf))))
        ap.Matrix = Array([1, 0, 0, 1, 0, 0])
        a = _annot_base(pdf, Name.FreeText, rect, text, author, (0.6, 0.5, 0.1))
        a.DA = String(f"/Helv {size:.0f} Tf 0 g")
        a.AP = Dictionary(N=pdf.make_indirect(ap))
        _add_annot(pdf, pdf.pages[i], a)
        self.pages[i].zones.append([x0 - 2, y0 - 2, x1 + 2, y1 + 2])
        return f"Cuadro de texto en la página {i + 1}"

    # -- selective text replacement (only when it is safe)
    def _op_replace_text(self, pdf: Pdf, op, author, _):
        i = _check_page(len(pdf.pages), op.get("page"))
        search, repl = str(op.get("search", "")), str(op.get("replacement", ""))
        if not search or len(search) > 500 or len(repl) > 500 or "\n" in search or "\n" in repl:
            raise EditError("invalid_text", "Indica el texto a sustituir (una sola línea, máximo 500 caracteres).")
        if search == repl:
            raise EditError("no_change", "El texto nuevo es igual al actual.")
        boxes = locate_text(self.path, i, search)
        if not boxes:
            raise EditError("text_not_found", "No se ha encontrado ese texto en la página.")
        count = replace_in_streams(pdf, pdf.pages[i], search, repl)
        if count == 0:
            raise EditError("replace_not_viable", NOT_VIABLE)
        x0p, y0p, x1p, y1p = _box(pdf.pages[i])
        for (bx0, by0, bx1, by1) in boxes[:count]:
            # The rest of the line may shift: the allowed zone runs to the right margin of that line.
            self.pages[i].zones.append([bx0 - 2, by0 - 3, x1p, by1 + 3])
        return f"Sustitución de texto en la página {i + 1} ({count})"


NOT_VIABLE = ("No es posible sustituir ese texto conservando la fidelidad del documento (fuente incrustada parcialmente, "
              "codificación compuesta o texto fragmentado). Puedes añadir un cuadro de texto o un comentario en su lugar.")


def _set_order(pdf: Pdf, order: list[int]) -> None:
    """Flatten the page tree with a new order (1-based). Only /Kids, /Count and /Parent change; page objects are kept
    and inheritable attributes are made explicit first, so nothing is lost."""
    originals = [pdf.pages[i - 1].obj for i in order]
    for o in originals:
        for k in ("/Resources", "/MediaBox", "/CropBox", "/Rotate"):
            if k not in o:
                v = _inherited(o, k)
                if v is not None:
                    o[k] = v
    root_pages = pdf.Root.Pages
    for o in originals:
        o.Parent = root_pages
    root_pages.Kids = Array(originals)
    root_pages.Count = len(originals)


def _inherited(obj, key):
    node = obj
    for _ in range(64):
        parent = node.get("/Parent")
        if parent is None:
            return None
        if key in parent:
            return parent[key]
        node = parent
    return None


def locate_text(path: Path, page_index: int, text: str) -> list[tuple[float, float, float, float]]:
    """Bounding boxes (PDF user space) of every occurrence of `text` on a page, through pdfium's text layer."""
    import pypdfium2 as pdfium
    out: list[tuple[float, float, float, float]] = []
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(str(path))
        try:
            page = doc[page_index]
            tp = page.get_textpage()
            searcher = tp.search(text, match_case=True)
            while len(out) < 50:
                occ = searcher.get_next()
                if not occ:
                    break
                idx, cnt = occ
                boxes = [tp.get_charbox(k) for k in range(idx, idx + cnt)]
                out.append((min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)))
            tp.close()
            page.close()
        finally:
            doc.close()
    return out


_SIMPLE = {Name.Type1, Name.TrueType, Name.MMType1}
_ASCII_SAFE = re.compile(r"^[A-Za-z0-9 .,;:()\-/%]*$")


def _font_codec(font) -> str | None:
    """'cp1252' when the font's byte->glyph mapping is WinAnsi-compatible, 'ascii' when only plain ASCII is safe,
    None when replacing text in this font cannot be done faithfully."""
    if font.get("/Subtype") not in _SIMPLE:
        return None
    desc = font.get("/FontDescriptor")
    if desc is not None and int(desc.get("/Flags", 32)) & 4:  # symbolic font: no standard encoding
        return None
    enc = font.get("/Encoding")
    if enc == Name.WinAnsiEncoding:
        return "cp1252"
    if enc is None or enc == Name.StandardEncoding:
        return "ascii"
    return None  # /Differences, MacRoman, custom encodings: refuse


def replace_in_streams(pdf: Pdf, page, search: str, repl: str) -> int:
    """Rewrite only the text-showing operators that contain `search` as a single string in a simple font, and only
    the content stream that holds them. Returns the number of replacements (0 = not viable, nothing changed)."""
    fonts = dict(_page_fonts(page))
    contents = page.obj.get("/Contents")
    streams = list(contents) if isinstance(contents, Array) else ([contents] if contents is not None else [])
    plans = []
    font_name = None
    for s in streams:
        try:
            ops = pikepdf.parse_content_stream(s)
        except pikepdf.PdfError:
            return 0
        changed = False
        used: dict[str, set[str]] = {}
        new_ops = []
        for operands, operator in ops:
            opname = str(operator)
            if opname == "Tf" and operands:
                font_name = str(operands[0])
            if opname in ("Tj", "'", '"', "TJ") and font_name in fonts:
                codec = _font_codec(fonts[font_name])
                items = list(operands[-1]) if opname == "TJ" else [operands[-1]]
                for k, item in enumerate(items):
                    if not isinstance(item, String):
                        continue
                    raw = bytes(item)
                    if codec:
                        used.setdefault(font_name, set()).update(raw.decode(codec, "ignore"))
                    if codec is None:
                        continue
                    try:
                        sb, rb = search.encode(codec), repl.encode(codec)
                    except UnicodeEncodeError:
                        continue
                    if codec == "ascii" and not (_ASCII_SAFE.match(search) and _ASCII_SAFE.match(repl)):
                        continue
                    if sb in raw:
                        plans.append((font_name, repl))
                        items[k] = String(raw.replace(sb, rb))
                        changed = True
                if changed:
                    if opname == "TJ":
                        operands = list(operands[:-1]) + [Array(items)]
                    else:
                        operands = list(operands[:-1]) + [items[0]]
            new_ops.append((operands, operator))
        if changed:
            # Subset fonts only contain the glyphs that were used: every new character must already be drawn with
            # that font on this page, otherwise the replacement would render as missing glyphs.
            for fname, text in plans:
                f = fonts[fname]
                base = str(f.get("/BaseFont", ""))
                if re.match(r"^/[A-Z]{6}\+", base) and not set(text) - {" "} <= used.get(fname, set()) | {" "}:
                    return 0
            s.write(pikepdf.unparse_content_stream(new_ops))
    return len(plans)


def save(pdf: Pdf, out: Path) -> None:
    """QPDF write that keeps every object; object streams, PDF/A markers and stream encodings are preserved."""
    pdf.save(out, object_stream_mode=pikepdf.ObjectStreamMode.preserve, preserve_pdfa=True,
             compress_streams=True, stream_decode_level=pikepdf.StreamDecodeLevel.none, fix_metadata_version=False)


def extract_pages(source: Path, ranges: list[tuple[int, int]], out_dir: Path) -> list[tuple[Path, list[PageRecord]]]:
    """Split: one new PDF per range, copying the page objects (fonts and images included) and the metadata."""
    out: list[tuple[Path, list[PageRecord]]] = []
    with Pdf.open(source) as src:
        n = len(src.pages)
        for k, (a, b) in enumerate(ranges):
            if not (1 <= a <= b <= n):
                raise EditError("invalid_range", f"Rango de páginas no válido: {a}-{b}.")
            dst = Pdf.new()
            dst.add_pages_from(src, range(a - 1, b), forms="preserve", layers="preserve", outlines="ignore")
            if src.docinfo is not None:
                dst.docinfo = dst.copy_foreign(src.docinfo)
            if "/Metadata" in src.Root:
                dst.Root.Metadata = dst.copy_foreign(src.Root.Metadata)
            if "/OutputIntents" in src.Root:
                dst.Root.OutputIntents = dst.copy_foreign(src.Root.OutputIntents)
            p = out_dir / f"part-{k + 1}.pdf"
            dst.save(p, min_version=src.pdf_version, preserve_pdfa=True)
            dst.close()
            out.append((p, [PageRecord(i) for i in range(a - 1, b)]))
    return out
