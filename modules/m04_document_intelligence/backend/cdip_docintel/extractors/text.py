"""TXT and Markdown extractor: streamed line by line. A unit is a block of lines; Markdown headings name sections."""

from __future__ import annotations

import os
import re

from .common import Sink, chunk_blocks, decode_reader, lines_of, progress

LINES_PER_UNIT = 200
MD_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*$")


def extract(sink: Sink, args) -> dict:
    size = os.path.getsize(args.input)
    encoding = decode_reader(args.input)
    markdown = args.format == "md"
    unit, block, section, read, line_no = 1, [], "", 0, 0

    def flush():
        nonlocal unit, block
        if not block:
            return
        sink.unit(unit, "lines", lines_of(t for _, t in block))
        chunk_blocks(sink, unit, block, "lines", args.chunk,
                     lambda a, b: {"kind": "lines", "line_start": a, "line_end": b}, section)
        unit, block = unit + 1, []
        progress(min(read, size), size, "extrayendo texto")

    with open(args.input, encoding=encoding, errors="replace", newline=None) as fh:
        for line in fh:
            line_no += 1
            read += len(line)
            text = line.rstrip("\n")
            heading = MD_HEADING.match(text) if markdown else None
            if heading:
                flush()
                section = heading.group(1)[:200]
                sink.emit("outline", page=unit, text=section)
            if text.strip():
                block.append((line_no, text))
            if len(block) >= LINES_PER_UNIT:
                flush()
    flush()
    progress(size, size, "extrayendo texto")
    return {"page_count": max(1, unit - 1), "metadata": {"encoding": encoding, "lines": line_no}}
