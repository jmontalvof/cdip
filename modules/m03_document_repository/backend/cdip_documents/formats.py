"""Accepted file formats (CR-0009, ADR-028). The format is decided by the file name extension and then CONFIRMED
by content in the sandboxed checkers (pdfcheck.py for PDF, filecheck.py for the rest): a renamed file is rejected."""

from __future__ import annotations

FORMATS: dict[str, dict[str, str]] = {
    "pdf": {"media_type": "application/pdf", "label": "PDF"},
    "xlsx": {"media_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "label": "Excel (XLSX)"},
    "xls": {"media_type": "application/vnd.ms-excel", "label": "Excel 97-2003 (XLS)"},
    "docx": {"media_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "label": "Word (DOCX)"},
    "pptx": {"media_type": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
             "label": "PowerPoint (PPTX)"},
    "csv": {"media_type": "text/csv", "label": "CSV"},
    "txt": {"media_type": "text/plain", "label": "Texto (TXT)"},
    "md": {"media_type": "text/markdown", "label": "Markdown (MD)"},
    "json": {"media_type": "application/json", "label": "JSON"},
    "xml": {"media_type": "application/xml", "label": "XML"},
}
EXTENSIONS = {"pdf": "pdf", "xlsx": "xlsx", "xls": "xls", "docx": "docx", "pptx": "pptx", "csv": "csv", "txt": "txt",
              "md": "md", "markdown": "md", "json": "json", "xml": "xml"}
MEDIA_TYPES = tuple(f["media_type"] for f in FORMATS.values())
FORMAT_BY_MEDIA = {f["media_type"]: k for k, f in FORMATS.items()}


def format_of(filename: str) -> str | None:
    """Format key from the (sanitised) file name, or None when the extension is not accepted."""
    name = (filename or "").rsplit("/", 1)[-1]
    if "." not in name:
        return None
    return EXTENSIONS.get(name.rsplit(".", 1)[-1].lower())


def media_type(fmt: str) -> str:
    return FORMATS[fmt]["media_type"]
