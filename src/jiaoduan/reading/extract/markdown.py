"""Turn extracted blocks into Markdown, and answer questions about a Markdown page.

Links are written as ``[text][L3]`` and resolved in ``links.tsv``: URLs are long and an agent
reading for content rarely needs them inline.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from jiaoduan.reading.extract.blocks import Block, Form
from jiaoduan.reading.extract.records import table_file

_MEDIA_REF = re.compile(r"!\[([^\]]*)\]\[(M\d+)\]")
_LINK_REF = re.compile(r"\]\[(L\d+)\]")
_HEADING = re.compile(r"^(#{1,6}) (.+)$")
_FENCE = re.compile(r"^(```|~~~~)")
TABLE_FULL_ROWS = 60
TABLE_PREVIEW_ROWS = 40


def estimate_tokens(text: str) -> int:
    """A rough count: four ASCII characters per token, most other characters close to one each."""
    ascii_chars = sum(1 for char in text if ord(char) < 128)
    return round(ascii_chars / 4 + (len(text) - ascii_chars) * 0.7)


def _table(block: Block) -> list[str]:
    rows: list[list[str]] = [[str(cell) for cell in row] for row in block.get("rows", ())]
    header = [str(cell) for cell in block["header"]] if block.get("header") else None
    width = max([len(row) for row in rows] + [len(header or [])])
    if width == 0:
        return []

    def line(cells: Sequence[str]) -> str:
        padded = [*cells, *[""] * (width - len(cells))]
        return "| " + " | ".join(cell.replace("\n", " ") for cell in padded) + " |"

    lines = []
    caption = str(block.get("caption") or "")
    if caption:
        lines.append(f"*{caption}*")
        lines.append("")
    lines.append(line(header or [""] * width))
    lines.append("|" + " --- |" * width)
    stored = table_file(block)
    # A long table costs a reader thousands of tokens it rarely needs: show the top, and say
    # where the whole of it is.
    shown = rows[:TABLE_PREVIEW_ROWS] if stored and len(rows) > TABLE_FULL_ROWS else rows
    lines.extend(line(row) for row in shown)
    notes = []
    if len(shown) < len(rows):
        notes.append(f"showing {len(shown)} of {len(rows)} rows; all of them are in {stored}")
    if block.get("truncated"):
        notes.append(f"the page has more rows than the {len(rows)} that were read")
    if notes:
        lines.append("")
        lines.append(f"*({'; '.join(notes)})*")
    return lines


def _list(block: Block, forms: Mapping[str, Form]) -> list[str]:
    lines: list[str] = []
    for number, item in enumerate(block.get("items", ()), 1):
        marker = f"{number}. " if block.get("ordered") else "- "
        pad = " " * len(marker)
        text_lines = str(item.get("text", "")).split("\n")
        lines.append(marker + text_lines[0])
        lines.extend(pad + extra for extra in text_lines[1:])
        for child in item.get("blocks", ()):
            lines.extend(pad + line if line else "" for line in _lines(child, forms))
    return lines


def _lines(block: Block, forms: Mapping[str, Form]) -> list[str]:
    kind = block.get("t")
    if kind == "h":
        return ["#" * int(block["n"]) + " " + str(block["text"])]
    if kind == "p":
        return str(block["text"]).split("\n")
    if kind == "hr":
        return ["---"]
    if kind == "code":
        text = str(block["text"])
        fence = "~~~~" if "```" in text else "```"
        return [fence + str(block.get("lang") or ""), *text.split("\n"), fence]
    if kind == "quote":
        inner = render_blocks(block.get("blocks", ()), forms).split("\n")
        return ["> " + line if line else ">" for line in inner]
    if kind == "list":
        return _list(block, forms)
    if kind == "table":
        return _table(block)
    if kind == "form":
        form = forms.get(str(block["id"]))
        if form is None:
            return [f"[form {block['id']}]"]
        keys = ", ".join(field.key for field in form.fields)
        return [f'[form {form.id} "{form.name}": {keys}]']
    if kind == "embed":
        label = str(block.get("title") or block.get("src") or "")
        return [f"[{block.get('kind', 'embed')}: {label}]({block.get('src', '')})"]
    return []


def render_blocks(blocks: Sequence[Block], forms: Mapping[str, Form] | None = None) -> str:
    known = forms or {}
    chunks = ["\n".join(lines) for lines in (_lines(block, known) for block in blocks) if lines]
    return "\n\n".join(chunks)


def resolve_media(markdown: str, targets: Mapping[str, str]) -> str:
    """Replace ``![alt][M2]`` with ``![alt](path-or-url)``."""

    def replace(match: re.Match[str]) -> str:
        target = targets.get(match.group(2))
        return f"![{match.group(1)}]({target})" if target else match.group(1)

    return _MEDIA_REF.sub(replace, markdown)


def inline_links(markdown: str, urls: Mapping[str, str]) -> str:
    """Replace ``[text][L3]`` with ``[text](url)`` for readers that want URLs in place."""

    def replace(match: re.Match[str]) -> str:
        url = urls.get(match.group(1))
        return f"]({url})" if url else match.group(0)

    return _LINK_REF.sub(replace, markdown)


def front_matter(fields: Mapping[str, object]) -> str:
    lines = ["---"]
    for key, value in fields.items():
        if value in ("", None):
            continue
        lines.append(f"{key}: {str(value).replace(chr(10), ' ')}")
    lines.append("---")
    return "\n".join(lines)


def split_front_matter(page: str) -> tuple[dict[str, str], str]:
    """The header fields and the body of a stored page."""
    if not page.startswith("---\n"):
        return {}, page
    end = page.find("\n---\n", 4)
    if end < 0:
        return {}, page
    fields: dict[str, str] = {}
    for line in page[4:end].split("\n"):
        key, _, value = line.partition(": ")
        if key:
            fields[key] = value
    return fields, page[end + 5 :].lstrip("\n")


@dataclass(frozen=True)
class Section:
    level: int
    title: str
    start: int
    end: int
    tokens: int


def outline(body: str) -> list[Section]:
    """Every heading with the extent of its section, in lines of ``body``."""
    lines = body.split("\n")
    heads: list[tuple[int, int, str]] = []
    fenced = False
    for index, line in enumerate(lines):
        if _FENCE.match(line):
            fenced = not fenced
            continue
        match = None if fenced else _HEADING.match(line)
        if match:
            heads.append((index, len(match.group(1)), match.group(2).strip()))
    sections = []
    for position, (start, level, title) in enumerate(heads):
        end = len(lines)
        for later_start, later_level, _ in heads[position + 1 :]:
            if later_level <= level:
                end = later_start
                break
        sections.append(
            Section(level, title, start, end, estimate_tokens("\n".join(lines[start:end])))
        )
    return sections


def render_outline(body: str) -> str:
    sections = outline(body)
    if not sections:
        return f"(no headings; {estimate_tokens(body)} tokens)"
    return "\n".join(
        f"{'  ' * (s.level - 1)}{'#' * s.level} {s.title}  (~{s.tokens} tok)" for s in sections
    )


def find_section(body: str, title: str) -> str | None:
    """The section whose heading matches ``title``: exact first, then a unique substring."""
    sections = outline(body)
    wanted = title.strip().lower()
    exact = [s for s in sections if s.title.lower() == wanted]
    partial = [s for s in sections if wanted in s.title.lower()]
    chosen = exact[0] if exact else (partial[0] if len(partial) == 1 else None)
    if chosen is None:
        return None
    return "\n".join(body.split("\n")[chosen.start : chosen.end]).rstrip()


def truncate_tokens(text: str, limit: int) -> str:
    """Cut at a line boundary once the estimate passes ``limit``, and say so."""
    if estimate_tokens(text) <= limit:
        return text
    kept: list[str] = []
    used = 0
    for line in text.split("\n"):
        used += estimate_tokens(line) + 1
        if used > limit:
            break
        kept.append(line)
    remaining = estimate_tokens(text) - estimate_tokens("\n".join(kept))
    note = f"[cut here: about {remaining} more tokens; use --section or --outline]"
    return "\n".join(kept) + "\n\n" + note
