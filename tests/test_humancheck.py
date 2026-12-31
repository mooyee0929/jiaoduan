from __future__ import annotations

import pytest

from jiaoduan.core.expect import Scene, check
from jiaoduan.core.humancheck import DATADOME, HumanCheck, classify
from jiaoduan.core.model import Evidence, Settle

APPLY = "https://jobs.example.com/apply"
HCAPTCHA = "https://newassets.hcaptcha.com/captcha/v1/x/static/hcaptcha.html"
RECAPTCHA = "https://www.google.com/recaptcha/api2"


def kind(found: HumanCheck | None) -> str | None:
    return found.kind if found else None


@pytest.mark.parametrize(("url", "document", "expected"), [
    ("https://accounts.google.com/v3/signin/rejected?rrk=46", {}, "google-rejected"),
    ("https://accounts.google.com/v3/signin/identifier", {}, None),
    ("https://evil.example/v3/signin/rejected", {}, None),
    (APPLY, {"cloudflare_page": True, "turnstile_pending": True}, "cloudflare-page"),
    (APPLY, {"turnstile_pending": True}, "cloudflare-turnstile"),
    (APPLY, {"turnstile_pending": False}, None),
    (APPLY, {"frames": ["https://geo.captcha-delivery.com/captcha/?cid=1"]}, "datadome"),
    (APPLY, {"frames": ["https://captcha-delivery.com.evil.example/"]}, None),
    (APPLY, {"frames": [f"{HCAPTCHA}#frame=checkbox&id=0"]}, "hcaptcha"),
    (APPLY, {"frames": [f"{HCAPTCHA}#frame=checkbox&id=0"], "hcaptcha_done": True}, None),
    (APPLY, {"frames": [f"{HCAPTCHA}#frame=challenge&id=0"]}, "hcaptcha"),
    (APPLY, {"frames": [f"{RECAPTCHA}/anchor?k=1&size=normal"]}, "recaptcha"),
    (APPLY, {"frames": [f"{RECAPTCHA}/anchor?k=1&size=normal"], "recaptcha_done": True}, None),
    (APPLY, {"frames": [f"{RECAPTCHA}/anchor?k=1&size=invisible"]}, None),
    (APPLY, {"frames": [f"{RECAPTCHA}/bframe?k=1"]}, "recaptcha"),
    (APPLY, {"frames": ["https://www.youtube.com/embed/x"]}, None),
    (APPLY, {}, None),
])
def test_classify(url: str, document: dict[str, object], expected: str | None) -> None:
    assert kind(classify(url, [document])) == expected


def test_a_check_inside_an_embedded_form_counts() -> None:
    assert kind(classify(APPLY, [{}, {"turnstile_pending": True}])) == "cloudflare-turnstile"


@pytest.mark.parametrize(("found", "wanted", "ok"), [
    (DATADOME, True, True), (DATADOME, False, False), (None, False, True), (None, True, False),
])
def test_expect_human_check(found: HumanCheck | None, wanted: bool, ok: bool) -> None:
    result = check(Scene([], APPLY, Settle(True, 0), None, found), {"human_check": wanted})
    assert result.ok is ok
    assert result.evidence is (Evidence.TREE if ok else Evidence.NONE)


def test_an_hcaptcha_enclave_on_screen_needs_a_person() -> None:
    """Lever's kind: hidden until Submit, then shown with the pictures inside it."""
    src = "https://newassets.hcaptcha.com/captcha/v1/9/static/hcaptcha-enclave.html#frame=enclave&x=1"
    waiting = classify("https://jobs.lever.co/a/b/apply", [{"frames": [src]}])
    assert waiting is not None and waiting.kind == "hcaptcha"
    done = [{"frames": [src], "hcaptcha_done": True}]
    assert classify("https://jobs.lever.co/a/b/apply", done) is None
