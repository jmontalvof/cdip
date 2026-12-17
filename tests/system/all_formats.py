"""Every accepted format through the DEPLOYED platform: upload, processing, extracted text, datasets and their rows.
Run by scripts/formats_test.sh with a laboratory user (deactivated at the end). Standard library only."""

import json
import sys
from pathlib import Path

from massive_files import BASE, call, j, lab_session, upload, wait_ready

MARKERS = {"pdf": "ALFA", "xlsx": "BRAVO", "xls": "CHARLIE", "docx": "DELTA", "pptx": "ECHO", "csv": "FOXTROT",
           "txt": "GOLF", "md": "HOTEL", "json": "INDIA", "xml": "JULIETT"}
TABULAR = ("xlsx", "xls", "csv", "json", "xml")


def main() -> int:
    opener, disable = lab_session()
    documents, results = [], {}
    try:
        for fmt, marker in MARKERS.items():
            try:
                doc = upload(opener, Path("/files") / f"muestra.{fmt}", False)["id"]
                documents.append(doc)
                wait_ready(opener, doc, 600)
                base = f"{BASE}/api/v2/content/documents/{doc}/versions/1"
                text = " ".join(p["text"] for p in j(opener, "GET", f"{base}/pages")["items"])
                assert marker in text, text[:200]
                if fmt in TABULAR:
                    dataset = j(opener, "GET", f"{base}/datasets")["items"][0]
                    amounts = next(c for c in dataset["columns"] if c["name"] == "importe")
                    assert amounts["type"] == "number" and amounts["sum"] == "12.5", amounts
                    rows = j(opener, "GET", f"{base}/datasets/0/rows?start=0&limit=5")["rows"]
                    assert any(marker in r["cells"] for r in rows), rows
                results[fmt] = "PASS"
            except AssertionError as exc:
                results[fmt] = f"FAIL: {str(exc)[:300]}"
            print(fmt, results[fmt], flush=True)
    finally:
        for doc in documents:
            call(opener, "DELETE", f"{BASE}/api/v2/files/documents/{doc}")
        disable()
        Path("/out/formats.json").write_text(json.dumps(results, indent=1))
    return 0 if results and all(v == "PASS" for v in results.values()) and len(results) == len(MARKERS) else 1


if __name__ == "__main__":
    sys.exit(main())
