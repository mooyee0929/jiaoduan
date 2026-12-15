from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("pypdf")

from jiaoduan.reading.pdf.convert import convert  # noqa: E402

# An arXiv-style first page: a big stamp turned on its side, a small notice above the title.
_PAGE = (
    b"BT /F1 20 Tf 0 1 -1 0 30 100 Tm (arXiv:1706.03762v7 [cs.CL]) Tj ET\n"
    b"BT /F1 12 Tf 1 0 0 1 72 760 Tm (Provided proper attribution is provided) Tj ET\n"
    b"BT /F1 17 Tf 1 0 0 1 72 700 Tm (Attention Is All You Need) Tj ET\n"
    b"BT /F1 10 Tf 1 0 0 1 72 650 Tm (Ashish Vaswani) Tj ET\n"
)


def _pdf(path: Path, title: str | None) -> Path:
    info = f"<< /Title ({title}) >>".encode() if title is not None else b"<< >>"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(_PAGE) + _PAGE + b"endstream",
        info,
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\n" % (len(objects) + 1)
    out += b"startxref\n%d\n%%%%EOF\n" % xref
    path.write_bytes(bytes(out))
    return path


def test_without_a_stated_title_the_largest_upright_type_is_the_title(tmp_path: Path) -> None:
    assert convert(_pdf(tmp_path / "a.pdf", None))["title"] == "Attention Is All You Need"


def test_a_stated_title_wins(tmp_path: Path) -> None:
    assert convert(_pdf(tmp_path / "a.pdf", "Stated Title"))["title"] == "Stated Title"


def test_a_placeholder_stated_title_is_ignored(tmp_path: Path) -> None:
    assert convert(_pdf(tmp_path / "a.pdf", "Untitled"))["title"] == "Attention Is All You Need"
