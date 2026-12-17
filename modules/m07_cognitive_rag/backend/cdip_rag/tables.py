"""Deterministic planning of calculations over structured data (CR-0009, ADR-027).

The language model never computes anything. A question that asks for a calculation is turned into a structured query
(contract docintel.table-query) using only the dataset schema and the REAL values of its columns; M04 executes it over
all the rows and returns the exact cells. When the question does not identify the column or the filter without doubt,
the user is asked instead of guessing. The answer always states the operation, filters and range used.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import date, timedelta
from typing import Any, Awaitable, Callable

NS_CALC = uuid.UUID("b7c6a0d4-35c0-4f0e-9a0a-9c3b1f0e7d11")
MAX_VALUES = 200
CALC = re.compile(r"\b(sum\w*|total\w*|promedio|media|maxim[oa]|minim[oa]|mayor|menor|mas alt[oa]|mas baj[oa]|cuant[oa]s?|"
                  r"numero de|recuento|distint[oa]s|diferentes)\b")
MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre")
NAMES = {"sum": "Suma", "avg": "Media", "min": "Mínimo", "max": "Máximo", "count": "Recuento de filas",
         "count_distinct": "Valores distintos"}

Query = Callable[[dict, dict], Awaitable[dict]]  # (dataset, spec) -> table result


class Ambiguous(Exception):
    """The question cannot be answered without guessing; the message explains what is missing."""


def plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def is_calculation(question: str) -> bool:
    return bool(CALC.search(plain(question)))


def _forms(name: str) -> list[str]:
    base = plain(name).strip().strip("@")
    forms = {base, base.replace("_", " ")}
    for f in list(forms):
        forms |= {f + "s", f + "es"}
        if f.endswith("es"):
            forms.add(f[:-2])
        if f.endswith("s"):
            forms.add(f[:-1])
    return [f for f in forms if len(f) >= 2]


def _mentions(question: str, phrase: str) -> int:
    """Position of the phrase as whole words, or -1."""
    m = re.search(rf"(?<![\w]){re.escape(phrase)}(?![\w])", question)
    return m.start() if m else -1


def named_columns(question: str, columns: list[dict]) -> list[dict]:
    return [c for c in columns if any(_mentions(question, f) >= 0 for f in _forms(c["name"]))]


def operation_of(question: str) -> str:
    has = lambda rx: re.search(rf"\b({rx})\b", question) is not None
    counting = has(r"cuant[oa]s?|numero de|recuento")
    if has(r"distint[oa]s|diferentes"):
        return "count_distinct"
    if has(r"promedio|media"):
        return "avg"
    if has(r"maxim[oa]|mayor|mas alt[oa]"):
        return "max"
    if has(r"minim[oa]|menor|mas baj[oa]"):
        return "min"
    if counting and not has(r"sum\w*"):
        return "count"
    return "sum"


def date_range(question: str) -> tuple[str, str] | None:
    found = re.findall(r"\b(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})\b", question)
    if len(found) == 2:
        return found[0], found[1]
    for number, month in enumerate(MONTHS, start=1):
        m = re.search(rf"\b{month}\b(?:\s+(?:de|del)?\s*((?:19|20)\d\d))?", question)
        if m:
            if not m.group(1):
                raise Ambiguous(f"Indica el año de «{month}» para poder filtrar por fecha.")
            year = int(m.group(1))
            last = date(year + (number == 12), number % 12 + 1, 1) - timedelta(days=1)
            return f"{year}-{number:02d}-01", last.isoformat()
    m = re.search(r"\b(?:en|durante|del ano|el ano|ano)\s+((?:19|20)\d\d)\b", question)
    return (f"{m.group(1)}-01-01", f"{m.group(1)}-12-31") if m else None


def choose_dataset(question: str, datasets: list[dict]) -> dict:
    def score(d: dict) -> int:
        s = 2 * len(named_columns(question, d["columns"]))
        label = plain(d.get("sheet") or "")
        return s + (5 if label and _mentions(question, label) >= 0 else 0)

    ranked = sorted(datasets, key=score, reverse=True)
    if len(ranked) == 1 or score(ranked[0]) > score(ranked[1]):
        return ranked[0]
    options = "; ".join(f"«{d['title']}»" + (f" hoja «{d['sheet']}»" if d.get("sheet") else "") for d in ranked[:6])
    raise Ambiguous(f"Hay varios conjuntos de datos posibles ({options}). Indica el documento o la hoja.")


def _group_column(question: str, columns: list[dict]) -> dict | None:
    for m in re.finditer(r"\b(?:por|para cada|en cada|de cada|segun)\s+((?:\w+\s?){1,3})", question):
        tail = m.group(1)
        for c in columns:
            if any(tail == f or tail.startswith(f + " ") or tail.rstrip() == f for f in _forms(c["name"])):
                return c
    return None


def _explicit_value(question: str, column: str) -> str | None:
    """The code written after the column name («cuenta CTA00012»), with the user's own capitalisation."""
    for form in _forms(column):
        m = re.search(rf"(?<![\w]){re.escape(form)}\s+(?:=\s*|es\s+|número\s+|«|\")?([\w-]*\d[\w-]*)", plain(question))
        if m:
            start, end = m.span(1)
            return question[start:end] if len(plain(question)) == len(question) else m.group(1)
    return None


def _require_codes_used(question: str, filters: list[dict], columns: list[dict]) -> None:
    """A code such as «PED000123» that no filter took into account must never be silently ignored."""
    used = " ".join(plain(v) for f in filters for v in f["values"]) + " " + " ".join(plain(c["name"]) for c in columns)
    for token in re.findall(r"(?<![\w-])(?=[\w-]*[a-z])(?=[\w-]*\d)[\w-]{3,}", question):
        if token not in used:
            raise Ambiguous(f"Indica en qué columna buscar «{token}», por ejemplo «{columns[0]['name']} {token}».")


async def plan(question: str, dataset: dict, run: Query) -> dict:
    """Structured query for this dataset, or Ambiguous."""
    q = plain(question)
    columns = dataset["columns"]
    operation = operation_of(q)
    group = _group_column(q, columns)
    named = [c for c in named_columns(q, columns) if c is not group]
    numeric = [c for c in columns if c["type"] == "number" and c is not group]
    column = None
    if operation == "count" and any(c["type"] == "number" for c in named) and not re.search(r"\b(filas|registros|veces)\b", q):
        operation = "sum"  # «cuántas unidades» asks for the sum of the column «unidades»
    if operation in ("sum", "avg", "min", "max"):
        kinds = ("number", "date") if operation in ("min", "max") else ("number",)
        wanted = [c for c in named if c["type"] in kinds] or (numeric if len(numeric) == 1 else [])
        if len(wanted) != 1:
            options = ", ".join(f"«{c['name']}»" for c in numeric) or "ninguna"
            raise Ambiguous(f"Indica sobre qué columna quieres calcular. Columnas numéricas disponibles: {options}.")
        column = wanted[0]
    elif operation == "count_distinct":
        if len(named) != 1:
            raise Ambiguous("Indica de qué columna quieres contar los valores distintos: "
                            + ", ".join(f"«{c['name']}»" for c in columns) + ".")
        column = named[0]

    filters: list[dict] = []
    for c in columns:
        if c["type"] != "text" or c is group or c is column:
            continue
        distinct = int((await run(dataset, {"operation": "count_distinct", "column": c["index"]}))["value"] or 0)
        if distinct > MAX_VALUES:  # too many values to recognise by name: only an explicit «columna valor» filters
            value = _explicit_value(question, c["name"])
            if value:
                filters.append({"column": c["index"], "op": "eq", "values": [value]})
            continue
        values = await run(dataset, {"operation": "count", "group_by": c["index"], "limit": MAX_VALUES, "order": "key"})
        keys = [g["key"] for g in values["groups"] if len(g["key"]) >= 2]
        found = [k for k in keys if _mentions(q, plain(k)) >= 0]
        if found:
            filters.append({"column": c["index"], "op": "in" if len(found) > 1 else "eq", "values": found[:50]})
            continue
        # «región Oeste» when there is no such value: never answer with the unfiltered total
        for f in _forms(c["name"]):
            m = re.search(rf"(?<![\w]){re.escape(f)}\s+(?:=\s*|es\s+|de\s+|«|\")?([\w-]{{2,}})", q)
            if m and m.group(1) not in ("y", "en", "con", "para", "por", "del", "la", "el", "que", "se", "de"):
                if not any(_mentions(m.group(1), form) >= 0 for other in columns for form in _forms(other["name"])):
                    some = ", ".join(keys[:8])
                    raise Ambiguous(f"No hay filas con {c['name']} «{m.group(1)}». Valores existentes: {some}.")
    _require_codes_used(q, filters, columns)
    wanted_range = date_range(q)
    if wanted_range:
        dates = [c for c in columns if c["type"] == "date"]
        dates = [c for c in dates if c in named] or dates
        if len(dates) != 1:
            raise Ambiguous("No puedo aplicar el filtro de fechas: indica la columna de fecha." if dates
                            else "Estos datos no tienen ninguna columna de fecha para filtrar.")
        filters.append({"column": dates[0]["index"], "op": "between", "values": list(wanted_range)})
    spec: dict[str, Any] = {"operation": operation, "filters": filters, "limit": 20,
                            "order": "value_asc" if operation == "min" else "value_desc"}
    if column is not None:
        spec["column"] = column["index"]
    if group is not None:
        spec["group_by"] = group["index"]
    return spec


def number_es(value: str | None) -> str:
    if value is None:
        return "sin datos"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", value):
        return f"{value[8:10]}/{value[5:7]}/{value[:4]}{value[10:]}"
    m = re.fullmatch(r"(-?)(\d+)(?:\.(\d+))?", value)
    if not m:
        return value
    sign, whole, decimals = m.groups()
    grouped = f"{int(whole):,}".replace(",", ".")
    return sign + grouped + (f",{decimals}" if decimals else "")


def _describe_filter(f: dict) -> str:
    values = [number_es(v) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else v for v in f["values"]]
    if f["op"] == "between":
        return f"{f['column']} entre {values[0]} y {values[1]}"
    return f"{f['column']} = {' o '.join(values)}"


def answer(result: dict, dataset: dict) -> str:
    """The calculation in Spanish, with the range and cells it comes from. [1] is the citation of the dataset."""
    cit = result["citation"]
    column = result["column"]
    what = NAMES[result["operation"]] + (f" de «{column['name']}»" if column else "")
    where = f"hoja «{result['sheet']}»" if result["sheet"] else "registros"
    lines = []
    if result["group_by"]:
        group = result["group_by"]["name"]
        lines.append(f"{what} por «{group}» [1]:")
        lines.append("")
        lines.append(f"| {group} | {NAMES[result['operation']]} | Filas | Primeras celdas |")
        lines.append("|---|---|---|---|")
        for g in result["groups"]:
            key = (g["key"] or "(vacío)").replace("|", "/")
            lines.append(f"| {key} | {number_es(g['value'])} | {g['rows']} | {', '.join(g['cells'][:3])} |")
        lines.append("")
        if result["total_groups"] and result["total_groups"] > len(result["groups"]):
            lines.append(f"Se muestran {len(result['groups'])} de {result['total_groups']} grupos.")
    value = number_es(result["value"])
    lines.append(f"**{what}: {value}** [1]" if not result["group_by"] else f"Total del conjunto: **{value}**")
    lines.append("")
    span = f", rango {cit['range']}" if cit["range"] else ""
    lines.append(f"- Origen: {where} de «{dataset['title']}», columna {cit['column']}{span} ({cit['rows']} filas usadas)")
    lines.append("- Filtros: " + ("; ".join(_describe_filter(f) for f in result["filters"]) or "ninguno (todas las filas)"))
    if result["operation"] in ("min", "max") and cit["cells"]:
        lines.append(f"- Celdas con ese valor: {', '.join(cit['cells'])}")
    elif cit["cells"] and not result["group_by"]:
        more = "…" if cit["rows"] > len(cit["cells"]) else ""
        lines.append(f"- Celdas: {', '.join(cit['cells'])}{more}")
    lines += [f"- Aviso: {w}" for w in result["warnings"]]
    lines.append("")
    lines.append("Cálculo exacto sobre todos los datos; no lo ha generado el modelo de lenguaje.")
    return "\n".join(lines)


def citation(result: dict, dataset: dict) -> dict:
    cit = result["citation"]
    doc, version, page = result["document_id"], result["version"], result["dataset"] + 1
    locator = {"kind": "sheet" if result["sheet"] else "records", "sheet": result["sheet"], "cells": cit["cells"]}
    if cit["range"]:
        locator["range"] = cit["range"]
    excerpt = (f"{NAMES[result['operation']]}: {number_es(result['value'])} · "
               f"{result['sheet'] or 'registros'} {cit['range'] or ''}").strip()
    return {"n": 1, "document_id": doc, "title": dataset["title"], "version": version, "page": page,
            "chunk_id": str(uuid.uuid5(NS_CALC, f"{doc}:{version}:{page}:{cit['range']}:{result['value']}")),
            "bbox": [0, 0, 0, 0], "excerpt": excerpt[:300], "locator": locator,
            "href": f"/documentos/{doc}?version={version}&pagina={page}"}
