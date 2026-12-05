"""PDF editor engine and fidelity validation on real PDFs (pikepdf/QPDF + pdfium). No network, no mocks of the PDF
libraries: every operation is applied to a copy and validated by rendering the original and the draft."""

from __future__ import annotations

from pathlib import Path

import pikepdf
import pypdfium2 as pdfium
import pytest

from cdip_assistant import fidelity as F
from cdip_assistant import pdfedit as E
from m02_pdf_fixtures import png_bytes, restricted_pdf, rich_pdf, signed_pdf


@pytest.fixture
def original(tmp_path: Path) -> Path:
    return rich_pdf(tmp_path / "original.pdf")


def edit(original: Path, tmp_path: Path, *ops, merge=None):
    a = E.analyse(original, 1000)
    d = E.Draft.start(original, tmp_path / "draft.pdf")
    names = [d.apply(dict(op), a["operations"], "tester", merge) for op in ops]
    return d, F.validate(original, d.path, d.pages, names)


def page_text(path: Path, i: int) -> str:
    doc = pdfium.PdfDocument(str(path))
    try:
        return doc[i].get_textpage().get_text_range()
    finally:
        doc.close()


def test_analysis_of_a_normal_document(original):
    a = E.analyse(original, 1000)
    assert a["editable"] and set(a["operations"]) == set(E.ALL_OPERATIONS)
    assert a["pages"] == 4 and a["form_fields"] == 1 and a["outlines"] and not a["signed"]
    assert any("formulario" in w for w in a["warnings"]) and any("fuentes" in w for w in a["warnings"])


def test_signed_documents_are_never_edited(original, tmp_path):
    a = E.analyse(signed_pdf(original, tmp_path / "signed.pdf"), 1000)
    assert not a["editable"] and a["operations"] == [] and "firma" in a["reason"]


def test_edit_restrictions_are_respected_not_bypassed(original, tmp_path):
    path = restricted_pdf(original, tmp_path / "restricted.pdf")
    a = E.analyse(path, 1000)
    assert a["encrypted"] and a["editable"]
    assert set(a["operations"]) == E.ANNOTATION  # only what the author allowed
    d = E.Draft.start(path, tmp_path / "d.pdf")
    with pytest.raises(E.EditError) as exc:
        d.apply({"op": "delete", "pages": [1]}, a["operations"], "t")
    assert exc.value.code == "operation_not_allowed"


def test_unreadable_and_oversized_documents(tmp_path, original):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.7\nbasura")
    assert not E.analyse(bad, 1000)["editable"]
    assert "máximo" in E.analyse(original, 2)["reason"]


@pytest.mark.parametrize("op", [
    {"op": "rotate", "pages": [2], "angle": 90},
    {"op": "delete", "pages": [3]},
    {"op": "reorder", "order": [4, 3, 2, 1]},
    {"op": "insert_blank", "at": 2},
    {"op": "add_text", "page": 1, "x": 72, "y": 300, "text": "Añadido: revisión ñ €", "size": 12, "color": "#c00000"},
    {"op": "highlight", "page": 1, "rects": [[72, 756, 300, 775]], "comment": "importante"},
    {"op": "note", "page": 2, "x": 500, "y": 700, "text": "Revisar"},
    {"op": "freetext", "page": 3, "rect": [300, 200, 500, 260], "text": "Nota libre con varias palabras"},
    {"op": "replace_text", "page": 1, "search": "diez", "replacement": "doce"},
])
def test_each_operation_keeps_fidelity(op, original, tmp_path):
    d, report = edit(original, tmp_path, op)
    assert report["passed"], [c for c in report["checks"] if not c["ok"]]
    assert report["visual"]["max_outside_px"] == 0
    names = {c["name"] for c in report["checks"] if c["ok"]}
    assert {"metadatos del documento", "metadatos XMP", "fuentes", "enlaces", "estructura"} <= names
    if op["op"] in ("add_text", "highlight", "note", "freetext", "replace_text"):
        assert report["visual_pages"] and report["visual_pages"][0]["inside_changed_px"] > 0  # the change is visible


def test_add_image_and_merge(original, tmp_path):
    other = rich_pdf(tmp_path / "other.pdf", pages=2, title="Otro")
    d, report = edit(original, tmp_path, {"op": "add_image", "page": 1, "rect": [300, 300, 360, 340], "image_bytes": png_bytes()},
                     {"op": "merge", "at": 2}, merge=other)
    assert report["passed"], [c for c in report["checks"] if not c["ok"]]
    assert report["pages_after"] == 6 and report["new_pages"] == [2, 3]
    assert "Otro" not in page_text(d.path, 0) and "Pagina 1" in page_text(d.path, 1)


def test_reorder_really_moves_pages_and_metadata_survives(original, tmp_path):
    d, report = edit(original, tmp_path, {"op": "reorder", "order": [4, 3, 2, 1]})
    assert page_text(d.path, 0).startswith("Pagina 4")
    with pikepdf.Pdf.open(original) as a, pikepdf.Pdf.open(d.path) as b:
        assert str(a.docinfo["/Title"]) == str(b.docinfo["/Title"]) == "Informe de prueba"


def test_replace_text_changes_only_that_text(original, tmp_path):
    d, report = edit(original, tmp_path, {"op": "replace_text", "page": 1, "search": "diez", "replacement": "doce"})
    assert "doce anos" in page_text(d.path, 0) and "diez" not in page_text(d.path, 0)
    assert "diez" in page_text(d.path, 1)  # other pages untouched


def test_replace_text_refuses_when_not_viable(original, tmp_path):
    a = E.analyse(original, 1000)
    d = E.Draft.start(original, tmp_path / "d.pdf")
    with pytest.raises(E.EditError) as exc:
        d.apply({"op": "replace_text", "page": 1, "search": "inexistente", "replacement": "x"}, a["operations"], "t")
    assert exc.value.code == "text_not_found"
    with pytest.raises(E.EditError) as exc:  # characters outside the font encoding
        d.apply({"op": "add_text", "page": 1, "x": 72, "y": 300, "text": "漢字"}, a["operations"], "t")
    assert exc.value.code == "unsupported_chars"


def test_invalid_operations_are_rejected(original, tmp_path):
    a = E.analyse(original, 1000)
    d = E.Draft.start(original, tmp_path / "d.pdf")
    for op, code in [({"op": "delete", "pages": [1, 2, 3, 4]}, "empty_document"), ({"op": "rotate", "pages": [9], "angle": 90}, "invalid_page"),
                     ({"op": "rotate", "pages": [1], "angle": 45}, "invalid_angle"), ({"op": "reorder", "order": [1, 1, 2, 3]}, "invalid_order"),
                     ({"op": "hack"}, "invalid_operation"), ({"op": "add_text", "page": 1, "x": 9000, "y": 1, "text": "x"}, "invalid_rect")]:
        with pytest.raises(E.EditError) as exc:
            d.apply(op, a["operations"], "t")
        assert exc.value.code == code, op


def test_unexpected_changes_are_detected(original, tmp_path):
    """Sabotage: a change outside any declared zone and a metadata change must fail the validation."""
    d = E.Draft.start(original, tmp_path / "d.pdf")
    with pikepdf.Pdf.open(d.path, allow_overwriting_input=True) as pdf:
        pdf.pages[1].contents_add(pikepdf.Stream(pdf, b"0 0 1 rg 100 100 50 50 re f"), prepend=False)
        pdf.docinfo["/Title"] = "Manipulado"
        pdf.save(d.path)
    report = F.validate(original, d.path, d.pages, ["sabotaje"])
    failed = {c["name"] for c in report["checks"] if not c["ok"]}
    assert not report["passed"] and {"metadatos del documento", "comparación visual fuera de las zonas editadas"} <= failed


def test_change_beyond_declared_zone_is_detected(original, tmp_path):
    a = E.analyse(original, 1000)
    d = E.Draft.start(original, tmp_path / "d.pdf")
    d.apply({"op": "add_text", "page": 1, "x": 72, "y": 300, "text": "Texto"}, a["operations"], "t")
    d.pages[0].zones = [[0, 0, 1, 1]]  # pretend the edit was elsewhere
    assert not F.validate(original, d.path, d.pages, ["x"])["passed"]


def test_split_produces_faithful_documents(original, tmp_path):
    parts = E.extract_pages(original, [(1, 2), (3, 4)], tmp_path)
    assert len(parts) == 2
    for path, recs in parts:
        report = F.validate(original, path, recs, ["split"])
        assert report["passed"], [c for c in report["checks"] if not c["ok"]]
        with pikepdf.Pdf.open(path) as p:
            assert len(p.pages) == 2 and str(p.docinfo["/Title"]) == "Informe de prueba"
    with pytest.raises(E.EditError):
        E.extract_pages(original, [(3, 9)], tmp_path)


def test_validation_report_fits_the_repository_limit(original, tmp_path):
    import json

    from cdip_assistant.editor import EditorService
    _, report = edit(original, tmp_path, {"op": "rotate", "pages": [1, 2, 3, 4], "angle": 90})
    assert len(json.dumps(EditorService.compact(report))) <= 16384
