"""Deterministic calculations over the Parquet datasets (CR-0009, ADR-027; contracts docintel.table-query@1.0.0 and
docintel.table-result@1.0.0).

The caller sends a STRUCTURED specification (operation, column, filters, grouping) that is validated against the
dataset schema; SQL is generated here, never accepted from outside, and every value travels as a parameter. Sums use
DECIMAL arithmetic. The result always says which sheet, range, rows and cells it comes from.
"""

from __future__ import annotations

import tempfile
import threading
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .tabular import column_letter, fmt_value

OPERATIONS = ("sum", "avg", "min", "max", "count", "count_distinct")
MAX_GROUPS = 200
SAMPLE_CELLS = 10


class QueryError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code, self.detail = code, detail


class Filter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    column: int = Field(ge=1)
    op: Literal["eq", "ne", "contains", "gt", "ge", "lt", "le", "between", "in"]
    values: list[str] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def _arity(self) -> "Filter":
        wanted = {"between": 2, "in": None}.get(self.op, 1)
        if wanted is not None and len(self.values) != wanted:
            raise ValueError(f"{self.op} needs {wanted} value(s)")
        if any(len(v) > 500 for v in self.values):
            raise ValueError("value too long")
        return self


class TableQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: int = Field(ge=0)
    operation: Literal["sum", "avg", "min", "max", "count", "count_distinct"]
    column: int | None = Field(default=None, ge=1)
    filters: list[Filter] = Field(default_factory=list, max_length=10)
    group_by: int | None = Field(default=None, ge=1)
    order: Literal["value_desc", "value_asc", "key"] = "value_desc"
    limit: int = Field(default=20, ge=1, le=MAX_GROUPS)


def _column(columns: list[dict], index: int) -> dict:
    if index > len(columns):
        raise QueryError("unknown_column", str(index))
    return columns[index - 1]


def _value(column: dict, raw: str) -> Any:
    text = raw.strip()
    if column["type"] == "number":
        try:
            return Decimal(text.replace(",", ".") if "," in text and "." not in text else text)
        except InvalidOperation as exc:
            raise QueryError("invalid_value", f"«{raw}» no es un número") from exc
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            continue
    raise QueryError("invalid_value", f"«{raw}» no es una fecha")


def _condition(columns: list[dict], f: Filter, params: list) -> str:
    col = _column(columns, f.column)
    i, typed = col["index"], col["type"] in ("number", "date") and f.op != "contains"
    if not typed:
        if f.op in ("gt", "ge", "lt", "le", "between"):
            raise QueryError("invalid_filter", f"«{col['name']}» es texto: no admite comparaciones de orden")
        expr = f"lower(trim(c{i}))"
        values = [v.strip().lower() for v in f.values]
    else:
        expr = f"{'n' if col['type'] == 'number' else 'd'}{i}"
        values = [_value(col, v) for v in f.values]
    params.extend(values)
    if f.op == "contains":
        return f"contains({expr}, ?)"
    if f.op == "in":
        return f"{expr} IN ({', '.join('?' * len(values))})"
    if f.op == "between":
        return f"{expr} BETWEEN ? AND ?"
    return f"{expr} {dict(eq='=', ne='<>', gt='>', ge='>=', lt='<', le='<=')[f.op]} ?"


def _aggregate(operation: str, column: dict | None) -> tuple[str, str]:
    """(SQL expression of the value, SQL condition of the rows that take part)."""
    if operation == "count":
        if column is None:
            return "count(*)", "TRUE"
        return "count(*)", f"nullif(trim(c{column['index']}), '') IS NOT NULL"
    if column is None:
        raise QueryError("column_required", operation)
    i = column["index"]
    if operation == "count_distinct":
        return f"count(DISTINCT trim(c{i}))", f"nullif(trim(c{i}), '') IS NOT NULL"
    if column["type"] == "number":
        name = f"n{i}"
    elif column["type"] == "date" and operation in ("min", "max"):
        name = f"d{i}"
    else:
        raise QueryError("not_numeric", f"«{column['name']}» no es una columna numérica")
    function = {"sum": f"sum({name})", "avg": f"sum({name})", "min": f"min({name})", "max": f"max({name})"}[operation]
    return function, f"{name} IS NOT NULL"


def _average(total: Any, count: int) -> str | None:
    if not count:
        return None
    return fmt_value((Decimal(str(total)) / count).quantize(Decimal("1.0000000000")))


def _cells(dataset: dict, column: dict | None, rows: list[int]) -> list[str]:
    letter = column["letter"] if column else column_letter(dataset["col_offset"])
    return [f"{letter}{r}" for r in rows]


def run_query(path: str, dataset: dict, query: TableQuery, *, memory_mib: int = 256, timeout_s: float = 30.0,
              temp_dir: str | None = None) -> dict:
    """``dataset``: the stored record (name, sheet, kind, columns, col_offset, row_count, notes)."""
    import duckdb

    columns = dataset["columns"]
    column = _column(columns, query.column) if query.column else None
    value_sql, takes_part = _aggregate(query.operation, column)
    group = _column(columns, query.group_by) if query.group_by else None
    params: list[Any] = []
    conditions = ["NOT _total"] + [_condition(columns, f, params) for f in query.filters]
    where = " AND ".join(conditions)
    source = "'" + path.replace("'", "''") + "'"
    spill = tempfile.TemporaryDirectory(dir=temp_dir)  # large aggregations spill here, never to the working directory
    con = duckdb.connect()
    timer = threading.Timer(timeout_s, con.interrupt)
    try:
        con.execute(f"SET temp_directory='{spill.name.replace(chr(39), '')}'")
        con.execute(f"SET memory_limit='{int(memory_mib)}MB'")
        con.execute("SET threads=2")
        timer.start()
        matched, used, first, last = con.execute(
            f"SELECT count(*), count(*) FILTER ({takes_part}), min(_row) FILTER ({takes_part}), "
            f"max(_row) FILTER ({takes_part}) FROM {source} WHERE {where}", params).fetchone()
        value = con.execute(f"SELECT {value_sql} FROM {source} WHERE ({where}) AND {takes_part}", params).fetchone()[0]
        result = fmt_value(value)
        if query.operation == "avg":
            result = _average(value, used)
        elif query.operation == "sum" and not used:
            result = None
        sample = [r[0] for r in con.execute(f"SELECT _row FROM {source} WHERE ({where}) AND {takes_part} ORDER BY _row "
                                            f"LIMIT {SAMPLE_CELLS}", params).fetchall()]
        extreme = []
        if query.operation in ("min", "max") and value is not None:
            name = f"{'n' if column['type'] == 'number' else 'd'}{column['index']}"
            extreme = [r[0] for r in con.execute(f"SELECT _row FROM {source} WHERE ({where}) AND {name} = ? ORDER BY _row "
                                                 f"LIMIT 5", [*params, value]).fetchall()]
        groups, total_groups = [], None
        if group is not None:
            key = f"trim(c{group['index']})"
            order = {"value_desc": "v DESC NULLS LAST, k", "value_asc": "v ASC NULLS LAST, k", "key": "k"}[query.order]
            if query.operation == "avg":
                order = order.replace("v ", "(v / nullif(n, 0)) ")
            rows = con.execute(
                f"SELECT {key} AS k, {value_sql} AS v, count(*) AS n, min(_row), max(_row), "
                f"min(_row, 5) FROM {source} WHERE ({where}) AND {takes_part} "
                f"GROUP BY k ORDER BY {order} LIMIT {query.limit}", params).fetchall()
            total_groups = con.execute(f"SELECT count(DISTINCT coalesce({key}, '')) FROM {source} WHERE ({where}) AND "
                                       f"{takes_part}", params).fetchone()[0]
            for k, v, n, lo, hi, some in rows:
                groups.append({"key": k or "", "value": _average(v, n) if query.operation == "avg" else fmt_value(v),
                               "rows": n, "first_row": lo, "last_row": hi, "cells": _cells(dataset, column, some)})
    except duckdb.InterruptException as exc:
        raise QueryError("query_timeout") from exc
    finally:
        timer.cancel()
        con.close()
        spill.cleanup()
    letter = column["letter"] if column else column_letter(dataset["col_offset"])
    warnings = []
    if column is not None and column["invalid"] and query.operation in ("sum", "avg", "min", "max"):
        warnings.append(f"Valores no numéricos de «{column['name']}» no incluidos: {column['invalid']}.")
    if dataset["notes"].get("total_rows"):
        warnings.append(f"Filas de totales excluidas para no sumar dos veces: {dataset['notes']['total_rows']}.")
    if dataset["notes"].get("truncated_cells"):
        warnings.append(f"Celdas fuera de las columnas detectadas, no incluidas: {dataset['notes']['truncated_cells']}.")
    return {"dataset": query.dataset, "name": dataset["name"], "sheet": dataset["sheet"], "kind": dataset["kind"],
            "operation": query.operation,
            "column": None if column is None else {"index": column["index"], "letter": column["letter"], "name": column["name"]},
            "group_by": None if group is None else {"index": group["index"], "letter": group["letter"], "name": group["name"]},
            "filters": [{"column": columns[f.column - 1]["name"], "op": f.op, "values": f.values} for f in query.filters],
            "value": result, "matched_rows": matched, "used_rows": used, "groups": groups, "total_groups": total_groups,
            "citation": {"sheet": dataset["sheet"], "kind": dataset["kind"], "column": letter,
                         "range": f"{letter}{first}:{letter}{last}" if used else None, "first_row": first, "last_row": last,
                         "rows": used, "contiguous": bool(used) and last - first + 1 == used,
                         "cells": _cells(dataset, column, extreme or sample)},
            "warnings": warnings}


def read_rows(path: str, dataset: dict, start: int, limit: int) -> list[dict]:
    """Rows of the source (text exactly as read) from row number ``start``: lets a user check a cited range."""
    import duckdb

    names = ", ".join(f"c{c['index']}" for c in dataset["columns"])
    source = "'" + path.replace("'", "''") + "'"
    con = duckdb.connect()
    try:
        con.execute("SET memory_limit='128MB'")
        rows = con.execute(f"SELECT _row, {names} FROM {source} WHERE _row >= ? ORDER BY _row LIMIT ?", [start, limit]).fetchall()
    finally:
        con.close()
    return [{"row": r[0], "cells": [v or "" for v in r[1:]]} for r in rows]
