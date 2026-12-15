"""Turn extracted page data into compact Markdown, CSV tables, or JSONL records."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from jiaoduan.core.errors import INVALID_ARGS, LayerError
from jiaoduan.reading.extract.blocks import Extraction, parse
from jiaoduan.reading.extract.markdown import (
    estimate_tokens,
    inline_links,
    render_blocks,
    resolve_media,
)
from jiaoduan.reading.extract.records import describe_records, table_csv, tables_of, to_jsonl

READ_MODES = frozenset({"text", "markdown", "tables", "records"})


def format_extraction(
    raw: Mapping[str, Any], mode: str, *, max_chars: int = 8000, via: str = "chrome"
) -> str:
    if mode not in READ_MODES:
        raise LayerError(INVALID_ARGS, f"unknown read mode {mode!r}; one of {sorted(READ_MODES)}")
    ext: Extraction = parse(raw)
    if mode == "records":
        if ext.records is None:
            return "(no structured list or thread records detected on this page)"
        out = to_jsonl(ext.records)
        return out[:max_chars] + ("\n…(truncated)" if len(out) > max_chars else "")
    if mode == "tables":
        tables = list(tables_of(ext.blocks))
        if not tables:
            return "(no tables detected on this page)"
        parts = [f"### Table {idx}\n{table_csv(tbl)}" for idx, tbl in enumerate(tables, 1)]
        out = "\n".join(parts)
        return out[:max_chars] + ("\n…(truncated)" if len(out) > max_chars else "")

    # markdown mode
    body = render_blocks(ext.blocks, {f.id: f for f in ext.forms})
    media_urls = {m.id: m.url for m in ext.media}
    link_urls = {lnk.id: lnk.url for lnk in ext.links}
    body = resolve_media(body, media_urls)
    body = inline_links(body, link_urls)
    header = [f"# {ext.title or ext.url}"]
    meta = [p for p in (ext.url, f"via: {via}", f"~{estimate_tokens(body)} tok") if p]
    header.append(" | ".join(meta))
    if ext.records is not None:
        header.append(f"records: {describe_records(ext.records)}")
    if ext.hidden_count:
        header.append(f"note: {ext.hidden_count} hidden text block(s) omitted")
    full = "\n\n".join(["\n".join(header), body]).strip()
    if len(full) > max_chars:
        return full[:max_chars] + "\n\n…(truncated; raise max_chars, or --max-chars in the CLI)"
    return full
