"""Data a script can use without reading prose: records as JSON lines, tables as CSV."""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterator, Sequence

from jiaoduan.reading.extract.blocks import Block, Records

DATA_FILE = "data.jsonl"
TABLES_DIR = "tables"
_REFERENCE = re.compile(r"\]\[[LM]\d+\]")
_SHOWN_KEYS = 8


def to_jsonl(records: Records) -> str:
    """One record per line, every line with its keys in the same order."""
    keys = records.keys
    lines = [
        json.dumps({key: item[key] for key in keys if key in item}, ensure_ascii=False)
        for item in records.items
    ]
    return "\n".join(lines) + "\n"


def describe_records(records: Records) -> str:
    """One line for the end of ``page.md`` saying what is in the data file."""
    what = "posts of a discussion" if records.kind == "thread" else "records"
    keys = [key for key in records.keys if key != "n"]
    shown = ", ".join(keys[:_SHOWN_KEYS]) + (", ..." if len(keys) > _SHOWN_KEYS else "")
    count = f"{len(records.items)}"
    if records.total > len(records.items):
        count = f"the first {len(records.items)} of {records.total}"
    return f"{count} {what} in {DATA_FILE} ({shown})"


def tables_of(blocks: Sequence[Block]) -> Iterator[Block]:
    """Every table on the page in reading order, including ones inside lists and quotes."""
    for block in blocks:
        kind = block.get("t")
        if kind == "table":
            yield block
        elif kind == "quote":
            yield from tables_of(block.get("blocks", ()))
        elif kind == "list":
            for item in block.get("items", ()):
                yield from tables_of(item.get("blocks", ()))


def table_file(block: Block) -> str:
    """Where a table's CSV goes, relative to the page directory. "" if it has no number."""
    number = block.get("n")
    return f"{TABLES_DIR}/table-{number}.csv" if isinstance(number, int) and number > 0 else ""


def _opening_bracket(text: str, closing: int) -> int:
    """Where the ``[`` that pairs with the ``]`` at ``closing`` is, or -1."""
    depth = 0
    for index in range(closing - 1, -1, -1):
        if text[index] == "]":
            depth += 1
        elif text[index] == "[":
            if depth == 0:
                return index
            depth -= 1
    return -1


def plain_cell(markdown: str) -> str:
    """A table cell as plain text: no link or picture references, no escaped pipes."""
    text = markdown
    while (reference := _REFERENCE.search(text)) is not None:
        opening = _opening_bracket(text, reference.start())
        label = text[opening + 1 : reference.start()] if opening >= 0 else ""
        before = text[: max(opening, 0)] if opening >= 0 else text[: reference.start()]
        text = before.removesuffix("!") + label + text[reference.end() :]
    return " ".join(text.replace("\\|", "|").split())


def table_csv(block: Block) -> str:
    rows = [[plain_cell(str(cell)) for cell in row] for row in block.get("rows", ())]
    header = [plain_cell(str(cell)) for cell in block["header"]] if block.get("header") else None
    width = max([len(row) for row in rows] + [len(header or [])], default=0)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    for row in ([header] if header else []) + rows:
        writer.writerow([*row, *[""] * (width - len(row))])
    return out.getvalue()


def table_size(block: Block) -> tuple[int, int]:
    """``(rows, columns)``, not counting the header row."""
    rows = block.get("rows", ())
    width = max([len(row) for row in rows] + [len(block.get("header") or [])], default=0)
    return len(rows), width
