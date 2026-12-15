"""Read a PDF's text layer into the same plain data a web page becomes.

Run as its own process: ``python -I -m jiaoduan.reading.pdf.convert FILE`` prints one JSON object.
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path
from typing import Any

from jiaoduan.reading.pdf.text import paragraphs_of

MAX_PAGES = 500
MAX_LINKS = 3000

_EMPTY_TITLE = re.compile(
    r"^(?:untitled|document\d*|microsoft word - .*|.*\.(?:docx?|pdf|tex|indd))$", re.I
)


class Unreadable(Exception):
    """The file cannot be read as a PDF at all."""


def _sound(text: str) -> str:
    return text.encode("utf-8", "replace").decode("utf-8")


def _links(page: Any) -> list[str]:
    found = []
    for reference in page.annotations or ():
        note = reference.get_object()
        action = note.get("/A") if note.get("/Subtype") == "/Link" else None
        target = action.get_object().get("/URI") if action is not None else None
        if isinstance(target, str) and target.lower().startswith(("http://", "https://")):
            found.append(_sound(target))
    return found


def _upright_size(cm: list[float], tm: list[float], size: float) -> float:
    """The drawn height of text, or 0 for text turned on its side (an arXiv margin stamp)."""
    a = tm[0] * cm[0] + tm[1] * cm[2]
    b = tm[0] * cm[1] + tm[1] * cm[3]
    c = tm[2] * cm[0] + tm[3] * cm[2]
    d = tm[2] * cm[1] + tm[3] * cm[3]
    if a <= 0 or d <= 0 or abs(b) > 1e-3 * a or abs(c) > 1e-3 * d:
        return 0.0
    return size * math.hypot(c, d)


def _largest_type(page: Any) -> str:
    """The text set biggest on a page, which on a paper or report is its title."""
    runs: list[tuple[float, str]] = []

    def visit(text: str, cm: list[float], tm: list[float], _font: Any, size: float) -> None:
        drawn = _upright_size(cm, tm, size)
        if drawn > 0 and text.strip():
            runs.append((drawn, text))

    page.extract_text(visitor_text=visit)
    if not runs:
        return ""
    biggest = max(drawn for drawn, _ in runs)
    title = " ".join(" ".join(text for drawn, text in runs if drawn >= 0.95 * biggest).split())
    return _sound(title) if sum(ch.isalpha() for ch in title) >= 4 else ""


def _title(reader: Any, first_page: list[str], first_number: int) -> str:
    stated = ""
    if reader.metadata is not None and isinstance(reader.metadata.title, str):
        stated = " ".join(_sound(reader.metadata.title).split())
    if stated and not _EMPTY_TITLE.match(stated):
        return stated
    if first_number:
        from pypdf.errors import PyPdfError

        try:
            largest = _largest_type(reader.pages[first_number - 1])
        except (
            PyPdfError, ValueError, KeyError, TypeError, AttributeError, IndexError,
            RecursionError, ZeroDivisionError,
        ):
            largest = ""
        if 0 < len(largest) <= 150:
            return largest
    opening = first_page[0].split("\n")[0] if first_page else ""
    return opening if len(opening) <= 150 else ""


def convert(path: Path) -> dict[str, Any]:
    try:
        from pypdf import PdfReader
        from pypdf.errors import DependencyError, PyPdfError
    except ImportError as exc:
        raise Unreadable("PDF support requires pypdf (install with `uv sync --extra pdf`)") from exc

    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise Unreadable("it is protected by a password")
        total = len(reader.pages)
    except Unreadable:
        raise
    except DependencyError as exc:
        raise Unreadable("it is encrypted in a way this reader cannot open") from exc
    except (PyPdfError, ValueError, KeyError, TypeError, OSError, RecursionError) as exc:
        raise Unreadable(f"it is not a PDF this reader understands ({type(exc).__name__})") from exc

    blocks: list[dict[str, Any]] = []
    links: dict[str, None] = {}
    unreadable: list[int] = []
    with_text = 0
    first: list[str] = []
    first_number = 0
    for number in range(1, min(total, MAX_PAGES) + 1):
        try:
            page = reader.pages[number - 1]
            paragraphs = paragraphs_of(_sound(page.extract_text() or ""))
            for target in _links(page):
                links.setdefault(target)
        except (
            PyPdfError, ValueError, KeyError, TypeError, AttributeError, IndexError,
            RecursionError, ZeroDivisionError,
        ):
            unreadable.append(number)
            continue
        if not paragraphs:
            continue
        with_text += 1
        if not first:
            first, first_number = paragraphs, number
        blocks.append({"t": "h", "n": 2, "text": f"Page {number}", "page": number})
        blocks.extend({"t": "p", "text": paragraph} for paragraph in paragraphs)
    author = ""
    if reader.metadata is not None and isinstance(reader.metadata.author, str):
        author = " ".join(_sound(reader.metadata.author).split())
    return {
        "title": _title(reader, first, first_number),
        "author": author,
        "root": "pdf",
        "blocks": blocks,
        "links": [
            {"id": f"L{index}", "url": url, "text": url, "area": "main"}
            for index, url in enumerate(list(links)[:MAX_LINKS], 1)
        ],
        "pdf": {
            "pages": total,
            "pages_with_text": with_text,
            "pages_read": min(total, MAX_PAGES),
            "pages_unreadable": unreadable,
        },
    }


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -m jiaoduan.reading.pdf.convert FILE")
    try:
        result = convert(Path(sys.argv[1]))
    except Unreadable as exc:
        print(json.dumps({"error": str(exc)}))
        return
    print(json.dumps(result))


if __name__ == "__main__":
    main()
