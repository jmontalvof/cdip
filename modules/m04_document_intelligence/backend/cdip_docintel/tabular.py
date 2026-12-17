"""Structured data (CR-0009, ADR-027): rows are streamed to a temporary CSV and converted by DuckDB into a typed
Parquet file (out of core, bounded memory). Column types are decided over ALL the values, never guessed from a
sample. Only a profile of each dataset (schema, ranges and a few sample rows) is turned into text for the search
index: cells are never vectorised one by one.

Parquet columns: _row (row number in the source file), _total (a "Total" row, excluded from aggregations), c1..cN
(text exactly as read), n1..nN (numeric columns) and d1..dN (date columns).
"""

from __future__ import annotations

import csv
import os
import re
from pathlib import Path

SAMPLE_ROWS = 1000
EN = r"^-?((0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?|[1-9][0-9]{0,2}(,[0-9]{3})+(\.[0-9]+)?)$"
ES = r"^-?((0|[1-9][0-9]*)(,[0-9]+)?|[1-9][0-9]{0,2}(\.[0-9]{3})+(,[0-9]+)?)$"
ISO = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}([ T][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]+)?)?)?$"
DMY = r"^[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}$"
MISSING = ("", "n/a", "na", "-", "--", "null", "s/d", "#n/a")  # markers of "no value": counted, never summed
TOTAL = re.compile(r"^\s*(total(es)?|subtotal(es)?|suma)\b", re.I)


def column_letter(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA (spreadsheet column letters)."""
    out = ""
    index += 1
    while index:
        index, r = divmod(index - 1, 26)
        out = chr(65 + r) + out
    return out


def _looks_like_value(text: str) -> bool:
    return bool(re.match(EN, text) or re.match(ES, text) or re.match(ISO, text) or re.match(DMY, text))


class DatasetWriter:
    def __init__(self, idx: int, name: str, sheet: str | None, kind: str, out_dir: str, *, col_offset: int = 0,
                 decimal_comma: bool = False, memory_mib: int = 384, columns: list[str] | None = None):
        self.idx, self.name, self.sheet, self.kind = idx, name, sheet, kind
        self.col_offset, self.decimal_comma, self.memory_mib = col_offset, decimal_comma, max(64, memory_mib)
        self.dir = Path(out_dir)
        self.raw = self.dir / f"{idx}.raw.csv"
        self.columns = columns  # known column names (JSON/XML keys): no header detection
        self.pending: list[tuple[int, list[str]]] = []
        self.header: list[str] | None = None
        self.width = 0
        self.rows = self.truncated = self.totals = 0
        self.first_row = self.last_row = 0
        self.samples: list[tuple[int, list[str]]] = []
        self._fh = self._writer = None

    def add(self, rownum: int, cells: list[str]) -> None:
        while cells and cells[-1] == "":
            cells.pop()
        if not cells:
            return
        if self._writer is None:
            self.pending.append((rownum, cells))
            if len(self.pending) >= SAMPLE_ROWS:
                self._open()
            return
        self._write(rownum, cells)

    def _open(self) -> None:
        first = self.pending[0][1]
        headed = self.columns is None and len(self.pending) > 1 \
            and all(not _looks_like_value(c.strip()) for c in first if c.strip())
        self.width = len(self.columns) if self.columns is not None else max(len(c) for _, c in self.pending)
        names = self.columns if self.columns is not None else first if headed else []
        self.header = [(names[i].strip() if i < len(names) and names[i].strip() else f"Columna {column_letter(self.col_offset + i)}")[:100]
                       for i in range(self.width)]
        self.header_row = self.pending[0][0] if headed else None
        self.dir.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.raw, "w", encoding="utf-8", newline="")
        self._writer = csv.writer(self._fh, lineterminator="\n")
        for rownum, cells in self.pending[1 if headed else 0:]:
            self._write(rownum, cells)
        self.pending = []

    def _write(self, rownum: int, cells: list[str]) -> None:
        if len(cells) > self.width:
            self.truncated += len(cells) - self.width
            cells = cells[:self.width]
        lead = next((c for c in cells if c), "")
        total = bool(TOTAL.match(lead))
        self.totals += total
        self._writer.writerow([rownum, "1" if total else "0", *cells, *[""] * (self.width - len(cells))])
        self.rows += 1
        self.first_row = self.first_row or rownum
        self.last_row = rownum
        if len(self.samples) < 5:
            self.samples.append((rownum, list(cells)))

    def close(self) -> dict | None:
        """Convert to Parquet. Returns the dataset record, or None when there are no data rows."""
        if self._writer is None:
            if not self.pending:
                return None
            self._open()
        self._fh.close()
        if not self.rows:
            os.remove(self.raw)
            return None
        columns = self._to_parquet()
        os.remove(self.raw)
        return {"idx": self.idx, "name": self.name[:200], "sheet": self.sheet, "kind": self.kind, "columns": columns,
                "row_count": self.rows, "first_row": self.first_row, "last_row": self.last_row,
                "col_offset": self.col_offset, "header_row": self.header_row, "file": f"{self.idx}.parquet",
                "notes": {"truncated_cells": self.truncated, "total_rows": self.totals}}

    def _to_parquet(self) -> list[dict]:
        import duckdb

        con = duckdb.connect()
        try:
            con.execute(f"SET memory_limit='{int(self.memory_mib)}MB'")
            con.execute("SET threads=2")
            con.execute(f"SET temp_directory='{str(self.dir).replace(chr(39), '')}/duck.tmp'")
            spec = ", ".join(["'_row': 'BIGINT'", "'_total': 'INTEGER'"] + [f"'c{i}': 'VARCHAR'" for i in range(1, self.width + 1)])
            path = str(self.raw).replace("'", "''")
            con.execute(f"CREATE TABLE src AS SELECT * FROM read_csv('{path}', header=false, auto_detect=false, delim=',', "
                        f"quote='\"', escape='\"', new_line='\\n', max_line_size=4194304, columns={{{spec}}})")
            columns, selects = [], ["_row", "(_total = 1) AS _total"]
            for i in range(1, self.width + 1):
                c = f"trim(c{i})"
                marks = ", ".join(f"'{m}'" for m in MISSING)
                n, en, es, iso, dmy, missing = con.execute(
                    f"SELECT count(*) FILTER (NOT m), count(*) FILTER (NOT m AND regexp_matches(v, ?)), "
                    f"count(*) FILTER (NOT m AND regexp_matches(v, ?)), count(*) FILTER (NOT m AND regexp_matches(v, ?)), "
                    f"count(*) FILTER (NOT m AND regexp_matches(v, ?)), count(*) FILTER (m AND v <> '') "
                    f"FROM (SELECT {c} AS v, lower({c}) IN ({marks}) AS m FROM src WHERE c{i} IS NOT NULL AND _total = 0)",
                    [EN, ES, ISO, DMY]).fetchone()
                col = {"index": i, "letter": column_letter(self.col_offset + i - 1), "name": self.header[i - 1],
                       "type": "text", "count": n, "empty": self.rows - self.totals - n, "invalid": 0,
                       "min": None, "max": None, "sum": None}
                selects.append(f"c{i}")
                kind = None
                if n:
                    order = [("es", es), ("en", en)] if self.decimal_comma else [("en", en), ("es", es)]
                    kind = next((k for k, v in order if v == n), None)
                    kind = kind or ("iso" if iso == n else "dmy" if dmy == n else None)
                    if kind is None:  # mostly numeric with a few markers ("N/A"): numeric, and the others are reported
                        kind = next((k for k, v in order if v >= 0.9 * n), None)
                        if kind:
                            col["invalid"] = n - (es if kind == "es" else en)
                if kind:
                    col["invalid"] += missing
                if kind in ("en", "es"):
                    pattern = EN if kind == "en" else ES
                    plain = f"replace({c}, ',', '')" if kind == "en" else f"replace(replace({c}, '.', ''), ',', '.')"
                    expr = f"CASE WHEN regexp_matches({c}, '{pattern}') THEN {plain} END"
                    big = con.execute(f"SELECT coalesce(max(abs(TRY_CAST({expr} AS DOUBLE))), 0) FROM src").fetchone()[0]
                    number = "DECIMAL(38,10)" if big < 1e17 else "DOUBLE"
                    selects.append(f"TRY_CAST({expr} AS {number}) AS n{i}")
                    col["type"] = "number"
                elif kind in ("iso", "dmy"):
                    parsed = f"TRY_CAST({c} AS TIMESTAMP)" if kind == "iso" else f"try_strptime({c}, '%d/%m/%Y')"
                    selects.append(f"{parsed} AS d{i}")
                    col["type"] = "date"
                columns.append(col)
            out = str(self.dir / f"{self.idx}.parquet").replace("'", "''")
            con.execute(f"COPY (SELECT {', '.join(selects)} FROM src ORDER BY _row) TO '{out}' (FORMAT parquet, COMPRESSION zstd)")
            for col in columns:
                i = col["index"]
                if col["type"] in ("number", "date"):
                    name = f"{'n' if col['type'] == 'number' else 'd'}{i}"
                    extra = f", sum({name})" if col["type"] == "number" else ", NULL"
                    low, high, total = con.execute(f"SELECT min({name}), max({name}){extra} FROM '{out}' WHERE NOT _total").fetchone()
                    col["min"], col["max"], col["sum"] = fmt_value(low), fmt_value(high), fmt_value(total)
            return columns
        finally:
            con.close()


def fmt_value(value) -> str | None:
    """Canonical text of a computed value: plain decimal notation without trailing zeros; dates in ISO 8601."""
    from decimal import Decimal

    if value is None:
        return None
    if isinstance(value, float):
        value = Decimal(repr(value))
    if isinstance(value, Decimal):
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    text = str(value)
    return text[:10] if text.endswith(" 00:00:00") else text


def emit_dataset(sink, writer: DatasetWriter, chunk_chars: int) -> dict | None:
    """Close the writer and emit the dataset, one unit with its profile and the profile chunks."""
    from .extractors.common import chunk_blocks, lines_of

    record = writer.close()
    if record is None:
        return None
    page = writer.idx + 1
    last_letter = column_letter(writer.col_offset + writer.width - 1)
    rng = f"{column_letter(writer.col_offset)}{writer.header_row or record['first_row']}:{last_letter}{record['last_row']}"
    title = f"Hoja «{writer.sheet}»" if writer.sheet else f"Datos de «{writer.name}»"
    lines = [f"{title}: {record['row_count']} filas de datos (filas {record['first_row']} a {record['last_row']}), "
             f"{len(record['columns'])} columnas."]
    for c in record["columns"]:
        kind = {"number": "número", "date": "fecha", "text": "texto"}[c["type"]]
        extra = f", de {c['min']} a {c['max']}" if c["min"] is not None else ""
        extra += f", suma {c['sum']}" if c["sum"] is not None else ""
        lines.append(f"Columna {c['letter']} «{c['name']}»: {kind}, {c['count']} valores{extra}.")
    for rownum, cells in writer.samples:
        lines.append(f"Ejemplo, fila {rownum}: " + "; ".join(
            f"{writer.header[i]}={v}" for i, v in enumerate(cells) if v)[:600])
    sink.emit("dataset", **record)
    sink.emit("outline", page=page, text=title[:200])
    sink.unit(page, "sheet", lines_of(lines))
    locator = {"kind": "sheet" if writer.sheet else "records", "sheet": writer.sheet, "range": rng}
    chunk_blocks(sink, page, list(enumerate(lines, start=1)), "sheet", chunk_chars, lambda a, b: locator, title[:200])
    return record
