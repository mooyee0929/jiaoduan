"""End-to-end Chrome tests for new AI-browser features."""

from __future__ import annotations

import http.server
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from jiaoduan.backends.web.backend import WebBackend, WebOptions
from jiaoduan.core.errors import DIALOG_OPEN, LayerError
from jiaoduan.core.gate import Gate, Policy
from jiaoduan.engine import Engine
from tests.web_harness import run

pytestmark = pytest.mark.chrome

HTML = """<!doctype html>
<title>AI Browser Fixture</title>
<main>
  <h1>Quarterly Summary</h1>
  <p>Revenue grew 15 percent year over year.</p>
  <table>
    <thead><tr><th>Region</th><th>Amount</th></tr></thead>
    <tbody><tr><td>TW</td><td>120</td></tr></tbody>
  </table>
  <form aria-label="Details">
    <label>Start date <input id="d" type="date"></label>
    <label>Volume <input id="r" type="range" min="0" max="100" value="20"></label>
    <div role="textbox" contenteditable="true" aria-label="Notes">hello</div>
  </form>
  <button id="ask" onclick="document.getElementById('out').textContent =
    prompt('Code?', '42')">Ask</button>
  <a id="dl" href="/report.csv" download="report.csv">Download CSV</a>
  <a id="sub" href="/page2.html">Next page</a>
  <p id="out" role="status"></p>
</main>
"""

HTML2 = """<!doctype html><title>Page 2</title><main><h1>Second</h1></main>"""


@contextmanager
def fixture_server() -> Iterator[str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/report.csv":
                data = b"col1,col2\na,1\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/csv")
                self.send_header("Content-Disposition", 'attachment; filename="report.csv"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            body = (HTML2 if self.path == "/page2.html" else HTML).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _ref(text: str, needle: str) -> str:
    for line in text.splitlines():
        if needle in line:
            found = re.search(r"\[(e\d+)\]", line)
            if found:
                return found.group(1)
    raise AssertionError(f"{needle!r} not in:\n{text}")


def test_nav_dialog_downloads_read_modes_and_extra_drivers(tmp_path: Path) -> None:
    async def scenario() -> None:
        with fixture_server() as host:
            backend = WebBackend(WebOptions(
                profile=tmp_path / "profile",
                headless=True,
                mock_keychain=True,
                downloads_dir=tmp_path / "downloads",
            ))
            engine = Engine({"web": backend}, gate=Gate(Policy.ALLOW))
            try:
                view = await engine.open("a", f"http://{host}/")
                # 1. Structured read modes
                md = await engine.read("a", mode="markdown")
                assert "# AI Browser Fixture" in md and "Revenue grew 15 percent" in md
                csv_out = await engine.read("a", mode="tables")
                assert "Region,Amount" in csv_out and "TW,120" in csv_out

                # 2. Extra form drivers: date, range, richtext
                schema = await engine.form("a")
                assert "date" in schema and "range" in schema and "richtext" in schema
                filled = await engine.fill("a", {
                    "Start date": "2026-12-14",
                    "Volume": "75",
                    "Notes": "updated note",
                })
                assert "3/3 ok" in filled

                # 3. JS prompt dialog control
                ask_ref = _ref(view, '"Ask"')
                dlg_out = await engine.act("a", ask_ref, "press")
                assert 'dialog prompt: "Code?"' in dlg_out
                with pytest.raises(LayerError) as blocked:
                    await engine.observe("a")
                assert blocked.value.code == DIALOG_OPEN
                answered = await engine.dialog("a", accept=True, text="999")
                assert "accepted" in answered
                after_dlg = await engine.observe("a")
                assert "999" in after_dlg

                # 4. Managed download
                dl_ref = _ref(after_dlg, '"Download CSV"')
                await engine.act("a", dl_ref, "press", expect={"download": r"\.csv$"})
                dl_list = engine.downloads("a")
                assert "completed" in dl_list and "report.csv" in dl_list

                # 5. In-tab navigation: goto -> back -> reload
                next_ref = _ref(after_dlg, '"Next page"')
                await engine.act("a", next_ref, "press")
                back_view = await engine.nav("a", "back")
                assert "Quarterly Summary" in back_view
                reloaded = await engine.nav("a", "reload")
                assert "Quarterly Summary" in reloaded

                # 6. Isolated BrowserContext
                iso = await engine.open("a", f"http://{host}/page2.html", context="isolated")
                assert "Second" in iso
            finally:
                await engine.stop()

    run(scenario())
