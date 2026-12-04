"""Synthetic PDF corpus for M03 tests. Every file is generated here: no real or third-party documents are used.

``build_pdf`` writes a structurally valid PDF (correct xref offsets) from raw object bodies, so tests can craft
benign documents, documents with active content (JavaScript, launch actions, embedded files) and hostile inputs.
"""

from __future__ import annotations

import io
import zlib
import zipfile

from pypdf import PdfWriter


def build_pdf(objects: list[bytes], root: int = 1, version: str = "1.7", trailer_extra: bytes = b"") -> bytes:
    out = io.BytesIO()
    out.write(f"%PDF-{version}\n%\xe2\xe3\xcf\xd3\n".encode("latin-1"))
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root {root} 0 R ".encode() + trailer_extra +
              f">>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def _pages(n: int, first_obj: int = 2) -> list[bytes]:
    kids = " ".join(f"{first_obj + 1 + i} 0 R" for i in range(n))
    objs = [f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode()]
    objs += [f"<< /Type /Page /Parent {first_obj} 0 R /MediaBox [0 0 595 842] >>".encode() for _ in range(n)]
    return objs


def valid_pdf(pages: int = 1, marker: str = "") -> bytes:
    """Benign PDF; ``marker`` makes the content unique (different sha256) without changing its structure."""
    catalog = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs = [catalog] + _pages(pages)
    if marker:
        objs.append(f"<< /CDIPTestMarker ({marker}) >>".encode())
    return build_pdf(objs)


def javascript_pdf() -> bytes:
    objs = [b"<< /Type /Catalog /Pages 2 0 R /OpenAction 4 0 R /Names << /JavaScript 5 0 R >> >>"] + _pages(1)
    objs += [b"<< /Type /Action /S /JavaScript /JS (app.alert\\('cdip-test'\\);) >>",
             b"<< /Names [(x) 4 0 R] >>"]
    return build_pdf(objs)


def launch_and_embedded_pdf() -> bytes:
    objs = [b"<< /Type /Catalog /Pages 2 0 R /AA << /O 4 0 R >> /Names << /EmbeddedFiles 5 0 R >> >>"] + _pages(1)
    objs += [b"<< /Type /Action /S /Launch /F (calc.exe) >>",
             b"<< /Names [(a.txt) 6 0 R] >>",
             b"<< /Type /Filespec /F (a.txt) /EF << /F 7 0 R >> >>",
             b"<< /Type /EmbeddedFile /Length 4 >>\nstream\ntest\nendstream"]
    return build_pdf(objs)


def encrypted_pdf() -> bytes:
    w = PdfWriter()
    w.add_blank_page(200, 200)
    w.encrypt(user_password="cdip-user", owner_password="cdip-owner")
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def zero_pages_pdf() -> bytes:
    return build_pdf([b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [] /Count 0 >>"])


def not_a_pdf() -> bytes:
    return b"Esto no es un PDF aunque el fichero se llame documento.pdf\n" * 10


def renamed_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("informe.txt", "contenido")
    return buf.getvalue()


def truncated_pdf() -> bytes:
    data = valid_pdf(3)
    return data[: len(data) // 2]


def zip_polyglot_pdf() -> bytes:
    return valid_pdf(1) + renamed_zip()


def prefix_polyglot_pdf() -> bytes:
    return b"<html><script>alert(1)</script></html>\n" + valid_pdf(1)


def garbage_with_markers() -> bytes:
    return b"%PDF-1.7\n" + b"\x00\x01basura" * 5000 + b"\n%%EOF\n"


def decompression_bomb_pdf(inflated_mib: int = 1024) -> bytes:
    """A content stream that inflates to ``inflated_mib`` MiB (compressed to ~1 MiB)."""
    raw = zlib.compress(b"\x00" * (inflated_mib * 1024 * 1024), 9)
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R >>",
            f"<< /Length {len(raw)} /Filter /FlateDecode >>\nstream\n".encode() + raw + b"\nendstream"]
    return build_pdf(objs)


def large_valid_pdf(target_bytes: int, marker: str = "large") -> bytes:
    """Valid PDF of roughly ``target_bytes`` (an uncompressed padding stream) for streaming/size tests."""
    head = valid_pdf(1, marker)
    pad = max(0, target_bytes - len(head) - 200)
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>"] + _pages(1)
    objs.append(f"<< /Length {pad} >>\nstream\n".encode() + b"A" * pad + b"\nendstream")
    objs.append(f"<< /CDIPTestMarker ({marker}) >>".encode())
    return build_pdf(objs)
