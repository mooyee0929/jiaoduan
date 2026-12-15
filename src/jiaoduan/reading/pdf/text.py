"""Put back the paragraphs a PDF's text layer has lost.

A PDF stores lines where they were drawn, not paragraphs. Read out in order, a paragraph is a
run of lines that reach the right margin followed by one that stops short. Lines that all stop
short (a table row, an address, a heading) are kept as lines.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

# A line at least this much of the page's full width is taken to run on into the next.
_REACHES_MARGIN = 0.72
# Fewer lines than this say too little about how wide a full line is.
_ENOUGH_LINES = 5
_STARTS_AN_ITEM = re.compile(r"^(?:[•●◦▪■□–—*-]\s|\(?\d{1,3}[.)]\s|\(?[a-zA-Z][.)]\s)")
_SPACE = re.compile(r"\s+")


def _is_cjk(char: str) -> bool:
    code = ord(char)
    return (0x2E80 <= code <= 0x9FFF or 0xAC00 <= code <= 0xD7AF or 0xF900 <= code <= 0xFAFF
            or 0xFF00 <= code <= 0xFFEF or 0x20000 <= code <= 0x3FFFF)


def join_lines(first: str, second: str) -> str:
    """Two lines of one paragraph as running text."""
    if not first or not second:
        return first + second
    last, start = first[-1], second[0]
    if _is_cjk(last) and _is_cjk(start):
        return first + second
    # A word broken at the margin: "exam-" then "ple".
    if last == "-" and len(first) > 1 and first[-2].islower() and start.islower():
        return first[:-1] + second
    return f"{first} {second}"


def _full_width(lines: list[str]) -> int:
    """How long a line that reaches the margin is, or 0 when there are too few lines to tell."""
    if len(lines) < _ENOUGH_LINES:
        return 0
    lengths = sorted(len(line) for line in lines)
    return lengths[min(len(lengths) - 1, round(0.9 * (len(lengths) - 1)))]


def _stretch(lines: list[str], full: int) -> Iterator[str]:
    """One block of text: wrapped lines joined up, short lines left one to a line."""
    logical: list[tuple[str, bool]] = []
    current = ""
    merged = False
    for index, line in enumerate(lines):
        if current:
            current = join_lines(current, line)
            merged = True
        else:
            current = line
        following = lines[index + 1] if index + 1 < len(lines) else ""
        runs_on = (
            full > 0 and len(line) >= _REACHES_MARGIN * full and bool(following)
            and not _STARTS_AN_ITEM.match(following)
        )
        if not runs_on:
            logical.append((current, merged))
            current, merged = "", False
    kept: list[str] = []
    for text, was_wrapped in logical:
        if was_wrapped:
            # A paragraph of prose stands alone; the short lines before it are their own block.
            if kept:
                yield "\n".join(kept)
                kept = []
            yield text
        else:
            kept.append(text)
    if kept:
        yield "\n".join(kept)


def paragraphs_of(text: str) -> list[str]:
    """The text of one PDF page as paragraphs. Lines inside a paragraph are separated by a
    newline only where the page had separate short lines."""
    lines = [_SPACE.sub(" ", line).strip() for line in text.replace("\x00", "").splitlines()]
    full = _full_width([line for line in lines if line])
    paragraphs: list[str] = []
    block: list[str] = []
    for line in [*lines, ""]:
        if line:
            block.append(line)
        elif block:
            paragraphs.extend(_stretch(block, full))
            block = []
    return paragraphs
