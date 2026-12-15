"""One spelling per page, so the same page is not stored or crawled twice.

Deliberately conservative: only changes that cannot alter which resource a URL names, plus
dropping parameters that exist purely to track where a click came from.
"""

from __future__ import annotations

import re
from urllib.parse import quote, urlsplit, urlunsplit

from jiaoduan.core.errors import INVALID_ARGS
from jiaoduan.core.errors import LayerError as TenghuangError

_TRACKING = frozenset({
    "gclid", "fbclid", "msclkid", "yclid", "dclid", "igshid", "mc_cid", "mc_eid",
    "_hsenc", "_hsmi", "ref_src", "ref_url", "spm",
})
_DEFAULT_PORTS = {"http": 80, "https": 443}
_ESCAPE = re.compile(r"%([0-9a-fA-F]{2})")
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_PATH_SAFE = "/%:@!$&'()*+,;=-._~"


def as_url(target: str) -> str:
    """Accept ``example.com/page`` the way a person types it."""
    text = target.strip()
    if not text:
        raise TenghuangError(INVALID_ARGS, "empty URL")
    if "://" not in text:
        text = "https://" + text
    return text


def _is_tracking(key: str) -> bool:
    lowered = key.lower()
    return lowered in _TRACKING or lowered.startswith("utm_")


def _normalise_escapes(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        char = chr(int(match.group(1), 16))
        return char if char in _UNRESERVED else "%" + match.group(1).upper()

    return _ESCAPE.sub(replace, text)


def remove_dot_segments(path: str) -> str:
    """Resolve ``.`` and ``..`` in an absolute path."""
    output: list[str] = []
    for segment in path.split("/"):
        if segment == ".":
            continue
        if segment == "..":
            if len(output) > 1:
                output.pop()
            continue
        output.append(segment)
    resolved = "/".join(output)
    if path.endswith(("/.", "/..")) and not resolved.endswith("/"):
        resolved += "/"
    return resolved if resolved.startswith("/") else "/" + resolved


def canonical(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError as exc:
        raise TenghuangError(INVALID_ARGS, f"not a URL: {url}") from exc
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in _DEFAULT_PORTS or not host:
        raise TenghuangError(INVALID_ARGS, f"only http and https URLs are supported: {url}")
    if ":" in host:
        host = f"[{host}]"
    netloc = host if port in (None, _DEFAULT_PORTS[scheme]) else f"{host}:{port}"
    path = remove_dot_segments(_normalise_escapes(quote(parts.path or "/", safe=_PATH_SAFE)))
    kept = [
        pair for pair in parts.query.split("&") if pair and not _is_tracking(pair.split("=", 1)[0])
    ]
    kept.sort(key=lambda pair: pair.split("=", 1)[0])
    return urlunsplit((scheme, netloc, path, "&".join(kept), ""))


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def origin_of(url: str) -> str:
    """Scheme, host and port: the unit that browser security and our policies are written in."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not scheme or not host:
        return ""
    try:
        port = parts.port
    except ValueError:
        port = None
    if port in (None, _DEFAULT_PORTS.get(scheme)):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"
