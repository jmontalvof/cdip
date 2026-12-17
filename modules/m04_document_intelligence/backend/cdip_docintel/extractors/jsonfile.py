"""JSON extractor. A top-level array is decoded element by element (bounded memory); an array of flat objects becomes a
dataset. Any other document is flattened into "path: value" lines (limited size: it has to be decoded as a whole)."""

from __future__ import annotations

import json
import os

from .common import ExtractionError, Sink, chunk_blocks, decode_reader, lines_of, progress
from ..tabular import DatasetWriter, emit_dataset

MAX_WHOLE_BYTES = 64 * 1024 * 1024
MAX_COLUMNS = 200
LINES_PER_UNIT = 200
BLOCK = 1024 * 1024


def iter_array(fh):
    """Elements of a top-level JSON array, decoded incrementally."""
    decoder = json.JSONDecoder()
    buf = fh.read(BLOCK).lstrip("\ufeff \t\r\n")[1:]  # drop the opening bracket
    eof = False
    while True:
        buf = buf.lstrip(" \t\r\n,")
        if buf.startswith("]"):
            return
        try:
            value, end = decoder.raw_decode(buf)
            if end == len(buf) and not eof:  # a number may continue in the next block
                raise json.JSONDecodeError("incomplete", buf, end)
        except json.JSONDecodeError as exc:
            more = fh.read(max(BLOCK, len(buf)))
            if not more:
                if eof:
                    raise ExtractionError("malformed", f"JSON no válido: {exc.msg}") from exc
                eof = True
            buf += more
            continue
        yield value
        buf = buf[end:]


def flatten(value, path: str = "$", depth: int = 0):
    if depth > 64:
        raise ExtractionError("malformed", "JSON anidado en exceso")
    if isinstance(value, dict):
        for k, v in value.items():
            yield from flatten(v, f"{path}.{k}", depth + 1)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from flatten(v, f"{path}[{i}]", depth + 1)
    else:
        yield path, value


def cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)[:2000]
    return str(value).strip()


class PathLines:
    """Collects "path: value" lines into units and chunks."""

    def __init__(self, sink: Sink, chunk_chars: int):
        self.sink, self.chunk_chars = sink, chunk_chars
        self.unit, self.block, self.count = 1, [], 0

    def add(self, path: str, value) -> None:
        self.count += 1
        self.block.append((self.count, f"{path}: {cell(value)}"[:4000]))
        if len(self.block) >= LINES_PER_UNIT:
            self.flush()

    def flush(self) -> None:
        if not self.block:
            return
        paths = {n: t.split(": ", 1)[0] for n, t in self.block}
        self.sink.unit(self.unit, "path", lines_of(t for _, t in self.block))
        chunk_blocks(self.sink, self.unit, self.block, "path", self.chunk_chars,
                     lambda a, b: {"kind": "path", "path": paths[a], "path_end": paths[b]})
        self.unit, self.block = self.unit + 1, []


def extract(sink: Sink, args) -> dict:
    size = os.path.getsize(args.input)
    encoding = decode_reader(args.input)
    lines = PathLines(sink, args.chunk)
    with open(args.input, encoding=encoding, errors="replace") as fh:
        head = fh.read(64).lstrip("\ufeff \t\r\n")
        fh.seek(0)
        if head.startswith("["):
            writer, columns, records = None, None, 0
            for index, item in enumerate(iter_array(fh), start=1):
                if columns is None:
                    columns = list(item)[:MAX_COLUMNS] if isinstance(item, dict) else []
                    if columns:
                        writer = DatasetWriter(0, args.name, None, "records", args.datasets, columns=columns,
                                               memory_mib=args.memory_mib // 4)
                if writer is not None:
                    row = item if isinstance(item, dict) else {}
                    writer.add(index, [cell(row.get(c)) for c in columns])
                    writer.truncated += len([k for k in row if k not in columns])
                else:
                    for path, value in flatten(item, f"$[{index - 1}]"):
                        lines.add(path, value)
                records = index
                if index % 50000 == 0:
                    progress(min(fh.buffer.tell(), size), size, f"elemento {index}")
            record = emit_dataset(sink, writer, args.chunk) if writer is not None else None
            lines.flush()
            progress(size, size, "extrayendo datos")
            return {"page_count": max(1, lines.unit - 1),
                    "metadata": {"records": records, "datasets": 1 if record else 0}}
        if size > MAX_WHOLE_BYTES:
            raise ExtractionError("resources", "un objeto JSON tan grande no puede procesarse; usa un array de registros")
        try:
            value = json.load(fh)
        except (ValueError, RecursionError) as exc:
            raise ExtractionError("malformed", type(exc).__name__) from exc
    for path, leaf in flatten(value):
        lines.add(path, leaf)
    lines.flush()
    progress(size, size, "extrayendo texto")
    return {"page_count": max(1, lines.unit - 1), "metadata": {"values": lines.count, "datasets": 0}}
