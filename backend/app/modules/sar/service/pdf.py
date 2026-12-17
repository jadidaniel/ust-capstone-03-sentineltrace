"""A minimal PDF writer for the SAR export (FR-SAR-06). Text only, standard Helvetica font.

No third-party PDF dependency is added: the export is plain text pages, which is all the
contract needs (narrative plus the AI label and provenance block). Text is written
uncompressed so the label can be checked in tests and by a reviewer.
"""

from __future__ import annotations

import textwrap

_PAGE_W, _PAGE_H, _MARGIN, _LEADING, _FONT = 612, 792, 54, 14, 11
_LINES_PER_PAGE = (_PAGE_H - 2 * _MARGIN) // _LEADING
_WRAP = 90


def _escape(line: str) -> str:
    safe = line.encode("latin-1", "replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrapped(lines: list[str]) -> list[str]:
    out: list[str] = []
    for line in lines:
        out.extend(textwrap.wrap(line, _WRAP) or [""])
    return out


def render_pdf(lines: list[str]) -> bytes:
    rows = _wrapped(lines)
    pages = [rows[i : i + _LINES_PER_PAGE] for i in range(0, len(rows), _LINES_PER_PAGE)] or [[]]
    objects: list[bytes] = []

    def add(body: str | bytes) -> int:
        objects.append(body.encode("latin-1") if isinstance(body, str) else body)
        return len(objects)

    add("<< /Type /Catalog /Pages 2 0 R >>")  # 1
    page_ids = [4 + 2 * i for i in range(len(pages))]
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    add(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>")  # 2
    add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")  # 3
    for index, page in enumerate(pages):
        content_id = page_ids[index] + 1
        add(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_W} {_PAGE_H}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
        )
        ops = [f"BT /F1 {_FONT} Tf {_LEADING} TL {_MARGIN} {_PAGE_H - _MARGIN} Td"]
        ops += [f"({_escape(line)}) Tj T*" for line in page]
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1")
        add(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)
