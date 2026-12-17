"""Sample files of the ten accepted formats, produced by the usual authoring libraries (run in an ephemeral container
by scripts/formats_test.sh; these libraries are NOT dependencies of the platform). Each contains one marker word."""

import json
import sys
from pathlib import Path

import docx
import openpyxl
import pptx
import xlwt
from reportlab.pdfgen import canvas

out = Path(sys.argv[1])
c = canvas.Canvas(str(out / "muestra.pdf"))
c.drawString(72, 780, "Documento de laboratorio con la palabra clave ALFA uno y texto suficiente")
c.save()
wb = openpyxl.Workbook()
wb.active.append(["concepto", "importe"])
wb.active.append(["BRAVO", 10.5])
wb.active.append(["otro", 2])
wb.save(out / "muestra.xlsx")
book = xlwt.Workbook()
sheet = book.add_sheet("Datos")
for r, row in enumerate([["concepto", "importe"], ["CHARLIE", 10.5], ["otro", 2]]):
    for col, value in enumerate(row):
        sheet.write(r, col, value)
book.save(str(out / "muestra.xls"))
d = docx.Document()
d.add_heading("Capitulo", 1)
d.add_paragraph("La palabra clave es DELTA.")
d.save(out / "muestra.docx")
p = pptx.Presentation()
slide = p.slides.add_slide(p.slide_layouts[1])
slide.shapes.title.text = "Resumen"
slide.placeholders[1].text = "La palabra clave es ECHO."
p.save(out / "muestra.pptx")
(out / "muestra.csv").write_text("concepto;importe\nFOXTROT;10,5\notro;2\n", encoding="utf-8")
(out / "muestra.txt").write_text("La palabra clave es GOLF.\n", encoding="utf-8")
(out / "muestra.md").write_text("# Titulo\n\nLa palabra clave es HOTEL.\n", encoding="utf-8")
(out / "muestra.json").write_text(json.dumps([{"concepto": "INDIA", "importe": 10.5}, {"concepto": "otro", "importe": 2}]))
(out / "muestra.xml").write_text("<r><m><concepto>JULIETT</concepto><importe>10.5</importe></m><m><concepto>otro</concepto>"
                                 "<importe>2</importe></m></r>")
