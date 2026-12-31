"""Working in a person's own Chrome, played by a second headless one. Run with: pytest -m chrome"""

from __future__ import annotations

import asyncio
import json
import subprocess
import urllib.request
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from jiaoduan.backends.web.backend import WebBackend, WebOptions
from jiaoduan.backends.web.launch import find_chrome
from jiaoduan.core.errors import LayerError
from jiaoduan.core.gate import Gate, Policy
from jiaoduan.engine import Engine
from tests.test_web_chrome import ref
from tests.web_harness import pages_server, run

pytestmark = pytest.mark.chrome

MINE = "data:text/html,<title>my bank</title><p>balance"


class Person:
    """A Chrome that somebody else started and is using."""

    def __init__(self, profile: Path) -> None:
        self.profile = profile
        self.process: subprocess.Popen[bytes] | None = None

    async def start(self) -> None:
        port_file = self.profile / "DevToolsActivePort"
        port_file.unlink(missing_ok=True)
        self.process = subprocess.Popen(
            [find_chrome(), f"--user-data-dir={self.profile}", "--headless=new",
             "--use-mock-keychain", "--no-first-run", "--remote-debugging-port=0", MINE],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(150):
            if port_file.exists() and port_file.read_text().count("\n") >= 1:
                return
            await asyncio.sleep(0.1)
        raise AssertionError("Chrome did not start")

    def quit(self) -> None:
        if self.process is not None:
            self.process.terminate()
            self.process.wait(15)

    def tabs(self) -> list[dict[str, Any]]:
        port = (self.profile / "DevToolsActivePort").read_text().split("\n")[0]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as answer:
            return [t for t in json.load(answer) if t["type"] == "page"]


@asynccontextmanager
async def attached(tmp_path: Path) -> AsyncIterator[tuple[Engine, Person]]:
    person = Person(tmp_path / "person")
    person.profile.mkdir()
    await person.start()
    backend = WebBackend(WebOptions(tmp_path / "unused", attach=person.profile, headless=False,
                                    downloads_dir=tmp_path / "downloads"))
    engine = Engine({"chrome": backend}, gate=Gate(Policy.ASK))
    try:
        yield engine, person
    finally:
        await engine.stop()
        person.quit()


def test_works_in_its_own_tab_and_never_sees_the_persons(tmp_path: Path) -> None:
    async def scenario() -> None:
        with pages_server() as host:
            async with attached(tmp_path) as (engine, person):
                text = await engine.open("a", f"http://{host}/basic.html", kind="chrome")
                assert text.startswith("chrome:1 ")
                done = await engine.act("a", ref(text, 'textbox "Name"'), "set", "Ada")
                assert "Ada" in done
                assert "bank" not in await engine.list_surfaces("a")
                assert len((await engine.list_surfaces("a")).splitlines()) == 1

                await engine.stop()
                titles = [t["title"] for t in person.tabs()]
                assert "my bank" in titles, "stopping must leave the person's browser alone"
                assert len(titles) == 2, "and the tab, so the person can finish in it"
    run(scenario())


def test_tabs_our_tab_opens_are_ours(tmp_path: Path) -> None:
    async def scenario() -> None:
        with pages_server() as host:
            async with attached(tmp_path) as (engine, _):
                text = await engine.open("a", f"http://{host}/opener.html", kind="chrome")
                await engine.act("a", ref(text, 'button "Popup"'), "press")
                await engine.act("a", ref(text, 'link "New tab"'), "press")
                for _ in range(30):
                    listing = await engine.list_surfaces("a")
                    if listing.count("/basic.html\" http") == 2:
                        break
                    await asyncio.sleep(0.1)
                assert listing.count("/basic.html\" http") == 2, listing
                assert "bank" not in listing
    run(scenario())


@pytest.mark.parametrize("url", ["chrome://settings", "file:///etc/hosts", "data:text/html,x"])
def test_only_web_pages_open(tmp_path: Path, url: str) -> None:
    async def scenario() -> None:
        backend = WebBackend(WebOptions(tmp_path, attach=tmp_path, headless=False))
        with pytest.raises(LayerError, match="only http"):
            await backend.open(url)
    run(scenario())


def test_connects_again_after_the_person_restarts_chrome(tmp_path: Path) -> None:
    async def scenario() -> None:
        with pages_server() as host:
            async with attached(tmp_path) as (engine, person):
                await engine.open("a", f"http://{host}/basic.html", kind="chrome")
                person.quit()
                await person.start()
                text = await engine.open("a", f"http://{host}/basic.html", kind="chrome")
                assert 'textbox "Name"' in text
                assert len((await engine.list_surfaces("a")).splitlines()) == 1
    run(scenario())
