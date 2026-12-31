"""Human-check reporting against a real headless Chrome. Run with: pytest -m chrome"""

from __future__ import annotations

import asyncio

import pytest

from tests.test_web_chrome import ref
from tests.web_harness import engine_with_chrome, pages_server, run

pytestmark = pytest.mark.chrome

LINE = "human check [cloudflare-turnstile]"


def test_a_pending_check_is_reported_until_it_passes() -> None:
    async def scenario() -> None:
        with pages_server() as host:
            async with engine_with_chrome() as engine:
                text = await engine.open("a", f"http://{host}/human_check.html")
                assert LINE in text
                assert LINE in await engine.form("a")
                assert LINE in await engine.observe("a", query="Name")
                assert LINE not in await engine.act("a", ref(text, 'button "Pass"'), "press")
                assert "human check" not in await engine.observe("a")
                assert LINE in await engine.act("a", ref(text, 'button "Expire"'), "press")
    run(scenario())


def test_wait_returns_once_the_person_is_through() -> None:
    async def scenario() -> None:
        with pages_server() as host:
            async with engine_with_chrome() as engine:
                text = await engine.open("a", f"http://{host}/human_check.html")
                ok, _ = await engine.wait_result("a", {"human_check": False}, timeout=0.3)
                assert not ok
                waiting = asyncio.create_task(
                    engine.wait_result("a", {"human_check": False}, timeout=10)
                )
                await asyncio.sleep(0.5)
                assert not waiting.done()
                await engine.act("a", ref(text, 'button "Pass"'), "press")
                ok, said = await waiting
                assert ok, said
    run(scenario())


def test_ordinary_pages_report_nothing() -> None:
    async def scenario() -> None:
        with pages_server() as host:
            async with engine_with_chrome() as engine:
                assert "human check" not in await engine.open("a", f"http://{host}/basic.html")
    run(scenario())
