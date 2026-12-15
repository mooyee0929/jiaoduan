"""Read a PDF's text layer into the same plain data a web page becomes.

Run as its own process: ``python -I -m jiaoduan.reading.pdf.convert FILE`` prints one JSON object.
"""

from __future__ import annotations

import json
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


def _title(reader: Any, first_page: list[str]) -> str:
    stated = ""
    if reader.metadata is not None and isinstance(reader.metadata.title, str):
        stated = " ".join(_sound(reader.metadata.title).split())
    if stated and not _EMPTY_TITLE.match(stated):
        return stated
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
        first = first or paragraphs
        blocks.append({"t": "h", "n": 2, "text": f"Page {number}", "page": number})
        blocks.extend({"t": "p", "text": paragraph} for paragraph in paragraphs)
    author = ""
    if reader.metadata is not None and isinstance(reader.metadata.author, str):
        author = " ".join(_sound(reader.metadata.author).split())
    return {
        "title": _title(reader, first),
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
