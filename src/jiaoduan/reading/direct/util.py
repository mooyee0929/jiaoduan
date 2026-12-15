"""Text and URL handling the way a browser does them, shared by the direct reader's parts."""

from __future__ import annotations

import re
from urllib.parse import quote, urljoin, urlsplit

from jiaoduan.reading.direct.canon import remove_dot_segments
from jiaoduan.reading.direct.dom import Element, Text

# Elements whose contents are never text on the page.
SKIP = frozenset({
    "SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "META", "LINK", "TITLE", "OBJECT",
    "EMBED", "PARAM", "SOURCE", "TRACK", "MAP", "AREA", "DATALIST", "OPTGROUP", "OPTION",
    "CANVAS", "INPUT", "SELECT", "TEXTAREA", "BUTTON",
})

# What JavaScript's \s matches, so text is squeezed exactly as the in-page extractor does it.
_SPACE = "\t\n\x0b\x0c\r \xa0  -     　﻿"
_RUNS = re.compile(f"[{_SPACE}]+")
_EDGES = re.compile(f"^[{_SPACE}]+|[{_SPACE}]+$")
_END = re.compile(f"[{_SPACE}]+$")
_DEFAULT_PORTS = {"http": 80, "https": 443}
_C0_OR_SPACE = "".join(chr(code) for code in range(0x21))
_PATH_UNSAFE = re.compile(r"""[\x00-\x20"<>`{}\x7f-\U0010ffff]""")
_QUERY_UNSAFE = re.compile(r"""[\x00-\x20"<>'\x7f-\U0010ffff]""")
_FRAGMENT_UNSAFE = re.compile(r"""[\x00-\x20"<>`\x7f-\U0010ffff]""")


def squash(text: str) -> str:
    return _RUNS.sub(" ", text)


def trim(text: str) -> str:
    return _EDGES.sub("", text)


def trim_end(text: str) -> str:
    return _END.sub("", text)


def clean(text: str | None) -> str:
    return squash(text or "").strip(" ")


def first_of(*values: str | None) -> str:
    """The first value that is not empty: what ``a || b || c`` gives for strings."""
    return next((value for value in values if value), "")


def _escape(pattern: re.Pattern[str], text: str) -> str:
    return pattern.sub(lambda match: quote(match.group(0), safe=""), text)


def absolute(base: str, raw: str, *, keep_fragment: bool = False) -> str | None:
    """``raw`` resolved against ``base`` and written the way a browser writes URLs.

    None for anything that is not an http or https address.
    """
    text = raw.strip(_C0_OR_SPACE).replace("\t", "").replace("\n", "").replace("\r", "")
    try:
        parts = urlsplit(urljoin(base, text))
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in _DEFAULT_PORTS or not host:
        return None
    if not host.isascii():
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError:
            return None
    if ":" in host:
        host = f"[{host}]"
    netloc = host if port in (None, _DEFAULT_PORTS[scheme]) else f"{host}:{port}"
    userinfo, at, _ = parts.netloc.rpartition("@")
    if at:
        netloc = f"{userinfo}@{netloc}"
    path = _escape(_PATH_UNSAFE, remove_dot_segments(parts.path.replace("\\", "/") or "/"))
    url = f"{scheme}://{netloc}{path}"
    if parts.query:
        url += "?" + _escape(_QUERY_UNSAFE, parts.query)
    if keep_fragment and parts.fragment:
        url += "#" + _escape(_FRAGMENT_UNSAFE, parts.fragment)
    return url


def text_without(element: Element, tags: frozenset[str]) -> str:
    """The element's text, leaving out whatever is inside elements named in ``tags``."""
    pieces: list[str] = []
    stack: list[Element | Text] = list(reversed(element.children))
    while stack:
        node = stack.pop()
        if isinstance(node, Text):
            pieces.append(node.value)
        elif node.tag not in tags:
            stack.extend(reversed(node.children))
    return "".join(pieces)


def has_role(element: Element, *roles: str) -> bool:
    return element.attrs.get("role") in roles


def integer(value: str | None) -> int:
    """A whole number from an attribute such as ``width``, or 0 when it is not one."""
    text = (value or "").strip()
    return int(text) if text.isascii() and text.isdigit() else 0
