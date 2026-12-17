"""CR-0009: planning calculations from Spanish questions (no language model, no guessing) and formatting the answer."""

from __future__ import annotations

import asyncio

import pytest

from cdip_rag import tables

DATA = {"document_id": "3f2b1c4d-1111-4222-8333-944455556666", "version": 1, "idx": 0, "title": "ventas.xlsx", "sheet": "Ventas",
        "columns": [{"index": 1, "name": "fecha", "type": "date"}, {"index": 2, "name": "región", "type": "text"},
                    {"index": 3, "name": "importe", "type": "number"}, {"index": 4, "name": "unidades", "type": "number"}]}
VALUES = {2: ["Norte", "Sur"]}


async def run(ds, spec):
    if spec["operation"] == "count_distinct":
        return {"value": str(len(VALUES[spec["column"]]))}
    keys = VALUES[spec["group_by"]]
    return {"total_groups": len(keys), "groups": [{"key": k} for k in keys]}


def plan(question, data=DATA):
    return asyncio.run(tables.plan(question, data, run))


@pytest.mark.parametrize("q", ["¿Cuál es la suma del importe?", "promedio de unidades", "¿Cuántas filas hay?",
                               "el importe más alto", "número de regiones distintas"])
def test_calculation_questions_are_detected(q):
    assert tables.is_calculation(q)


def test_ordinary_questions_are_not_calculations():
    assert not tables.is_calculation("¿Qué dice el contrato sobre la confidencialidad?")


def test_operation_column_filters_dates_and_grouping():
    s = plan("Suma del importe de la región Norte en enero de 2026")
    assert (s["operation"], s["column"]) == ("sum", 3)
    assert s["filters"] == [{"column": 2, "op": "eq", "values": ["Norte"]},
                            {"column": 1, "op": "between", "values": ["2026-01-01", "2026-01-31"]}]
    assert plan("media de unidades por región")["group_by"] == 2 and plan("media de unidades por región")["operation"] == "avg"
    assert plan("¿Cuántas unidades se vendieron en Sur y Norte?") == {
        "operation": "sum", "column": 4, "filters": [{"column": 2, "op": "in", "values": ["Norte", "Sur"]}],
        "limit": 20, "order": "value_desc"}
    assert plan("¿Cuántas filas hay en 2026?")["operation"] == "count"
    assert plan("mínimo de la fecha")["column"] == 1
    assert plan("cuántas regiones distintas hay") == {"operation": "count_distinct", "column": 2, "filters": [], "limit": 20,
                                                      "order": "value_desc"}


@pytest.mark.parametrize("question,hint", [
    ("¿Cuál es el total?", "columna"),                                  # two numeric columns: ask, never guess
    ("suma del importe de la región Oeste", "No hay filas con región"),  # unknown value: never the unfiltered total
    ("suma del importe en marzo", "año")])
def test_ambiguity_is_reported_instead_of_guessing(question, hint):
    with pytest.raises(tables.Ambiguous, match=hint):
        plan(question)


def test_dataset_choice():
    other = {**DATA, "idx": 1, "sheet": "Gastos", "columns": [{"index": 1, "name": "gasto", "type": "number"}]}
    assert tables.choose_dataset("suma del gasto", [DATA, other]) is other
    assert tables.choose_dataset("suma de la hoja ventas", [DATA, other]) is DATA
    with pytest.raises(tables.Ambiguous, match="varios"):
        tables.choose_dataset("suma total", [DATA, {**DATA, "idx": 2, "sheet": "Ventas 2"}])


def result(**kw):
    base = {"document_id": DATA["document_id"], "version": 1, "dataset": 0, "sheet": "Ventas", "operation": "sum",
            "column": {"name": "importe"}, "group_by": None, "filters": [{"column": "región", "op": "eq", "values": ["Norte"]}],
            "value": "1236.85", "groups": [], "total_groups": None, "warnings": ["Se han excluido 1 filas de totales."],
            "citation": {"column": "C", "range": "C2:C5", "rows": 3, "cells": ["C2", "C3", "C5"]}}
    return {**base, **kw}


def test_answer_and_citation_state_value_range_cells_and_filters():
    text = tables.answer(result(), DATA)
    for part in ("**Suma de «importe»: 1.236,85** [1]", "hoja «Ventas»", "rango C2:C5", "región = Norte", "C2, C3, C5",
                 "Aviso", "no lo ha generado el modelo"):
        assert part in text
    cit = tables.citation(result(), DATA)
    assert cit["locator"] == {"kind": "sheet", "sheet": "Ventas", "cells": ["C2", "C3", "C5"], "range": "C2:C5"}
    assert cit["page"] == 1 and cit["href"].endswith("version=1&pagina=1")
    grouped = tables.answer(result(group_by={"name": "región"}, total_groups=2,
                                   groups=[{"key": "Sur", "value": "1234567.5", "rows": 2, "cells": ["C3"]}]), DATA)
    assert "| Sur | 1.234.567,5 | 2 | C3 |" in grouped
    assert tables.number_es("2026-01-02") == "02/01/2026" and tables.number_es("-0.5") == "-0,5"


def test_high_cardinality_columns_filter_only_by_an_explicit_code_and_never_ignore_one():
    data = {**DATA, "columns": [{"index": 1, "name": "cuenta", "type": "text"}, {"index": 2, "name": "saldo", "type": "number"}]}

    async def many(ds, spec):
        assert spec["operation"] == "count_distinct"  # no grouping over thousands of values
        return {"value": "5000"}

    spec = asyncio.run(tables.plan("suma del saldo de la cuenta CTA00012", data, many))
    assert spec["filters"] == [{"column": 1, "op": "eq", "values": ["CTA00012"]}]
    assert asyncio.run(tables.plan("suma del saldo", data, many))["filters"] == []
    with pytest.raises(tables.Ambiguous, match="cta00012"):  # never the unfiltered total
        asyncio.run(tables.plan("suma del saldo de CTA00012", data, many))
