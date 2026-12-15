"""Unit tests for AI-browser features: secrets, extraction, netgate, settle, drag, drivers."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from pathlib import Path
from typing import TypeVar

import pytest

from jiaoduan.backends.web.forms import DateDriver, RangeDriver, RichtextDriver
from jiaoduan.backends.web.netgate import NetGate
from jiaoduan.backends.web.settle import SettleTracker
from jiaoduan.cli.commands import _parser
from jiaoduan.core.diff import Effect
from jiaoduan.core.errors import SECRET_REFUSED, LayerError
from jiaoduan.core.expect import Scene, check
from jiaoduan.core.gate import Gate, Policy
from jiaoduan.core.model import (
    Action,
    ActionKind,
    Delivery,
    DialogInfo,
    Evidence,
    Handle,
    Node,
    RequestRecord,
    Role,
    Settle,
    Surface,
    SurfaceId,
)
from jiaoduan.core.render import action_text
from jiaoduan.daemon.server import Daemon
from jiaoduan.engine import Engine
from jiaoduan.forms.schema import Probe
from jiaoduan.reading.direct.dom import parse_html
from jiaoduan.reading.direct.extract import extract_document
from jiaoduan.reading.direct.read import needs_browser
from jiaoduan.reading.extract.render import format_extraction
from jiaoduan.secrets import (
    TEXT,
    TOTP,
    FileSecretStore,
    MemorySecretStore,
    Secret,
)
from jiaoduan.secrets.totp import totp
from tests.fakes import SURFACE, FakeBackend, button, form, text, textbox

T = TypeVar("T")


def run(coro: Awaitable[T]) -> T:
    async def wrapper() -> T:
        return await coro

    return asyncio.run(wrapper())


def test_secrets_resolve_bind_to_origin_and_mask_output(tmp_path: Path) -> None:
    store = FileSecretStore(tmp_path / "vault.json")
    store.put(Secret("gh_pass", "correct-horse-99", ("https://github.com",), TEXT))
    store.put(Secret("gh_2fa", "JBSWY3DPEHPK3PXP", ("https://github.com",), TOTP))

    loaded = store.get("gh_pass")
    assert loaded is not None and loaded.value == "correct-horse-99"
    assert len(totp("JBSWY3DPEHPK3PXP", at=0)) == 6

    field = textbox(2, "Password")
    engine = Engine({"fake": FakeBackend([field])}, gate=Gate(Policy.ALLOW), secret_store=store)
    backend = engine.backend_for(SURFACE)
    assert isinstance(backend, FakeBackend)
    backend.location = "https://github.com/login"

    def apply(_: Handle, action: Action) -> None:
        field.value = action.text

    backend.on_perform = apply

    async def scenario() -> str:
        seen = await engine.observe("a", str(SURFACE))
        ref = seen.split("[e")[1].split("]")[0]
        return await engine.act("a", f"e{ref}", "set", "{{secret:gh_pass}}")

    out = run(scenario())
    assert "correct-horse-99" not in out
    assert "{{secret:gh_pass}}" in out

    backend.location = "https://evil.example/phish"
    with pytest.raises(LayerError) as err:
        run(engine.act("a", "e1", "set", "{{secret:gh_pass}}"))
    assert err.value.code == SECRET_REFUSED


def test_daemon_masks_secrets_in_errors() -> None:
    store = MemorySecretStore()
    store.put(Secret("tok", "super-secret-token-xyz", ("https://app.test",), TEXT))
    engine = Engine({"fake": FakeBackend([button(1, "Go")])}, secret_store=store)
    engine.secrets.resolve("{{secret:tok}}", "https://app.test/login")
    daemon = Daemon(engine)
    assert daemon.engine.mask("leaked super-secret-token-xyz here") == "leaked {{secret:tok}} here"


def test_extract_markdown_tables_and_records_and_direct_detection() -> None:
    raw = {
        "url": "https://example.org/report",
        "title": "Q4 Report",
        "blocks": [
            {"t": "h", "n": 1, "text": "Summary"},
            {"t": "p", "text": "Revenue grew by [15%][L1]."},
            {
                "t": "table",
                "n": 1,
                "header": ["Region", "Sales"],
                "rows": [["TW", "120"], ["JP", "95"]],
            },
        ],
        "links": [{"id": "L1", "url": "https://example.org/details", "text": "15%"}],
        "records": {
            "kind": "list",
            "total": 2,
            "items": [{"n": 1, "title": "Widget", "text": "$10"}],
        },
    }
    md = format_extraction(raw, "markdown", via="http")
    assert "# Q4 Report" in md and "via: http" in md
    assert "[15%](https://example.org/details)" in md

    csv_text = format_extraction(raw, "tables")
    assert "Region,Sales\nTW,120\nJP,95" in csv_text

    jsonl = format_extraction(raw, "records")
    assert '"title": "Widget"' in jsonl

    static_doc = parse_html(
        "<html><body><h1>Docs</h1><p>Plain static text.</p></body></html>",
        "https://example.org/docs",
    )
    static_raw = extract_document(static_doc)
    assert needs_browser(static_doc, static_raw) == ""

    spa_doc = parse_html(
        '<html><body><div id="root"></div><script src="/app.js"></script></body></html>',
        "https://example.org/app",
    )
    spa_raw = extract_document(spa_doc)
    assert needs_browser(spa_doc, spa_raw) != ""


def test_settle_tracker_diagnostics_dialogs_downloads_and_opened_surfaces() -> None:
    clock_now = [10.0]
    tracker = SettleTracker(clock=lambda: clock_now[0])
    mark = tracker.mark()
    tracker.on_request({"requestId": "r1", "type": "XHR", "request": {"method": "POST", "url": "https://x/api/save"}})
    tracker.on_response({"requestId": "r1", "response": {"status": 422}})
    tracker.record_error_body("r1", '{"error": "Email already taken"}')
    tracker.on_finished({"requestId": "r1"})
    tracker.on_error("js: TypeError: x is undefined")
    tracker.on_opened_surface(Surface(SurfaceId("web:2"), "web", "OAuth", "https://auth.x"))
    tracker.on_download_begin("g1", "export.csv", "/tmp/export.csv")
    tracker.on_download_progress("g1", 1024, 1024, "completed")
    tracker.set_dialog(DialogInfo("confirm", "Delete project?"))

    assert tracker.poll(mark) is True
    settle = tracker.result(mark, True)
    assert settle.requests[0].body == '{"error": "Email already taken"}'

    text_out = action_text(
        "press", None, Delivery.DELIVERED, Evidence.NONE, Effect(settle=settle), (), (),
    )
    assert '+ opened surface web:2 "OAuth"' in text_out
    assert 'download completed: "export.csv" (1024B) -> /tmp/export.csv' in text_out
    assert 'dialog confirm: "Delete project?"' in text_out
    assert "page_error: js: TypeError: x is undefined" in text_out

    dl_expect = check(Scene((), "https://x", settle, None), {"download": r"\.csv$"})
    assert dl_expect.ok
    stable_expect = check(Scene((), "https://x", settle, None), {"stable_ms": 200})
    assert stable_expect.ok


def test_engine_claims_opened_surfaces_and_supports_drag_scroll_and_failed_details() -> None:
    btn = button(1, "Pop")
    target = button(2, "Drop")
    backend = FakeBackend([form(10, "Board", btn, target, text("Hidden at bottom"))])
    backend.settle_result = Settle(
        True,
        15,
        opened_surfaces=(Surface(SurfaceId("web:9"), "web", "Popup", "https://example.org/pop"),),
        requests=(RequestRecord("POST", "/api/save", 422, body='{"msg":"bad"}'),),
    )
    engine = Engine({"fake": backend}, gate=Gate(Policy.ALLOW))

    async def scenario() -> tuple[str, str, str]:
        seen = await engine.observe("agent-1", str(SURFACE))
        r1 = await engine.act("agent-1", "e2", "press")
        assert engine.claims.owner(SurfaceId("web:9")) == "agent-1"
        r2 = await engine.act("agent-1", "e2", "drag", "e3")
        r3 = await engine.act("agent-1", "e2", "drag", "40,-20")
        return seen, r1, r2 + "\n" + r3

    _, r1, r_drag = run(scenario())
    assert '{"msg":"bad"}' in r1
    assert backend.performed[1][1].kind is ActionKind.DRAG
    assert backend.performed[1][1].target_handle == 2
    assert backend.performed[2][1].offset == (40.0, -20.0)
    assert "drag" in r_drag


def test_netgate_policy_decisions() -> None:
    class _DummySession:
        def on(self, *_: object) -> None: ...
        async def send(self, *_: object) -> dict[str, object]:
            return {}

    gate = NetGate(_DummySession(), lambda: "https://app.example/form", Policy.ASK)  # type: ignore[arg-type]
    assert gate._decide("GET", "https://other.example/x")[0] is True
    ok, reason = gate._decide("POST", "https://other.example/steal")
    assert not ok and "cross-origin" in reason
    ok2, _ = gate._decide("POST", "https://app.example/save")
    assert not ok2
    gate.arm(2.0)
    assert gate._decide("POST", "https://app.example/save")[0] is True


def test_extra_form_drivers_and_cli_parsing() -> None:
    from jiaoduan.core.model import Locator

    node = Node(
        handle=1, role=Role.TEXTBOX, native_role="input", name="Start", value="",
        states=frozenset(), depth=0, actionable=True, container=False,
        locator=Locator(Role.TEXTBOX, "Start"),
    )
    assert DateDriver().match(node, Probe(tag="INPUT", input_type="date")) > 0
    assert RangeDriver().match(node, Probe(tag="INPUT", input_type="range")) > 0
    assert RichtextDriver().match(node, Probe(tag="DIV", input_type="richtext")) > 0

    parser = _parser()
    assert parser.parse_args(["nav", "back"]).action == "back"
    assert parser.parse_args(["fetch", "example.com", "--mode", "tables"]).mode == "tables"
    assert parser.parse_args(["dialog", "accept", "ok"]).decision == "accept"
    assert parser.parse_args(["downloads"]).command == "downloads"
    assert parser.parse_args(["open", "example.com", "--context", "isolated"]).context == "isolated"
    assert parser.parse_args(["secret", "add", "gh", "--origin", "https://github.com"]).name == "gh"
