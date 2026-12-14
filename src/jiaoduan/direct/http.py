"""Our own request for a page: one exchange at a time, and no redirect followed unseen.

Blocking; callers run it in a thread. It never sends cookies and never pretends to be a
browser: the user agent names tenghuang, with the crawler's label when a crawl is asking.
"""

from __future__ import annotations

import codecs
import http.client
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cache
from urllib.parse import urlsplit

from jiaoduan import __version__
from jiaoduan.direct.util import absolute

USER_AGENT_TOKEN = "jiaoduan"
USER_AGENT = f"{USER_AGENT_TOKEN}/{__version__}"

READER_AGENT = f"{USER_AGENT_TOKEN}/{__version__}"
PAGE_LIMIT = 10_000_000
FILE_LIMIT = 50_000_000
MAX_HOPS = 10

_ACCEPT = "text/html,application/xhtml+xml,application/pdf;q=0.9,text/plain;q=0.8,*/*;q=0.5"
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_CHUNK = 65536
_SYSTEM_ROOTS = "/System/Library/Keychains/SystemRootCertificates.keychain"
_META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9_.:-]+)""", re.I)
# Names pages use for an encoding, mapped to the codec browsers actually decode them with.
_CODECS = {
    "gb2312": "gb18030", "gbk": "gb18030", "x-gbk": "gb18030", "big5": "big5hkscs",
    "iso-8859-1": "cp1252", "latin1": "cp1252", "ascii": "cp1252", "us-ascii": "cp1252",
    "shift_jis": "cp932", "shift-jis": "cp932", "sjis": "cp932", "x-sjis": "cp932",
    "windows-31j": "cp932", "euc-kr": "cp949", "ks_c_5601-1987": "cp949", "utf8": "utf-8",
}


@dataclass(frozen=True)
class Response:
    """What came back. ``status`` 0 means nothing did, and ``error`` says why."""

    url: str
    status: int
    mime: str = ""
    charset: str = ""
    body: bytes = b""
    redirect: str = ""
    robots: str = ""
    error: str = ""
    hops: int = 0
    truncated: bool = False


Fetch = Callable[..., Response]


@cache
def _context() -> ssl.SSLContext:
    """Certificate checking with the usual roots, or the system's when Python ships none."""
    context = ssl.create_default_context()
    if context.cert_store_stats()["x509_ca"] == 0 and sys.platform == "darwin":
        listed = subprocess.run(
            ["/usr/bin/security", "find-certificate", "-a", "-p", _SYSTEM_ROOTS],
            capture_output=True, text=True, timeout=20, check=False,
        )
        if listed.returncode == 0 and "BEGIN CERTIFICATE" in listed.stdout:
            context.load_verify_locations(cadata=listed.stdout)
    return context


@cache
def _opener() -> urllib.request.OpenerDirector:
    """An opener with no redirect or error handling: every status comes back as it is."""
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.HTTPHandler())
    opener.add_handler(urllib.request.HTTPSHandler(context=_context()))
    return opener


def _read(response: http.client.HTTPResponse, limit: int, deadline: float) -> tuple[bytes, str]:
    """The body, decompressed. Also what went wrong, if anything.

    Reading stops one byte past ``limit``, so a caller can tell a body that was cut short from
    one that happened to be exactly that long.
    """
    encoding = (response.headers.get("content-encoding") or "").strip().lower()
    inflate = zlib.decompressobj(47) if encoding in ("gzip", "x-gzip", "deflate") else None
    body = bytearray()
    while len(body) <= limit:
        if time.monotonic() > deadline:
            return bytes(body), "the server took too long to send the page"
        chunk = response.read(_CHUNK)
        if not chunk:
            break
        if inflate is None:
            body += chunk
            continue
        try:
            body += inflate.decompress(chunk, limit + 1 - len(body))
        except zlib.error:
            if encoding != "deflate" or body:
                return bytes(body), "the compressed page could not be read"
            # Some servers send "deflate" without its wrapper.
            inflate = zlib.decompressobj(-15)
            try:
                body += inflate.decompress(chunk, limit + 1)
            except zlib.error:
                return b"", "the compressed page could not be read"
    return bytes(body[: limit + 1]), ""


def _once(url: str, agent: str, timeout: float, limit: int, deadline: float) -> Response:
    try:
        # The opener has no handler for file:, ftp: or data:, and would answer with nothing.
        if urlsplit(url).scheme.lower() not in ("http", "https"):
            return Response(url, 0, error="only http and https addresses can be read")
        request = urllib.request.Request(url, headers={
            "User-Agent": agent, "Accept": _ACCEPT, "Accept-Encoding": "gzip, deflate",
        })
        with _opener().open(request, timeout=timeout) as response:
            status = int(response.status)
            headers = response.headers
            mime = headers.get_content_type() if headers.get("content-type") else ""
            if status in _REDIRECTS and headers.get("location"):
                target = absolute(url, headers["location"], keep_fragment=True)
                if target is None:
                    return Response(url, 0, error="it redirects to something that is not a page")
                return Response(url, status, redirect=target)
            cap = max(limit, FILE_LIMIT) if mime == "application/pdf" else limit
            body, problem = _read(response, cap, deadline)
            if problem and not body:
                return Response(url, 0, error=problem)
            return Response(
                url, status, mime, headers.get_content_charset() or "", body[:cap],
                robots=", ".join(headers.get_all("x-robots-tag") or ()).lower(),
                truncated=len(body) > cap,
            )
    except urllib.error.URLError as exc:
        reason = exc.reason
        return Response(url, 0, error=str(getattr(reason, "strerror", None) or reason))
    except TimeoutError:
        return Response(url, 0, error="the server did not answer in time")
    except (http.client.HTTPException, OSError, ValueError) as exc:
        return Response(url, 0, error=str(exc) or type(exc).__name__)


def get(
    url: str,
    *,
    identify: bool = False,
    follow: bool = True,
    timeout: float = 20.0,
    limit: int = PAGE_LIMIT,
) -> Response:
    """Ask for ``url``. With ``follow`` off, a redirect comes back as ``Response.redirect``."""
    agent = USER_AGENT if identify else READER_AGENT
    deadline = time.monotonic() + timeout * 3
    current = url
    for hop in range(MAX_HOPS + 1):
        response = _once(current, agent, timeout, limit, deadline)
        if not response.redirect or not follow:
            return replace(response, hops=hop)
        current = response.redirect
    return Response(current, 0, error=f"more than {MAX_HOPS} redirects in a row", hops=MAX_HOPS)


def _codec(label: str) -> str:
    name = label.strip().lower()
    name = _CODECS.get(name, name)
    try:
        found = codecs.lookup(name).name
    except LookupError:
        return ""
    # A page that says it is UTF-16 and can still be read as bytes to find that out is not.
    return "utf-8" if found.startswith("utf-16") or found.startswith("utf-32") else found


def decode(body: bytes, declared: str = "") -> tuple[str, str]:
    """A page's bytes as text and the encoding used: its byte order mark, then what the server
    said, then what the page says about itself, then UTF-8."""
    for mark, name in (
        (codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
    ):
        if body.startswith(mark):
            return body[len(mark):].decode(name, "replace"), name
    stated = _META_CHARSET.search(body[:4096])
    for label in (declared, stated.group(1).decode("ascii") if stated else ""):
        codec = _codec(label) if label else ""
        if codec:
            return body.decode(codec, "replace"), codec
    try:
        return body.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return body.decode("cp1252", "replace"), "cp1252"
