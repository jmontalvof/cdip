"""CR-0009: extractors of every format, typed datasets, deterministic queries and the new contracts. Real files built
with the same libraries that read them (or by hand for OOXML); the worker runs as a subprocess, as in production."""

from __future__ import annotations

import datetime as dt
import glob
import json
import subprocess
import sys
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from cdip_docintel.extractors import EXTRACTORS, FORMAT_BY_MEDIA
from cdip_docintel.query import QueryError, TableQuery, read_rows, run_query
from cdip_docintel.tabular import column_letter

MODULE_DIR = Path(__file__).resolve().parents[1]
BACKEND = str(MODULE_DIR / "backend")
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
A = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
     'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
     'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')


def run(tmp: Path, name: str, fmt: str, *extra: str) -> dict:
    """Run the worker on tmp/name; records grouped by kind, datasets written under tmp/ds-name."""
    out, ds = tmp / f"{name}.ndjson", tmp / f"ds-{name}"
    ds.mkdir(exist_ok=True)
    r = subprocess.run([sys.executable, "-m", "cdip_docintel.extract_worker", str(tmp / name), str(out), "--format", fmt,
                        "--name", name, "--datasets", str(ds), "--workdir", str(tmp), *extra],
                       capture_output=True, text=True, timeout=300, env={"PYTHONPATH": BACKEND, "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    result = {"unit": [], "chunk": [], "table": [], "dataset": [], "outline": [], "image": [], "dir": ds}
    for line in out.read_text().splitlines():
        record = json.loads(line)
        kind = record.pop("t")
        if kind == "end":
            result["end"] = record
        else:
            result[kind].append(record)
    return result


def zipped(path: Path, parts: dict[str, str]) -> None:
    with zipfile.ZipFile(path, "w") as z:
        for k, v in parts.items():
            z.writestr(k, v)


def workbook(path: Path, rows: int = 0) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Ventas"
    ws.append(["fecha", "region", "importe", "codigo"])
    data = [(dt.date(2026, 1, 2), "Norte", 100.1, "007"), (dt.date(2026, 1, 3), "Sur", 200.2, "008"),
            (dt.date(2026, 1, 4), "Norte", 0.3, "009")]
    for row in data + [(dt.date(2026, 2, 1), "Sur", 1, f"{i:03d}") for i in range(rows)]:
        ws.append(list(row))
    ws.append(["Total", None, 300.6 + rows])
    wb.create_sheet("Vacía")
    wb.save(path)


def query(result: dict, idx: int = 0, **q) -> dict:
    record = result["dataset"][idx]
    return run_query(str(result["dir"] / record["file"]), record, TableQuery(dataset=record["idx"], **q))


def test_every_accepted_media_type_has_an_extractor():
    assert set(FORMAT_BY_MEDIA.values()) == set(EXTRACTORS)
    assert [column_letter(i) for i in (0, 25, 26, 701, 702)] == ["A", "Z", "AA", "ZZ", "AAA"]


@pytest.mark.parametrize("budget", ["1536", "0"])  # calamine, and openpyxl streaming when the budget is too small
def test_xlsx_dataset_types_profile_and_exact_cells(tmp_path, budget):
    workbook(tmp_path / "v.xlsx")
    r = run(tmp_path, "v.xlsx", "xlsx", "--memory-mib", budget)
    assert r["end"]["ok"], r["end"]
    assert r["end"]["metadata"]["engine"] == ("calamine" if budget == "1536" else "openpyxl")
    assert r["end"]["metadata"]["sheets"] == ["Ventas", "Vacía"] and r["end"]["page_count"] == 2
    ds = r["dataset"][0]
    assert [(c["letter"], c["name"], c["type"]) for c in ds["columns"]] == [
        ("A", "fecha", "date"), ("B", "region", "text"), ("C", "importe", "number"), ("D", "codigo", "text")]
    assert ds["row_count"] == 4 and ds["notes"]["total_rows"] == 1 and ds["columns"][2]["sum"] == "300.6"
    s = query(r, operation="sum", column=3)
    assert s["value"] == "300.6" and s["used_rows"] == 3 and s["citation"]["range"] == "C2:C4"  # the total row is excluded
    assert s["citation"]["cells"] == ["C2", "C3", "C4"] and any("totales" in w for w in s["warnings"])
    m = query(r, operation="max", column=3)
    assert m["value"] == "200.2" and m["citation"]["cells"] == ["C3"]
    g = query(r, operation="sum", column=3, group_by=2)
    assert [(x["key"], x["value"], x["cells"]) for x in g["groups"]] == [("Sur", "200.2", ["C3"]), ("Norte", "100.4", ["C2", "C4"])]
    f = query(r, operation="count", filters=[{"column": 1, "op": "between", "values": ["03/01/2026", "2026-01-31"]}])
    assert f["value"] == "2" and f["citation"]["cells"] == ["A3", "A4"]
    # only a profile is indexed, never one entry per cell
    assert len(r["chunk"]) <= 3 and r["chunk"][0]["locator"] == {"kind": "sheet", "sheet": "Ventas", "range": "A1:D5"}


def test_large_sheet_is_profiled_not_vectorised(tmp_path):
    workbook(tmp_path / "big.xlsx", rows=20000)
    r = run(tmp_path, "big.xlsx", "xlsx")
    assert r["end"]["ok"] and r["dataset"][0]["row_count"] == 20004
    assert len(r["chunk"]) < 5 and sum(len(c["text"]) for c in r["chunk"]) < 5000
    assert query(r, operation="sum", column=3)["value"] == "20300.6"


def test_csv_spanish_numbers_missing_markers_and_determinism(tmp_path):
    (tmp_path / "s.csv").write_text("fecha;region;importe\n02/01/2026;Norte;1.234,50\n03/01/2026;Sur;2,25\n"
                                    "04/01/2026;Norte;N/A\n05/01/2026;Sur;0,10\nTotal;;1.236,85\n", encoding="cp1252")
    r = run(tmp_path, "s.csv", "csv")
    imp = r["dataset"][0]["columns"][2]
    assert (imp["type"], imp["invalid"], imp["sum"]) == ("number", 1, "1236.85")
    avg = query(r, operation="avg", column=3, group_by=2, order="key")
    assert avg["value"] == "412.2833333333" and [(g["key"], g["value"]) for g in avg["groups"]] == [("Norte", "1234.5"), ("Sur", "1.175")]
    assert query(r, operation="sum", column=3) == query(r, operation="sum", column=3)
    assert Decimal(query(r, operation="min", column=3)["value"]) == Decimal("0.1")


def test_query_rejects_what_does_not_match_the_schema(tmp_path):
    (tmp_path / "a.csv").write_text("nombre,unidades\nx'; DROP TABLE y;--,1\nz,2\n")
    r = run(tmp_path, "a.csv", "csv")
    with pytest.raises(QueryError, match="not_numeric"):
        query(r, operation="sum", column=1)
    with pytest.raises(QueryError, match="unknown_column"):
        query(r, operation="sum", column=9)
    with pytest.raises(QueryError, match="invalid_filter"):
        query(r, operation="count", filters=[{"column": 1, "op": "gt", "values": ["a"]}])
    with pytest.raises(QueryError, match="invalid_value"):
        query(r, operation="count", filters=[{"column": 2, "op": "gt", "values": ["1; DROP"]}])
    hostile = query(r, operation="count", filters=[{"column": 1, "op": "eq", "values": ["x'; DROP TABLE y;--"]}])
    assert hostile["value"] == "1"  # values are parameters, never SQL
    with pytest.raises(ValueError):
        TableQuery(dataset=0, operation="drop")


def test_json_and_xml_records_become_datasets(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps([{"a": 1, "b": "x"}, {"a": 2.5, "b": "y"}]))
    r = run(tmp_path, "a.json", "json")
    assert r["end"]["ok"] and query(r, operation="sum", column=1)["value"] == "3.5"
    (tmp_path / "a.xml").write_text("<r><p id='1'><n>ana</n><v>3</v></p><p id='2'><n>bea</n><v>4</v></p></r>")
    r = run(tmp_path, "a.xml", "xml")
    assert [c["name"] for c in r["dataset"][0]["columns"]] == ["@id", "n", "v"]
    assert query(r, operation="sum", column=3)["value"] == "7"
    (tmp_path / "o.json").write_text(json.dumps({"k": {"z": [1, 2]}}))
    r = run(tmp_path, "o.json", "json")
    assert r["chunk"][0]["locator"] == {"kind": "path", "path": "$.k.z[0]", "path_end": "$.k.z[1]"}
    (tmp_path / "bomb.xml").write_text('<!DOCTYPE l [<!ENTITY a "aaaa">]><l>&a;</l>')
    assert run(tmp_path, "bomb.xml", "xml")["end"]["reason"] == "malformed"  # entities are never expanded


def test_docx_pptx_text_units_and_locators(tmp_path):
    zipped(tmp_path / "d.docx", {"word/document.xml": f'<w:document {W}><w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/>'
           '</w:pPr><w:r><w:t>Plazos</w:t></w:r></w:p><w:p><w:r><w:t>El plazo es de 30 días.</w:t></w:r></w:p><w:tbl><w:tr>'
           '<w:tc><w:p><w:r><w:t>a</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>b</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
           '</w:body></w:document>'})
    r = run(tmp_path, "d.docx", "docx")
    assert r["table"][0]["rows"] == [["a", "b"]] and r["chunk"][0]["section"] == "Plazos"
    assert r["chunk"][0]["locator"]["paragraph_end"] == 3 and "30 días" in r["unit"][0]["text"]
    slide = lambda t: f'<p:sld {A}><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:sld>'
    zipped(tmp_path / "p.pptx", {
        "ppt/presentation.xml": f'<p:presentation {A}><p:sldIdLst><p:sldId id="256" r:id="r2"/><p:sldId id="257" r:id="r1"/>'
                                '</p:sldIdLst></p:presentation>',
        "ppt/_rels/presentation.xml.rels": '<Relationships xmlns="x"><Relationship Id="r1" Type="t/slide" Target="slides/slide1.xml"/>'
                                           '<Relationship Id="r2" Type="t/slide" Target="slides/slide2.xml"/></Relationships>',
        "ppt/slides/slide1.xml": slide("Segunda"), "ppt/slides/slide2.xml": slide("Primera")})
    r = run(tmp_path, "p.pptx", "pptx")
    assert [(c["page"], c["text"], c["locator"]) for c in r["chunk"]] == [
        (1, "Primera", {"kind": "slide", "slide": 1}), (2, "Segunda", {"kind": "slide", "slide": 2})]  # presentation order
    (tmp_path / "t.md").write_text("# Uno\n\ntexto uno\n\n## Dos\ntexto dos\n")
    r = run(tmp_path, "t.md", "md")
    assert [c["locator"] for c in r["chunk"]] == [{"kind": "lines", "line_start": 1, "line_end": 3},
                                                  {"kind": "lines", "line_start": 5, "line_end": 6}]


def test_contracts_v1_1_and_real_records(tmp_path):
    schemas = {json.loads(Path(p).read_text())["x-cdip-contract"]["name"]: json.loads(Path(p).read_text())
               for p in glob.glob(str(MODULE_DIR / "contracts/docintel/v1.1/*.schema.json"))}
    assert set(schemas) == {"docintel.chunk", "docintel.dataset", "docintel.table-query", "docintel.table-result",
                            "docintel.dataset-rows"}
    for s in schemas.values():
        Draft202012Validator.check_schema(s)
        assert s["additionalProperties"] is False and s["x-cdip-contract"]["owner"] == "M04"

    def valid(name, payload):
        return [e.message for e in Draft202012Validator(schemas[name], format_checker=FormatChecker()).iter_errors(payload)]

    workbook(tmp_path / "v.xlsx")
    r = run(tmp_path, "v.xlsx", "xlsx")
    doc = "3f2b1c4d-1111-4222-8333-944455556666"
    record = {k: v for k, v in r["dataset"][0].items() if k != "file"}
    assert valid("docintel.dataset", {"document_id": doc, "version": 1, **record}) == []
    assert valid("docintel.dataset", {"document_id": doc, "version": 1, **record, "file": "0.parquet"})
    for q in (dict(operation="sum", column=3, group_by=2), dict(operation="min", column=1),
              dict(operation="count", filters=[{"column": 2, "op": "eq", "values": ["norte"]}])):
        assert valid("docintel.table-query", {"dataset": 0, **q}) == []
        assert valid("docintel.table-result", {"document_id": doc, "version": 1, **query(r, **q)}) == []
    assert valid("docintel.table-query", {"dataset": 0, "operation": "sum", "sql": "select 1"})
    chunk = {**r["chunk"][0], "id": doc, "document_id": doc, "version": 1, "owner": "user:x", "bbox": [0, 0, 0, 0]}
    assert valid("docintel.chunk", chunk) == []


def test_contract_examples():
    for p in glob.glob(str(MODULE_DIR / "contracts/docintel/v1.1/*.schema.json")):
        schema = json.loads(Path(p).read_text())
        meta = schema["x-cdip-contract"]
        examples = sorted(glob.glob(str(MODULE_DIR / f"contracts/examples/{meta['name']}@{meta['version']}/*.json")))
        assert any("valid-" in e for e in examples) and any("invalid-" in e for e in examples), meta["name"]
        for path in examples:
            errors = list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(json.loads(Path(path).read_text())))
            assert (not errors) == Path(path).name.startswith("valid"), (path, [e.message for e in errors])


def test_rows_of_a_cited_range(tmp_path):
    workbook(tmp_path / "v.xlsx")
    r = run(tmp_path, "v.xlsx", "xlsx")
    record = r["dataset"][0]
    rows = read_rows(str(r["dir"] / record["file"]), record, 3, 2)
    assert rows == [{"row": 3, "cells": ["2026-01-03", "Sur", "200.2", "008"]}, {"row": 4, "cells": ["2026-01-04", "Norte", "0.3", "009"]}]


def test_grouping_many_rows_needs_no_writable_working_directory(tmp_path, monkeypatch):
    """Regression (massive files): grouping built every row list and spilled to «.tmp» in a read-only directory."""
    (tmp_path / "m.csv").write_text("region,importe\n" + "".join(f"R{i % 3},{i}\n" for i in range(400_000)))
    r = run(tmp_path, "m.csv", "csv")
    readonly = tmp_path / "ro"
    readonly.mkdir(mode=0o500)
    monkeypatch.chdir(readonly)
    record = r["dataset"][0]
    out = run_query(str(r["dir"] / record["file"]), record, TableQuery(dataset=0, operation="count", group_by=1, order="key"),
                    memory_mib=64, temp_dir=str(tmp_path))
    assert [(g["key"], g["rows"], g["cells"][:2]) for g in out["groups"]] == [
        ("R0", 133334, ["A2", "A5"]), ("R1", 133333, ["A3", "A6"]), ("R2", 133333, ["A4", "A7"])]
    assert list(readonly.iterdir()) == []
