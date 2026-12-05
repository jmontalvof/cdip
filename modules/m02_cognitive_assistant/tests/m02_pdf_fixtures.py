"""Rich test PDFs built with reportlab (test-only dependency): standard and Times fonts, vectors, an outline, a link,
a form field and document metadata. Signed and restricted variants are derived with pikepdf."""

from __future__ import annotations

import io
from pathlib import Path

import pikepdf
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas


def rich_pdf(path: Path, pages: int = 4, title: str = "Informe de prueba") -> Path:
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setTitle(title)
    c.setAuthor("CDIP pruebas")
    c.setSubject("Fidelidad")
    for i in range(1, pages + 1):
        c.setFont("Helvetica", 14)
        c.drawString(72, 760, f"Pagina {i}: Los contratos se conservan diez anos.")
        c.setFont("Times-Roman", 11)
        c.drawString(72, 700, "Segundo parrafo con plazo de entrega de 30 dias.")
        c.setStrokeColorRGB(0.2, 0.3, 0.8)
        c.rect(72, 400, 200, 100, stroke=1, fill=0)
        c.line(72, 380, 500, 380)
        c.bookmarkPage(f"p{i}")
        c.addOutlineEntry(f"Capitulo {i}", f"p{i}", level=0)
        if i == 1:
            c.linkURL("https://example.org", (72, 600, 200, 620))
            c.drawString(72, 605, "enlace")
            c.acroForm.textfield(name="nombre", x=300, y=600, width=150, height=20)
        c.showPage()
    c.save()
    return path


def signed_pdf(src: Path, dst: Path) -> Path:
    """Structurally signed (a /Sig field with a value): enough for the editor to refuse every change."""
    with pikepdf.Pdf.open(src) as pdf:
        sig = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.Sig, Filter=pikepdf.Name("/Adobe.PPKLite"),
                                                   Contents=pikepdf.String(b"\x00" * 16)))
        field = pdf.make_indirect(pikepdf.Dictionary(FT=pikepdf.Name.Sig, T=pikepdf.String("firma"), V=sig,
                                                     Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Widget,
                                                     Rect=pikepdf.Array([0, 0, 0, 0]), P=pdf.pages[0].obj))
        pdf.Root.AcroForm.Fields.append(field)
        pdf.Root.AcroForm.SigFlags = 3
        pdf.save(dst)
    return dst


def restricted_pdf(src: Path, dst: Path) -> Path:
    """Encrypted with an owner password: may be opened, but modification and assembly are not permitted."""
    with pikepdf.Pdf.open(src) as pdf:
        pdf.save(dst, encryption=pikepdf.Encryption(owner="propietario-secreto", user="", R=6,
                                                     allow=pikepdf.Permissions(modify_other=False, modify_assembly=False,
                                                                               modify_annotation=True, extract=True)))
    return dst


def png_bytes() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGBA", (60, 40), (255, 0, 0, 128)).save(buf, "PNG")
    return buf.getvalue()
