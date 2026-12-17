"""XML extractor (defusedxml: no DTD, entities or external resources). Repeated flat records under the root become a
dataset; any other document is flattened into "path: value" lines. Elements are released as they are processed."""

from __future__ import annotations

import os

from .common import ExtractionError, Sink, progress
from .jsonfile import MAX_COLUMNS, PathLines
from ..tabular import DatasetWriter, emit_dataset

PROBE = 200


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _iter_children(path: str):
    """(root, child) for each direct child of the root; the child is complete and released afterwards."""
    from defusedxml import ElementTree as DET

    depth, root, children = 0, None, 0
    for event, el in DET.iterparse(path, events=("start", "end"), forbid_dtd=True):
        if event == "start":
            root = el if root is None else root
            depth += 1
            continue
        depth -= 1
        if depth == 1:
            children += 1
            yield root, el
            root.clear()
        elif depth == 0 and not children:
            yield None, el  # a document with no children


def _record(el) -> dict[str, str] | None:
    """A flat record: attributes plus leaf children with distinct names."""
    out = {f"@{_local(k)}": v for k, v in el.attrib.items()}
    for child in el:
        name = _local(child.tag)
        if len(child) or name in out:
            return None
        out[name] = (child.text or "").strip()
    return out or None


def _walk(el, path: str, lines: PathLines, depth: int = 0) -> None:
    if depth > 64:
        raise ExtractionError("malformed", "XML anidado en exceso")
    for k, v in el.attrib.items():
        lines.add(f"{path}/@{_local(k)}", v)
    text = (el.text or "").strip()
    if text:
        lines.add(path, text)
    seen: dict[str, int] = {}
    for child in el:
        name = _local(child.tag)
        seen[name] = seen.get(name, 0) + 1
        _walk(child, f"{path}/{name}[{seen[name]}]", lines, depth + 1)


def _probe_columns(path: str) -> list[str]:
    """Columns when the first children of the root are records of one kind; otherwise an empty list."""
    tag, columns, n = None, {}, 0
    for root, el in _iter_children(path):
        record = _record(el) if root is not None else None
        if record is None or (tag is not None and el.tag != tag):
            return []
        tag = el.tag
        columns.update(dict.fromkeys(record))
        n += 1
        if n >= PROBE:
            break
    return list(columns)[:MAX_COLUMNS] if n >= 2 else []


def extract(sink: Sink, args) -> dict:
    size = os.path.getsize(args.input)
    lines = PathLines(sink, args.chunk)
    try:
        columns = _probe_columns(args.input)
        writer, record, count = None, None, 0
        if columns:
            writer = DatasetWriter(0, args.name, None, "records", args.datasets, columns=columns,
                                   memory_mib=args.memory_mib // 4)
        for root, el in _iter_children(args.input):
            count += 1
            row = _record(el) if writer is not None else None
            if row is not None:
                writer.add(count, [row.get(c, "") for c in columns])
            else:
                base = f"/{_local(root.tag)}/{_local(el.tag)}[{count}]" if root is not None else f"/{_local(el.tag)}"
                _walk(el, base, lines)
            if count % 20000 == 0:
                progress(min(count, size), size, f"elemento {count}")
        if writer is not None:
            record = emit_dataset(sink, writer, args.chunk)
    except ExtractionError:
        raise
    except Exception as exc:  # parse errors and forbidden constructs (DTD, entities)
        raise ExtractionError("malformed", type(exc).__name__) from exc
    lines.flush()
    progress(size, size, "extrayendo texto")
    return {"page_count": max(1, lines.unit - 1), "metadata": {"elements": count, "datasets": 1 if record else 0}}
