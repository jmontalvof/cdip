"""CSV extractor: encoding and delimiter are detected on the first block; rows are streamed into one dataset."""

from __future__ import annotations

import csv
import os

from .common import ExtractionError, Sink, decode_reader, progress
from ..tabular import DatasetWriter, emit_dataset

DELIMITERS = ",;\t|"


def sniff_delimiter(sample: str) -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=DELIMITERS).delimiter
    except csv.Error:
        first = sample.splitlines()[0] if sample else ""
        return max(DELIMITERS, key=first.count) if any(d in first for d in DELIMITERS) else ","


def extract(sink: Sink, args) -> dict:
    size = os.path.getsize(args.input)
    encoding = decode_reader(args.input)
    with open(args.input, encoding=encoding, errors="replace", newline="") as fh:
        delimiter = sniff_delimiter(fh.read(64 * 1024))
        fh.seek(0)
        csv.field_size_limit(4 * 1024 * 1024)
        writer = DatasetWriter(0, args.name, None, "records", args.datasets, decimal_comma=delimiter == ";",
                               memory_mib=args.memory_mib // 4)
        read = 0
        try:
            for number, row in enumerate(csv.reader(fh, delimiter=delimiter), start=1):
                read += sum(map(len, row)) + len(row)
                writer.add(number, [c.strip() for c in row])
                if number % 100000 == 0:
                    progress(min(read, size), size, f"fila {number}")
        except csv.Error as exc:
            raise ExtractionError("malformed", str(exc)[:200]) from exc
    progress(size, size, "analizando columnas")
    record = emit_dataset(sink, writer, args.chunk)
    return {"page_count": 1, "metadata": {"encoding": encoding, "delimiter": delimiter,
                                          "rows": record["row_count"] if record else 0, "datasets": 1 if record else 0}}
