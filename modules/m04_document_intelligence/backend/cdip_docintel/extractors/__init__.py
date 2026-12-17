"""Format extractors (CR-0009). Each one is independent: it reads ONE file and writes records into a Sink.

Extractors run only inside the resource-limited worker process (extract_worker.py). Imports of heavy libraries happen
inside each extractor, so a format only loads what it needs. Macros, scripts and embedded objects are never executed.
"""

from __future__ import annotations

from importlib import import_module

# format key (as published by M03 media types) -> extractor module
EXTRACTORS = {"pdf": "pdf", "xlsx": "spreadsheet", "xls": "spreadsheet", "docx": "docx", "pptx": "pptx",
              "csv": "csvfile", "txt": "text", "md": "text", "json": "jsonfile", "xml": "xmlfile"}

FORMAT_BY_MEDIA = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.ms-excel": "xls",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "text/csv": "csv", "text/plain": "txt", "text/markdown": "md", "application/json": "json", "application/xml": "xml",
}


def get(fmt: str):
    return import_module(f"{__name__}.{EXTRACTORS[fmt]}")
