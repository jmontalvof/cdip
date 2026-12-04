"""Laboratory PDF corpus for M04 tests, generated here with reportlab (test-only dependency, BSD) and Pillow.
Every document is synthetic: no real or third-party content.

- text_pdf: 3 pages, headings, Spanish paragraphs, embedded TrueType font (Vera), Info metadata and XMP packet.
- table_pdf: a ruled table that pdfplumber must recover cell by cell.
- image_pdf: text plus an embedded raster image.
- scanned_pdf: a page that is ONLY an image of printed text (requires OCR).
- form_pdf: an AcroForm with a text field.
"""

from __future__ import annotations

import io
import os

import reportlab
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

VERA = os.path.join(os.path.dirname(reportlab.__file__), "fonts", "Vera.ttf")
VERA_BD = os.path.join(os.path.dirname(reportlab.__file__), "fonts", "VeraBd.ttf")
pdfmetrics.registerFont(TTFont("Vera", VERA))
pdfmetrics.registerFont(TTFont("VeraBd", VERA_BD))
BODY = ParagraphStyle("body", fontName="Vera", fontSize=10.5, leading=14)
H1 = ParagraphStyle("h1", fontName="VeraBd", fontSize=18, leading=22, spaceAfter=8)
H2 = ParagraphStyle("h2", fontName="VeraBd", fontSize=14, leading=18, spaceAfter=6)

SECTIONS = [
    ("Política de conservación documental", [
        "La organización conserva los contratos firmados durante un periodo mínimo de diez años desde su finalización.",
        "Los expedientes de personal se conservan durante seis años tras la baja del empleado, salvo obligación legal distinta.",
    ]),
    ("Procedimiento de destrucción segura", [
        "La destrucción de soportes en papel se realiza mediante trituradora de corte cruzado de nivel P-4 o superior.",
        "Los soportes digitales se borran con sobrescritura verificada y se registra un certificado de destrucción.",
    ]),
    ("Responsabilidades", [
        "El responsable de archivo supervisa el inventario anual y comunica cualquier incidencia al comité de seguridad.",
        "Cada departamento designa un coordinador documental encargado de aplicar esta política en su ámbito.",
    ]),
]
XMP = """<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title><rdf:Alt><rdf:li xml:lang="x-default">Política de conservación</rdf:li></rdf:Alt></dc:title></rdf:Description>
</rdf:RDF></x:xmpmeta><?xpacket end="w"?>""".encode("utf-8")


def _bytes(build) -> bytes:
    buf = io.BytesIO()
    build(buf)
    return buf.getvalue()


def add_xmp(data: bytes) -> bytes:
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    stream = DecodedStreamObject()
    stream.set_data(XMP)
    stream.update({NameObject("/Type"): NameObject("/Metadata"), NameObject("/Subtype"): NameObject("/XML")})
    w._root_object[NameObject("/Metadata")] = w._add_object(stream)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def text_pdf(marker: str = "") -> bytes:
    def build(buf):
        doc = SimpleDocTemplate(buf, pagesize=A4, title="Política de conservación documental", author="Laboratorio CDIP",
                                subject="Documento de prueba")
        story = [Paragraph("Manual de gestión documental" + (f" {marker}" if marker else ""), H1)]
        for page, (title, paras) in enumerate(SECTIONS):
            story.append(Paragraph(title, H2))
            for p in paras:
                story += [Paragraph(p + " " + p, BODY), Spacer(1, 8)]
            if page < len(SECTIONS) - 1:
                from reportlab.platypus import PageBreak
                story.append(PageBreak())
        doc.build(story)
    return add_xmp(_bytes(build))


def table_pdf() -> bytes:
    def build(buf):
        doc = SimpleDocTemplate(buf, pagesize=A4, title="Tabla de plazos")
        data = [["Tipo de documento", "Plazo", "Responsable"], ["Contratos", "10 años", "Asesoría jurídica"],
                ["Facturas", "6 años", "Administración"], ["Nóminas", "4 años", "Recursos humanos"]]
        t = Table(data, colWidths=[200, 100, 150])
        t.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "Vera"), ("GRID", (0, 0), (-1, -1), 0.8, colors.black)]))
        doc.build([Paragraph("Plazos de conservación", H1), t])
    return _bytes(build)


def _text_image(lines: list[str], size=(1654, 1100)) -> Image.Image:
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(VERA, 42)
    y = 80
    for line in lines:
        draw.text((90, y), line, fill="black", font=font)
        y += 70
    return img


def image_pdf() -> bytes:
    def build(buf):
        c = canvas.Canvas(buf, pagesize=A4)
        c.setFont("Vera", 12)
        c.drawString(72, 780, "Informe con figura adjunta sobre el archivo central.")
        img = Image.new("RGB", (400, 200), (30, 90, 160))
        b = io.BytesIO(); img.save(b, "PNG"); b.seek(0)
        from reportlab.lib.utils import ImageReader
        c.drawImage(ImageReader(b), 72, 500, width=300, height=150)
        c.showPage(); c.save()
    return _bytes(build)


SCANNED_LINES = ["ACTA DE LA REUNION DEL COMITE", "El comite aprueba el presupuesto anual",
                 "de mantenimiento del archivo central.", "Importe aprobado: 48.500 euros."]


def scanned_pdf() -> bytes:
    def build(buf):
        c = canvas.Canvas(buf, pagesize=A4)
        from reportlab.lib.utils import ImageReader
        b = io.BytesIO(); _text_image(SCANNED_LINES).save(b, "PNG"); b.seek(0)
        c.drawImage(ImageReader(b), 0, 300, width=A4[0], height=A4[0] * 1100 / 1654)
        c.showPage(); c.save()
    return _bytes(build)


def form_pdf() -> bytes:
    def build(buf):
        c = canvas.Canvas(buf, pagesize=A4)
        c.setFont("Vera", 12)
        c.drawString(72, 760, "Solicitud de acceso al archivo")
        c.acroForm.textfield(name="solicitante", tooltip="Nombre", x=72, y=700, width=300, height=20)
        c.showPage(); c.save()
    return _bytes(build)
