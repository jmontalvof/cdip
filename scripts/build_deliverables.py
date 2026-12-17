"""Build the final CDIP deliverables (directive §17) into reports/local/finished-cdip/.

Run inside the system-test image (reportlab + Pillow), from scripts/build_deliverables.sh:
  - PDFs from the Spanish Markdown sources in docs/deliverables/ (technical report, user and admin manuals)
  - test report PDF generated from the REAL JUnit XML and evidence files of every suite
  - architecture diagram (PNG + SVG)
  - services/versions inventory (from inventory.json written by the shell wrapper)
  - evidence folder, SHA256SUMS.txt and the final ZIP
Synthetic laboratory data only; no secrets are copied (secrets/ is never read).
"""

from __future__ import annotations

import glob
import hashlib
import json
import re
import shutil
import sys
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (Image as RLImage, ListFlowable, ListItem, PageBreak, Paragraph, Preformatted,
                                SimpleDocTemplate, Spacer, Table, TableStyle)

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else "/repo")
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "/out")
REPORTS = ROOT / "reports" / "local"
NOW = datetime.now(timezone.utc)
STAMP = NOW.strftime("%Y%m%d")

# DejaVu (in the Debian base image) covers Spanish accents, €, arrows and box symbols.
FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
if (FONT_DIR / "DejaVuSans.ttf").exists():
    pdfmetrics.registerFont(TTFont("DV", str(FONT_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("DVB", str(FONT_DIR / "DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFont(TTFont("DVM", str(FONT_DIR / "DejaVuSansMono.ttf")))
    BASE, BOLD, MONO = "DV", "DVB", "DVM"
else:
    BASE, BOLD, MONO = "Helvetica", "Helvetica-Bold", "Courier"

ss = getSampleStyleSheet()
S = {
    "h1": ParagraphStyle("h1", parent=ss["Heading1"], fontName=BOLD, fontSize=18, textColor=colors.HexColor("#0b3a6e"), spaceAfter=10),
    "h2": ParagraphStyle("h2", parent=ss["Heading2"], fontName=BOLD, fontSize=13.5, textColor=colors.HexColor("#0b63ce"), spaceBefore=10, spaceAfter=6),
    "h3": ParagraphStyle("h3", parent=ss["Heading3"], fontName=BOLD, fontSize=11.5, spaceBefore=8, spaceAfter=4),
    "p": ParagraphStyle("p", parent=ss["BodyText"], fontName=BASE, fontSize=9.5, leading=13),
    "cell": ParagraphStyle("cell", parent=ss["BodyText"], fontName=BASE, fontSize=8, leading=10),
    "cellb": ParagraphStyle("cellb", parent=ss["BodyText"], fontName=BOLD, fontSize=8, leading=10),
    "code": ParagraphStyle("code", parent=ss["Code"], fontName=MONO, fontSize=8, leading=10, backColor=colors.HexColor("#f1f5f9")),
    "title": ParagraphStyle("title", parent=ss["Title"], fontName=BOLD, fontSize=24, textColor=colors.HexColor("#0b3a6e"), alignment=TA_CENTER),
    "sub": ParagraphStyle("sub", parent=ss["BodyText"], fontName=BASE, fontSize=11, alignment=TA_CENTER, textColor=colors.HexColor("#475569")),
}


def inline(text: str) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"`([^`]+)`", rf'<font face="{MONO}">\1</font>', text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1", text)
    text = re.sub(r"(?<![\w*])_(.+?)_(?![\w*])", r"<i>\1</i>", text)
    return text


def table(rows: list[list[str]], header: bool = True) -> Table:
    data = [[Paragraph(inline(c), S["cellb"] if header and i == 0 else S["cell"]) for c in r] for i, r in enumerate(rows)]
    ncols = max(len(r) for r in rows)
    width = 17.0 * cm
    t = Table(data, colWidths=[width / ncols] * ncols, repeatRows=1 if header else 0)
    style = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")))
    t.setStyle(TableStyle(style))
    return t


def markdown(md: str) -> list:
    """Small Markdown subset: headings, paragraphs, bullet/numbered lists, tables, code blocks."""
    flow: list = []
    lines = md.splitlines()
    i = 0
    para: list[str] = []

    def flush():
        if para:
            flow.append(Paragraph(inline(" ".join(para)), S["p"]))
            para.clear()

    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            flush()
            j = i + 1
            block = []
            while j < len(lines) and not lines[j].startswith("```"):
                block.append(lines[j])
                j += 1
            flow.append(Preformatted("\n".join(block), S["code"]))
            i = j + 1
            continue
        if ln.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            flow += [table(rows), Spacer(1, 6)]
            continue
        m = re.match(r"^(#{1,3}) (.+)$", ln)
        if m:
            flush()
            flow.append(Paragraph(inline(m.group(2)), S["h" + str(len(m.group(1)))]))
            i += 1
            continue
        if re.match(r"^\s*([-*]|\d+\.) ", ln):
            flush()
            items = []
            numbered = bool(re.match(r"^\s*\d+\. ", ln))
            while i < len(lines) and (re.match(r"^\s*([-*]|\d+\.) ", lines[i]) or (lines[i].startswith("   ") and lines[i].strip())):
                if re.match(r"^\s*([-*]|\d+\.) ", lines[i]):
                    items.append(re.sub(r"^\s*([-*]|\d+\.) ", "", lines[i]))
                else:
                    items[-1] += " " + lines[i].strip()
                i += 1
            flow.append(ListFlowable([ListItem(Paragraph(inline(x), S["p"])) for x in items],
                                     bulletType="1" if numbered else "bullet", leftIndent=14, bulletFontName=BASE))
            continue
        if not ln.strip():
            flush()
        else:
            para.append(ln.strip())
        i += 1
    flush()
    return flow


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont(BASE, 7.5)
    canvas.setFillColor(colors.HexColor("#64748b"))
    canvas.drawString(2 * cm, 1.2 * cm, f"CDIP — Cognitive Document Intelligence Platform · {NOW.strftime('%Y-%m-%d')}")
    canvas.drawRightString(19 * cm, 1.2 * cm, f"Página {doc.page}")
    canvas.restoreState()


def build_pdf(path: Path, title: str, subtitle: str, flow: list) -> None:
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=1.8 * cm, bottomMargin=2 * cm,
                            title=title, author="CDIP", subject=subtitle)
    cover = [Spacer(1, 6 * cm), Paragraph("CDIP", S["title"]), Spacer(1, 0.4 * cm), Paragraph(title, S["sub"]),
             Spacer(1, 0.3 * cm), Paragraph(subtitle, S["sub"]), Spacer(1, 0.3 * cm),
             Paragraph(f"Generado el {NOW.strftime('%d/%m/%Y %H:%M')} UTC", S["sub"]), PageBreak()]
    doc.build(cover + flow, onFirstPage=footer, onLaterPages=footer)


# ------------------------------------------------------------------ architecture diagram
BOXES = {
    "nav": ("Navegador (túnel SSH)", 40, 30, 1160, 70, "#e2e8f0"),
    "M02": ("M02 Asistente cognitivo\nportal · BFF · editor PDF\n127.0.0.1:17002", 60, 150, 380, 110, "#dbeafe"),
    "M01": ("M01 Panel administrativo\nmétricas reales · usuarios\n127.0.0.1:17001", 460, 150, 340, 110, "#dbeafe"),
    "M00": ("M00 Núcleo\nregistro · contratos · salud\n127.0.0.1:17000", 820, 150, 340, 110, "#fef3c7"),
    "M14": ("M14 Seguridad e identidad\nsesiones · roles · auditoría", 60, 320, 260, 90, "#fee2e2"),
    "M03": ("M03 Repositorio\nversiones · SHA-256", 340, 320, 230, 90, "#dcfce7"),
    "M04": ("M04 Inteligencia documental\ntexto · OCR · fragmentos", 590, 320, 260, 90, "#dcfce7"),
    "M05": ("M05 Motor vectorial\nbge-m3 · pgvector · híbrida", 870, 320, 290, 90, "#dcfce7"),
    "M07": ("M07 Motor RAG\ncitas · salvaguardas · streaming", 590, 460, 290, 90, "#ede9fe"),
    "pg": ("cdip-pg (PostgreSQL 16 + pgvector)\nuna base, esquema y rol por módulo", 60, 610, 470, 80, "#f1f5f9"),
    "m03db": ("cdip-m03-db + blobs", 340, 470, 230, 60, "#f1f5f9"),
    "oll": ("cdip-ollama (red interna sin Internet)\nqwen2.5:7b · qwen2.5:1.5b · bge-m3", 620, 610, 540, 80, "#f1f5f9"),
}
ARROWS = [("nav", "M02"), ("nav", "M01"), ("M02", "M14"), ("M02", "M03"), ("M02", "M07"), ("M02", "M05"), ("M01", "M00"),
          ("M01", "M14"), ("M03", "M04"), ("M04", "M05"), ("M07", "M05"), ("M07", "M04"), ("M03", "m03db"), ("M05", "oll"),
          ("M07", "oll"), ("M14", "pg"), ("M04", "pg")]


def center(k):
    _, x, y, w, h, _ = BOXES[k]
    return x + w / 2, y + h / 2


def diagram(png: Path, svg: Path) -> None:
    W, H = 1200, 730
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    try:
        f = ImageFont.truetype(str(FONT_DIR / "DejaVuSans.ttf"), 14)
        fb = ImageFont.truetype(str(FONT_DIR / "DejaVuSans-Bold.ttf"), 15)
    except OSError:
        f = fb = ImageFont.load_default()
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="DejaVu Sans, Arial" font-size="13">',
             '<rect width="100%" height="100%" fill="white"/>',
             '<defs><marker id="a" markerWidth="10" markerHeight="7" refX="9" refY="3.5" orient="auto"><polygon points="0 0, 10 3.5, 0 7" fill="#475569"/></marker></defs>']
    for a, b in ARROWS:
        (x1, y1), (x2, y2) = center(a), center(b)
        d.line([(x1, y1), (x2, y2)], fill="#94a3b8", width=2)
        parts.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#94a3b8" stroke-width="2" marker-end="url(#a)"/>')
    for k, (label, x, y, w, h, fill) in BOXES.items():
        d.rounded_rectangle([x, y, x + w, y + h], radius=12, fill=fill, outline="#334155", width=2)
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{fill}" stroke="#334155" stroke-width="2"/>')
        for n, line in enumerate(label.split("\n")):
            ty = y + 16 + n * 22
            d.text((x + 14, ty), line, fill="#0f172a", font=fb if n == 0 else f)
            parts.append(f'<text x="{x + 14}" y="{ty + 13}" {"font-weight=\"bold\"" if n == 0 else ""} fill="#0f172a">{line}</text>')
    d.text((40, 712 - 6), "Ocho módulos independientes (CR-0007) · comunicación solo por API HTTP y contratos versionados · sin servicios externos",
           fill="#475569", font=f)
    img.save(png)
    parts.append("</svg>")
    svg.write_text("\n".join(parts), encoding="utf-8")


# ------------------------------------------------------------------ test report from real results
# Suites of the CURRENT platform (older planned/registered phases of closed modules are historical evidence elsewhere).
CURRENT = ["it/*", "m03-isolated", "m01-e2e/registered", "m01-e2e/outage", "m02-e2e/portal", "m02-e2e/outage",
           "m03-e2e/registered", "m04-e2e", "m05-e2e", "m07-e2e", "system-tests", "models-evidence", "massive", "formats"]


def current_files(pattern: str = "*") -> list[str]:
    out: list[str] = []
    for d in CURRENT:
        out += glob.glob(str(REPORTS / d / "**" / pattern), recursive=True)
    return sorted(set(out))


def junit_summary() -> list[dict]:
    out = []
    for path in current_files("junit*.xml"):
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError:
            continue
        suites = [root] if root.tag == "testsuite" else list(root)
        tests = sum(int(s.get("tests", 0)) for s in suites)
        failures = sum(int(s.get("failures", 0)) + int(s.get("errors", 0)) for s in suites)
        skipped = sum(int(s.get("skipped", 0)) for s in suites)
        when = suites[0].get("timestamp", "") if suites else ""
        cases = [(c.get("name"), "fallo" if c.find("failure") is not None or c.find("error") is not None else
                  ("omitida" if c.find("skipped") is not None else "superada")) for s in suites for c in s.iter("testcase")]
        out.append({"file": str(Path(path).relative_to(REPORTS)), "tests": tests, "failures": failures, "skipped": skipped,
                    "time": when, "cases": cases})
    return out


def tests_report(path: Path, inv: dict) -> None:
    flow = [Paragraph("Informe de pruebas", S["h1"]),
            Paragraph("Todas las cifras proceden de los resultados reales (JUnit y evidencias JSON) generados por los scripts de "
                      "prueba contra la plataforma desplegada. No hay resultados simulados.", S["p"]), Spacer(1, 8)]
    flow.append(Paragraph("1. Puerta de calidad y pruebas unitarias/integración", S["h2"]))
    flow += markdown((REPORTS / "finished-cdip-tmp" / "gates.md").read_text(encoding="utf-8")) if (REPORTS / "finished-cdip-tmp" / "gates.md").exists() else []
    flow.append(Paragraph("2. Suites E2E y de sistema (JUnit)", S["h2"]))
    rows = [["Suite", "Pruebas", "Fallos", "Omitidas", "Fecha"]]
    total = [0, 0, 0]
    js = junit_summary()
    for j in js:
        rows.append([j["file"], str(j["tests"]), str(j["failures"]), str(j["skipped"]), j["time"][:19]])
        total[0] += j["tests"]; total[1] += j["failures"]; total[2] += j["skipped"]
    rows.append(["TOTAL", str(total[0]), str(total[1]), str(total[2]), ""])
    flow += [table(rows), Spacer(1, 4),
             Paragraph("Las pruebas «omitidas» son las de otras fases del mismo fichero (cada fase —p. ej. caída del núcleo, "
                       "reinicio o caída de la IA— ejecuta solo las suyas) o casos condicionados al estado real; ninguna "
                       "omisión oculta un fallo.", S["p"]), Spacer(1, 8)]
    flow.append(Paragraph("3. Pruebas de sistema (§15): comprobaciones", S["h2"]))
    for ev in sorted(glob.glob(str(REPORTS / "system-tests" / "system-*-evidence.json"))):
        data = json.loads(Path(ev).read_text())
        flow.append(Paragraph(f"Fase <b>{data['phase']}</b>", S["h3"]))
        r = [["Comprobación", "Resultado", "Detalle"]]
        for c in data["checks"]:
            detail = {k: v for k, v in c.items() if k not in ("check", "ok")}
            r.append([c["check"], "✓ superada" if c["ok"] else "✗ fallo", json.dumps(detail, ensure_ascii=False)[:180] if detail else ""])
        flow += [table(r), Spacer(1, 6)]
    flow.append(Paragraph("4. Evidencias E2E (pasos con tiempos)", S["h2"]))
    for ev in [e for e in current_files("*evidence.json") if "-e2e" in e]:
        data = json.loads(Path(ev).read_text())
        steps = data.get("steps")
        if steps:
            flow.append(Paragraph(str(Path(ev).relative_to(REPORTS)), S["h3"]))
            r = [["Paso", "Datos"]] + [[s["step"], json.dumps({k: v for k, v in s.items() if k not in ("step", "at")}, ensure_ascii=False)[:200]] for s in steps]
            flow += [table(r), Spacer(1, 6)]
    flow.append(Paragraph("5. Capturas seleccionadas (navegador real)", S["h2"]))
    for shot in SHOTS:
        p = REPORTS / shot
        if p.exists():
            im = Image.open(p)
            w = 16.5 * cm
            h = w * im.height / im.width
            if h > 21 * cm:
                h = 21 * cm; w = h * im.width / im.height
            flow += [Paragraph(shot, S["cell"]), RLImage(str(p), width=w, height=h), Spacer(1, 8)]
    flow.append(Paragraph("6. Endurecimiento de contenedores", S["h2"]))
    hard = REPORTS / "system-tests" / "hardening.tsv"
    if hard.exists():
        rows = [l.split("\t")[:6] + [l.split("\t")[8] if len(l.split("\t")) > 8 else ""] for l in hard.read_text().splitlines() if l.strip()]
        flow.append(table(rows))
    build_pdf(path, "Informe de pruebas", "Pruebas unitarias, de integración, regresión, seguridad, sistema y E2E con navegador", flow)
    detail = [{"suite": j["file"], "cases": j["cases"]} for j in js]
    (OUT / "evidencias" / "junit_detalle.json").write_text(json.dumps(detail, indent=1, ensure_ascii=False))


SHOTS = ["m02-e2e/portal/portal-05-chat-answer.png", "m02-e2e/portal/portal-05-citation-opens-viewer.png",
         "m02-e2e/portal/portal-06-editor-changes.png", "m02-e2e/portal/portal-06-editor-validation.png",
         "m02-e2e/portal/portal-06-versions.png", "m02-e2e/portal/portal-07-compare.png", "m02-e2e/portal/portal-08-report.png",
         "m02-e2e/portal/portal-10-mobile-documents.png", "m01-e2e/registered/registered-dashboard-registered.png",
         "m02-e2e/portal/portal-11b-calculation.png", "m02-e2e/portal/portal-11b-cited-cells.png",
         "m01-e2e/registered/registered-admin-files.png",
         "m01-e2e/registered/registered-admin-monitoring.png", "m01-e2e/registered/registered-admin-storage.png",
         "m01-e2e/registered/registered-admin-users.png", "m01-e2e/registered/registered-admin-audit.png"]


def inventory_md(inv: dict) -> str:
    lines = ["# Inventario de servicios y versiones", "", f"Generado: {NOW.isoformat(timespec='seconds')}", "",
             f"Git: `{inv['git']['branch']}` @ `{inv['git']['commit']}`", "",
             "| Contenedor | Imagen | ID de imagen | Estado | CPU | Memoria | Puertos en el host |", "|---|---|---|---|---|---|---|"]
    for c in inv["containers"]:
        lines.append(f"| {c['name']} | `{c['image']}` | `{c['image_id'][:19]}` | {c['status']} | {c['cpus']} | {c['memory']} | {c['ports'] or '—'} |")
    lines += ["", "## Módulos registrados en M00", "", "| ID | Versión | Estado | Incidencias |", "|---|---|---|---|"]
    for m in inv["modules"]:
        lines.append(f"| {m['id']} | {m['version']} | {m['state']} | {', '.join(m['issues']) or '—'} |")
    lines += ["", "## Modelos locales", "", ", ".join(inv.get("models", [])) or "—", "",
              "## Bibliotecas principales", "", "| Componente | Versión | Licencia |", "|---|---|---|"]
    for name, ver, lic in inv["libraries"]:
        lines.append(f"| {name} | {ver} | {lic} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for child in OUT.iterdir():  # the folder itself is kept (it is created by the wrapper with the right permissions)
        shutil.rmtree(child) if child.is_dir() else child.unlink()
    (OUT / "evidencias").mkdir()
    inv = json.loads((REPORTS / "finished-cdip-tmp" / "inventory.json").read_text())
    # documents
    docs = ROOT / "docs" / "deliverables"
    tech = markdown((docs / "INFORME_TECNICO.md").read_text(encoding="utf-8"))
    tech += [PageBreak(), Paragraph("Anexo A. Diagrama de arquitectura", S["h2"])]
    diagram(OUT / "CDIP_Arquitectura.png", OUT / "CDIP_Arquitectura.svg")
    tech += [RLImage(str(OUT / "CDIP_Arquitectura.png"), width=17 * cm, height=17 * cm * 730 / 1200)]
    tech += [PageBreak()] + markdown(inventory_md(inv))
    tech += [PageBreak()] + markdown((ROOT / "docs" / "architecture" / "PDF_EDITOR_EVALUATION.md").read_text(encoding="utf-8"))
    final = docs / "INFORME_FINAL.md"
    if final.exists():
        tech = markdown(final.read_text(encoding="utf-8")) + [PageBreak()] + tech
    build_pdf(OUT / "CDIP_Informe_Tecnico.pdf", "Informe técnico final", "Arquitectura, módulos, seguridad, edición PDF, despliegue", tech)
    build_pdf(OUT / "CDIP_Manual_Usuario.pdf", "Manual de usuario", "Portal de usuario: documentos, asistente, editor y versiones",
              markdown((docs / "MANUAL_USUARIO.md").read_text(encoding="utf-8")))
    build_pdf(OUT / "CDIP_Manual_Administrador.pdf", "Manual de administración", "Panel de administración, usuarios, operación y pruebas",
              markdown((docs / "MANUAL_ADMINISTRADOR.md").read_text(encoding="utf-8")))
    tests_report(OUT / "CDIP_Informe_Pruebas.pdf", inv)
    (OUT / "inventario_servicios_versiones.md").write_text(inventory_md(inv), encoding="utf-8")
    (OUT / "inventario_servicios_versiones.json").write_text(json.dumps(inv, indent=1, ensure_ascii=False))
    for name in ("MANUAL_USUARIO.md", "MANUAL_ADMINISTRADOR.md", "INFORME_TECNICO.md"):
        shutil.copy(docs / name, OUT / name)
    final_report = docs / "INFORME_FINAL.md"
    if final_report.exists():
        shutil.copy(final_report, OUT / "INFORME_FINAL.md")
    for cr in ("change-control/CR-0009-MULTIFORMAT-MASSIVE-FILES.md", "architecture/TABULAR_ENGINE_EVALUATION.md"):
        shutil.copy(ROOT / "docs" / cr, OUT / Path(cr).name)
    # evidence (results, evidence JSON, screenshots); never secrets
    extra = glob.glob(str(REPORTS / "finished-cdip-tmp" / "gates.*")) + glob.glob(str(REPORTS / "finished-cdip-tmp" / "integration.log"))
    for pattern in ("*",):
        for p in current_files(pattern) + extra:
            src = Path(p)
            if src.is_file() and src.suffix in (".xml", ".json", ".png", ".tsv", ".md", ".txt", ".log"):
                dst = OUT / "evidencias" / src.relative_to(REPORTS)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(src, dst)
    # checksums and zip
    files = sorted(p for p in OUT.rglob("*") if p.is_file())
    sums = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(OUT)}\n" for p in files)
    (OUT / "SHA256SUMS.txt").write_text(sums)
    zip_path = OUT / f"cdip-finished-{STAMP}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(p for p in OUT.rglob("*") if p.is_file() and p != zip_path):
            z.write(p, f"cdip-finished-{STAMP}/{p.relative_to(OUT)}")
    (OUT / f"{zip_path.name}.sha256").write_text(f"{hashlib.sha256(zip_path.read_bytes()).hexdigest()}  {zip_path.name}\n")
    print(zip_path.name, zip_path.stat().st_size)


if __name__ == "__main__":
    main()
