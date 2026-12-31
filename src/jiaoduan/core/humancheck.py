"""Pages that ask for proof of a person: which check it is and what to do about it.

jiaoduan reports these and never tries to pass them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

_USE_CHROME = "open this site in the person's own Chrome (kind=chrome)"
_ASK = 'ask the person to complete it, then wait({"human_check": false})'


@dataclass(frozen=True)
class HumanCheck:
    kind: str
    detail: str
    advice: str

    def line(self) -> str:
        return f"human check [{self.kind}]: {self.detail}; {self.advice}"


GOOGLE_REJECTED = HumanCheck(
    "google-rejected", "Google refused sign-in in this browser",
    "the person signs in once with `jiaoduan login https://accounts.google.com`",
)
CLOUDFLARE_PAGE = HumanCheck("cloudflare-page", "Cloudflare is blocking this page", _USE_CHROME)
TURNSTILE = HumanCheck(
    "cloudflare-turnstile", "the form's Cloudflare check has not passed", _USE_CHROME
)
DATADOME = HumanCheck("datadome", "DataDome is blocking this page", _USE_CHROME)
HCAPTCHA = HumanCheck("hcaptcha", "an hCaptcha is waiting", _ASK)
RECAPTCHA = HumanCheck("recaptcha", "a reCAPTCHA is waiting", _ASK)


def _host_is(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def _strings(value: object) -> Sequence[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


def classify(url: str, documents: Sequence[Mapping[str, object]]) -> HumanCheck | None:
    """The check a page is stuck on, from its URL and each document's HUMAN_CHECK_JS facts."""
    top = urlsplit(url)
    if top.hostname == "accounts.google.com" and "/signin/rejected" in top.path:
        return GOOGLE_REJECTED
    if any(d.get("cloudflare_page") for d in documents):
        return CLOUDFLARE_PAGE
    frames = [(d, urlsplit(src)) for d in documents for src in _strings(d.get("frames"))]
    if any(_host_is(f.hostname or "", "captcha-delivery.com") for _, f in frames):
        return DATADOME
    if any(d.get("turnstile_pending") for d in documents):
        return TURNSTILE
    for document, frame in frames:
        host = frame.hostname or ""
        if _host_is(host, "hcaptcha.com"):
            opened = "frame=challenge" in frame.fragment
            # An enclave holds the checkbox and the challenge, and is shown when it needs someone.
            widget = re.search(r"\bframe=(checkbox|enclave)\b", frame.fragment)
            if opened or (widget and not document.get("hcaptcha_done")):
                return HCAPTCHA
        if re.match(r"/recaptcha/(api2|enterprise)/", frame.path):
            opened = "/bframe" in frame.path
            # size=invisible is the badge many pages carry; it asks nothing of anyone.
            box = "/anchor" in frame.path and "size=invisible" not in frame.query
            if opened or (box and not document.get("recaptcha_done")):
                return RECAPTCHA
    return None
