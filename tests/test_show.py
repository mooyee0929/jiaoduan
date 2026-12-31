"""jiaoduan show: putting a tab in front of the person."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from jiaoduan.backends.web import window
from jiaoduan.backends.web.backend import WebBackend, WebOptions
from jiaoduan.core.errors import LayerError
from jiaoduan.engine import Engine
from tests.web_harness import pages_server, run


def test_a_process_without_a_window_is_not_in_front() -> None:
    assert window.activate_app(os.getppid()) is False


@pytest.mark.chrome
def test_show_brings_the_tab_and_its_chrome_forward(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[int] = []

    def raise_window(pid: int) -> bool:
        raised.append(pid)
        return True

    monkeypatch.setattr("jiaoduan.backends.web.backend.activate_app", raise_window)
    monkeypatch.setattr("jiaoduan.backends.web.backend.profile_owner", lambda _: 4242)

    async def scenario() -> None:
        # Marked as having a window, though none opens over the person's work.
        backend = WebBackend(WebOptions(
            tmp_path / "p", headless=False, extra_args=("--headless=new", "--use-mock-keychain"),
            downloads_dir=tmp_path / "d",
        ))
        engine = Engine({"web": backend})
        try:
            with pages_server() as host:
                await engine.open("a", f"http://{host}/basic.html")
                await engine.open("b", f"http://{host}/basic.html")
                assert await engine.show("web:1") == "showing web:1"
                assert raised == [4242]
                with pytest.raises(LayerError, match="not open"):
                    await engine.show("web:9")
        finally:
            await engine.stop()

    run(scenario())


@pytest.mark.chrome
def test_a_headless_browser_has_nothing_to_show(tmp_path: Path) -> None:
    async def scenario() -> None:
        engine = Engine({"web": WebBackend(WebOptions(tmp_path / "p", mock_keychain=True))})
        try:
            with pages_server() as host:
                await engine.open("a", f"http://{host}/basic.html")
                with pytest.raises(LayerError, match="no window"):
                    await engine.show("web:1")
        finally:
            await engine.stop()

    run(scenario())
