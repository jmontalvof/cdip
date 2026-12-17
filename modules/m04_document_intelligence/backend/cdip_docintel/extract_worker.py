"""Extraction worker, run as a resource-limited CHILD process by the job runner (never in the service process).

    python -m cdip_docintel.extract_worker <input> <output.ndjson> --format <fmt> [options]

- Reads a verified copy of the file from M03 and never writes to it. Nothing inside a file is executed.
- Dispatches to the extractor of the format (extractors/); each writes records to the output as it advances.
- Progress lines "PROGRESS <done> <total> <stage>" on stdout. The LAST output line is always the summary:
  {"t": "end", "ok": true, "page_count": n, ...} or {"t": "end", "ok": false, "reason": ..., "detail": ...}.
"""

from __future__ import annotations

import argparse
import sys
import time

from . import extractors
from .extractors.common import ExtractionError, Sink


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input"); ap.add_argument("output")
    ap.add_argument("--format", default="pdf", choices=sorted(extractors.EXTRACTORS))
    ap.add_argument("--name", default="documento")
    ap.add_argument("--lang", default="spa+eng"); ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--min-chars", type=int, default=25); ap.add_argument("--ocr", type=int, default=1)
    ap.add_argument("--page-timeout", type=float, default=120.0); ap.add_argument("--max-pages", type=int, default=0)
    ap.add_argument("--chunk", type=int, default=900); ap.add_argument("--overlap", type=int, default=150)
    ap.add_argument("--workdir", default=None); ap.add_argument("--datasets", default=None)
    ap.add_argument("--memory-mib", type=int, default=1536)
    args = ap.parse_args()
    started = time.monotonic()
    with open(args.output, "w", encoding="utf-8") as fh:
        sink = Sink(fh)
        try:
            summary = extractors.get(args.format).extract(sink, args)
            sink.emit("end", ok=True, chunk_count=sink.chunks, duration_s=round(time.monotonic() - started, 2), **summary)
        except ExtractionError as exc:
            sink.emit("end", ok=False, reason=exc.reason, detail=exc.detail)
        except MemoryError:
            sink.emit("end", ok=False, reason="resources", detail="memoria insuficiente para procesar el documento")
        except Exception as exc:  # malformed structures inside the parsing libraries
            sink.emit("end", ok=False, reason="malformed", detail=f"{type(exc).__name__}: {str(exc)[:200]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
