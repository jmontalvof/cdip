"""XLSX / XLS extractor (ADR-027). calamine when the sheets fit the memory budget (fast, Rust), otherwise openpyxl
read_only (streaming, constant memory). Only cached values are read: formulas, macros and links are never evaluated."""

from __future__ import annotations

import datetime as dt
import zipfile

from .common import ExtractionError, Sink, progress
from ..tabular import DatasetWriter, emit_dataset


def cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() and abs(value) < 1e15 else repr(value)
    if isinstance(value, dt.datetime):
        return value.date().isoformat() if value.time() == dt.time() else value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    return str(value).strip()


def choose_engine(path: str, fmt: str, memory_mib: int) -> str:
    if fmt == "xls":
        return "calamine"  # BIFF is bounded to 65 536 rows x 256 columns per sheet
    try:
        with zipfile.ZipFile(path) as zf:
            size = sum(i.file_size for i in zf.infolist()
                       if i.filename.startswith("xl/worksheets/") or i.filename.endswith("sharedStrings.xml"))
    except zipfile.BadZipFile as exc:
        raise ExtractionError("malformed", "BadZipFile") from exc
    return "calamine" if size * 2 <= memory_mib * 1024 * 1024 // 2 else "openpyxl"


def sheets_calamine(path: str):
    from python_calamine import CalamineWorkbook

    wb = CalamineWorkbook.from_path(path)
    for name in wb.sheet_names:
        sheet = wb.get_sheet_by_name(name)
        start = sheet.start  # (row, column) of the used area; rows are yielded from the first row, columns are not
        offset = start[1] if start else 0
        yield name, offset, len(wb.sheet_names), enumerate(sheet.iter_rows(), start=1)


def sheets_openpyxl(path: str):
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        for ws in wb.worksheets:
            ws.reset_dimensions()
            yield ws.title, 0, len(wb.worksheets), enumerate(ws.iter_rows(values_only=True), start=1)
    finally:
        wb.close()


def extract(sink: Sink, args) -> dict:
    engine = choose_engine(args.input, args.format, args.memory_mib)
    sheets = sheets_calamine if engine == "calamine" else sheets_openpyxl
    names, datasets, rows, done = [], 0, 0, 0
    try:
        for done, (name, offset, total, iterator) in enumerate(sheets(args.input), start=1):
            progress(done - 1, total, f"hoja «{name}» ({rows} filas)"[:100])
            writer = DatasetWriter(len(names), name, name, "sheet", args.datasets, col_offset=offset,
                                   memory_mib=args.memory_mib // 4)
            for rownum, row in iterator:
                writer.add(rownum, [cell_text(v) for v in row])
                if rownum % 50000 == 0:
                    progress(done - 1, total, f"hoja «{name}»: fila {rownum}"[:100])
            names.append(name)
            record = emit_dataset(sink, writer, args.chunk)
            if record:
                datasets += 1
                rows += record["row_count"]
    except ExtractionError:
        raise
    except MemoryError:
        raise
    except Exception as exc:
        raise ExtractionError("malformed", f"{type(exc).__name__}: {str(exc)[:200]}") from exc
    progress(done, done or 1, "extrayendo datos")
    return {"page_count": max(1, len(names)),
            "metadata": {"sheets": names[:200], "datasets": datasets, "rows": rows, "engine": engine}}
