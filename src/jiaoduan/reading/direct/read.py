"""Read one address without a browser, and say plainly when that is not good enough.

The answer is one of: the page as extracted data, a PDF's bytes, an address the page sends
readers on to, a reason a browser is needed, or a reason nothing could be read.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from jiaoduan.core.errors import LayerError as TenghuangError
from jiaoduan.reading.direct.canon import canonical
from jiaoduan.reading.direct.dom import Document, Element, parse_html
from jiaoduan.reading.direct.extract import extract_document, text_as_page
from jiaoduan.reading.direct.http import MAX_HOPS, Fetch, Response, decode, get
from jiaoduan.reading.direct.util import absolute, clean

# Below this much text, a page that runs scripts has probably not said its piece yet.
THIN_PAGE = 400
# A page this short with an empty mount point, or a notice about JavaScript, is a shell.
SHELL_PAGE = 1500

_SCRIPT_TYPES = frozenset({
    "", "module", "text/javascript", "application/javascript", "text/ecmascript",
    "application/ecmascript", "application/x-javascript", "text/babel",
})
_MOUNT_IDS = ("root", "app", "__next", "__nuxt", "__gatsby", "svelte", "app-root", "react-root")
_REFRESH = re.compile(r"""^\s*(\d+(?:\.\d*)?)\s*(?:[;,]\s*)?(?:url\s*=\s*)?["']?(.*?)["']?\s*$""",
                      re.I | re.S)
# A page that leaves within this many seconds is a signpost, not a destination.
_REFRESH_SECONDS = 3.0
_LOOKS_LIKE_HTML = re.compile(rb"^\s*(?:<!--.*?-->\s*)*<(?:!doctype\s+html|html|head|body)\b",
                              re.I | re.S)


@dataclass(frozen=True)
class DirectResult:
    """Exactly one of ``raw``, ``pdf``, ``redirect``, ``needs_browser`` and ``error`` is set."""

    url: str
    status: int = 0
    mime: str = ""
    raw: Mapping[str, Any] | None = None
    pdf: bytes | None = None
    redirect: str = ""
    needs_browser: str = ""
    error: str = ""
    robots: str = ""


def _same_page(first: str, second: str) -> bool:
    try:
        return canonical(first) == canonical(second)
    except TenghuangError:
        return False


def _runs_scripts(document: Document) -> bool:
    for element in document.root.descendants():
        if element.tag != "SCRIPT" or element.foreign:
            continue
        kind = (element.get("type") or "").split(";")[0].strip().lower()
        if kind in _SCRIPT_TYPES and (element.get("src") or element.text_content().strip()):
            return True
    return False


def _characters(blocks: Sequence[Mapping[str, Any]]) -> int:
    """How much text the extracted blocks hold."""
    total = 0
    for block in blocks:
        total += len(str(block.get("text") or ""))
        total += _characters(block.get("blocks") or ())
        total += _characters(block.get("items") or ())
        for row in [block.get("header") or (), *(block.get("rows") or ())]:
            total += sum(len(str(cell)) for cell in row)
    return total


def _says_it_needs_scripts(document: Document) -> bool:
    return any(
        "javascript" in element.text_content().lower()
        for element in document.root.descendants() if element.tag == "NOSCRIPT"
    )


def _empty_mount(document: Document) -> bool:
    def empty(element: Element | None) -> bool:
        return element is not None and not element.text_content().strip()

    return any(empty(document.by_id.get(name)) for name in _MOUNT_IDS)


def needs_browser(document: Document, raw: Mapping[str, Any]) -> str:
    """Why this page has to be read in a browser, or "" when what was read can stand.

    A page with no scripts cannot change after it arrives, so it is always taken as read.
    """
    if not _runs_scripts(document):
        return ""
    held = _characters(raw.get("blocks") or ())
    if held < THIN_PAGE:
        return "it shows almost no text until its scripts have run"
    if held < SHELL_PAGE and _empty_mount(document):
        return "its content is put in place by a script"
    if held < SHELL_PAGE and _says_it_needs_scripts(document):
        return "it says it needs JavaScript"
    return ""


def refresh_target(document: Document) -> str:
    """Where a ``<meta http-equiv="refresh">`` sends readers almost at once, or ""."""
    for element in document.root.descendants():
        if element.tag != "META" or (element.get("http-equiv") or "").lower() != "refresh":
            continue
        if element.closest(lambda node: node.tag == "NOSCRIPT") is not None:
            continue  # meant for readers without scripts; browsers with scripts ignore it
        match = _REFRESH.match(element.get("content") or "")
        if match is None or float(match.group(1)) > _REFRESH_SECONDS or not match.group(2):
            continue
        target = absolute(document.base_url, clean(match.group(2)), keep_fragment=True)
        if target and not _same_page(target, document.url):
            return target
    return ""


def _kind(response: Response) -> str:
    """``pdf``, ``html``, ``text`` or "" for something that is not a page at all."""
    mime = response.mime
    if response.body.startswith(b"%PDF-") or mime == "application/pdf":
        return "pdf"
    if "html" in mime:
        return "html"
    if mime in ("", "application/octet-stream") and _LOOKS_LIKE_HTML.match(response.body[:1024]):
        return "html"
    if mime.startswith("text/") or "json" in mime or "xml" in mime:
        return "text"
    return ""


def read(
    url: str, *, full: bool = False, identify: bool = False, follow: bool = True,
    fetch: Fetch = get,
) -> DirectResult:
    """Fetch ``url`` ourselves and extract it. Blocking; run it in a thread.

    With ``follow`` off, an address that answers with a redirect to another page is reported,
    not followed, so a crawler can make the target wait its turn.
    """
    current = url
    seen = {url}
    for _ in range(MAX_HOPS + 1):
        response = fetch(current, identify=identify, follow=False)
        if response.status == 0:
            return DirectResult(response.url, error=response.error or "no answer")
        if response.redirect:
            target = response.redirect
            if target in seen:
                # Sent round in a circle, which only ends for a reader that keeps cookies.
                return DirectResult(
                    response.url, response.status,
                    needs_browser="it redirects in a circle until a cookie is set",
                )
            # A redirect that only respells the address asked for is the same page.
            if not follow and not _same_page(target, url):
                return DirectResult(response.url, response.status, redirect=target)
            seen.add(target)
            current = target
            continue
        kind = _kind(response)
        if kind == "pdf":
            if response.truncated:
                size = len(response.body) // 1_000_000
                return DirectResult(
                    response.url, response.status, "application/pdf",
                    error=f"the PDF is larger than {size} MB, which is more than is read",
                )
            return DirectResult(response.url, response.status, "application/pdf",
                                pdf=response.body, robots=response.robots)
        if not kind:
            return DirectResult(
                response.url, response.status, response.mime,
                error=f"it is {response.mime or 'an unknown kind of file'},"
                " which cannot be turned into text",
            )
        text, _ = decode(response.body, response.charset)
        if kind == "text":
            return DirectResult(response.url, response.status, response.mime,
                                raw=text_as_page(response.url, text), robots=response.robots)
        document = parse_html(text, response.url)
        target = refresh_target(document)
        if target and target not in seen:
            if not follow:
                return DirectResult(response.url, response.status, redirect=target)
            seen.add(target)
            current = target
            continue
        raw = extract_document(document, full=full)
        reason = needs_browser(document, raw) if response.status < 400 else ""
        if reason:
            return DirectResult(response.url, response.status, response.mime,
                                needs_browser=reason)
        return DirectResult(response.url, response.status, response.mime, raw=raw,
                            robots=response.robots)
    return DirectResult(current, error=f"more than {MAX_HOPS} redirects in a row")
