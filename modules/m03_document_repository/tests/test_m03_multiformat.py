"""CR-0009: multiformat validation (sandboxed checker), formats and runtime storage settings."""

from __future__ import annotations

import asyncio
import io
import zipfile

import pytest

from cdip_documents.config import DocumentsSettings
from cdip_documents.filecheck import inspect, run_file_check
from cdip_documents.formats import FORMATS, format_of
from cdip_documents.limits import StorageLimits, settings_dict

CT = '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">{}</Types>'
MAIN = {"xlsx": ("/xl/workbook.xml", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"),
        "docx": ("/word/document.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"),
        "pptx": ("/ppt/presentation.xml", "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml")}


def ooxml(path, fmt, content_type=None, extra=None, ct_raw=None):
    part, ctype = MAIN[fmt]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct_raw or CT.format(f'<Override PartName="{part}" ContentType="{content_type or ctype}"/>'))
        z.writestr(part.lstrip("/"), "<x/>")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return str(path)


def test_formats_by_extension():
    assert {format_of(n) for n in ("a.PDF", "b.xlsx", "c.xls", "d.docx", "e.pptx", "f.csv", "g.txt", "h.md",
                                   "i.markdown", "j.json", "k.xml")} == set(FORMATS)
    assert format_of("macro.xlsm") is None and format_of("run.exe") is None and format_of("noext") is None


@pytest.mark.parametrize("fmt", ["xlsx", "docx", "pptx"])
def test_valid_ooxml_is_accepted(tmp_path, fmt):
    r = inspect(ooxml(tmp_path / f"a.{fmt}", fmt), fmt, 200, 1000)
    assert r["ok"] and r["active_content"] == {"macros": False, "embedded_objects": False, "external_links": False,
                                               "activex": False}


def test_ooxml_type_must_match_extension_and_macros(tmp_path):
    assert inspect(ooxml(tmp_path / "a.xlsx", "docx"), "xlsx", 200, 1000)["reason"] == "format_mismatch"
    xlsm = ooxml(tmp_path / "m.xlsx", "xlsx", "application/vnd.ms-excel.sheet.macroEnabled.main+xml")
    assert inspect(xlsm, "xlsx", 200, 1000)["reason"] == "macro_enabled"
    vba = inspect(ooxml(tmp_path / "v.xlsx", "xlsx", extra={"xl/vbaProject.bin": b"\x00" * 10,
                                                             "xl/embeddings/oleObject1.bin": b"x"}), "xlsx", 200, 1000)
    assert vba["ok"] and vba["active_content"]["macros"] and vba["active_content"]["embedded_objects"]  # reported, never run


def test_zip_bomb_entries_dtd_and_renamed_files(tmp_path):
    bomb = ooxml(tmp_path / "b.xlsx", "xlsx", extra={"xl/worksheets/sheet1.xml": b"0" * (20 * 1024 * 1024)})
    assert inspect(bomb, "xlsx", 200, 1000)["reason"] == "zip_bomb"
    many = ooxml(tmp_path / "n.xlsx", "xlsx", extra={f"x/{i}": b"" for i in range(150)})
    assert inspect(many, "xlsx", 200, 100)["reason"] == "too_many_entries"
    dtd = ooxml(tmp_path / "d.xlsx", "xlsx", ct_raw='<!DOCTYPE x [<!ENTITY a "b">]><Types/>')
    assert inspect(dtd, "xlsx", 200, 1000)["reason"] == "xml_dtd"
    pdf = tmp_path / "p.xlsx"
    pdf.write_bytes(b"%PDF-1.7\n...")
    assert inspect(str(pdf), "xlsx", 200, 1000)["reason"] == "format_mismatch"
    txt = tmp_path / "p.csv"
    txt.write_bytes(b"PK\x03\x04 not a csv")
    assert inspect(str(txt), "csv", 200, 1000)["reason"] == "format_mismatch"


def test_text_formats(tmp_path):
    def f(name, data):
        p = tmp_path / name
        p.write_bytes(data)
        return str(p)
    assert inspect(f("a.csv", "fecha;importe\n2026-01-01;1.234,5\n".encode()), "csv", 200, 1000)["details"]["encoding"] == "utf-8"
    assert inspect(f("b.txt", "año ñandú".encode("cp1252")), "txt", 200, 1000)["details"]["encoding"] == "cp1252"
    assert inspect(f("c.md", "# Título\n\ntexto".encode()), "md", 200, 1000)["ok"]
    assert inspect(f("d.json", b'  [{"a": 1}]'), "json", 200, 1000)["ok"]
    assert inspect(f("e.json", b"hola"), "json", 200, 1000)["reason"] == "format_mismatch"
    assert inspect(f("f.xml", b'<?xml version="1.0"?><r><a>1</a></r>'), "xml", 200, 1000)["ok"]
    lol = b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><l>&b;</l>'
    assert inspect(f("g.xml", lol), "xml", 200, 1000)["reason"] == "xml_dtd"  # billion laughs: rejected before parsing
    ext = b'<?xml version="1.0"?><!DOCTYPE r SYSTEM "http://example.invalid/x.dtd"><r/>'
    assert inspect(f("h.xml", ext), "xml", 200, 1000)["reason"] == "xml_dtd"
    assert inspect(f("i.txt", b"\x00\x01\x02binary\x00"), "txt", 200, 1000)["reason"] == "not_text"
    assert inspect(f("j.txt", b""), "txt", 200, 1000)["reason"] == "empty"


def test_xls_signature_and_vba(tmp_path):
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 504
    p = tmp_path / "a.xls"
    p.write_bytes(ole + "Workbook".encode("utf-16-le") + b"\x00" * 64)
    assert inspect(str(p), "xls", 200, 1000)["ok"]
    p.write_bytes(ole + "Workbook".encode("utf-16-le") + "_VBA_PROJECT".encode("utf-16-le"))
    assert inspect(str(p), "xls", 200, 1000)["active_content"]["macros"] is True
    p.write_bytes(ole + "WordDocument".encode("utf-16-le"))
    assert inspect(str(p), "xls", 200, 1000)["reason"] == "format_mismatch"  # a .doc renamed to .xls


def test_checker_runs_sandboxed_subprocess(tmp_path):
    path = ooxml(tmp_path / "a.pptx", "pptx", extra={"ppt/slides/slide1.xml": "<s/>", "ppt/slides/slide2.xml": "<s/>"})
    r = asyncio.run(run_file_check(path, "pptx", 20, 192, 10, 200, 1000))
    assert r["ok"] and r["page_count"] == 2


def test_storage_limits_no_fixed_size_and_validation():
    lim = StorageLimits.initial(DocumentsSettings())
    assert lim.max_file_bytes is None and lim.user_quota_bytes is None and lim.enabled_formats == list(FORMATS)
    view = settings_dict(lim, 0, None, None)
    assert {f["format"] for f in view["formats"] if f["enabled"]} == set(FORMATS)
    with pytest.raises(ValueError):
        StorageLimits.model_validate({**lim.model_dump(), "enabled_formats": ["exe"]})
    with pytest.raises(ValueError):
        StorageLimits.model_validate({**lim.model_dump(), "max_file_bytes": lim.storage_quota_bytes + 1})
    ok = StorageLimits.model_validate({**lim.model_dump(), "max_file_bytes": 3 * 1024 ** 3, "enabled_formats": ["csv", "pdf"]})
    assert ok.enabled_formats == ["pdf", "csv"]  # canonical order
