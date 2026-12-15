from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, cast

import pytest

from jiaoduan.backends.web.cdp import Connection
from jiaoduan.backends.web.page import JsonObject, Page
from jiaoduan.backends.web.targets import Targets
from jiaoduan.core.gate import Policy


class Recorder:
    def __init__(self) -> None:
        self.sent: list[tuple[str, JsonObject]] = []

    async def send(self, method: str, params: JsonObject) -> JsonObject:
        self.sent.append((method, params))
        return {"targetId": "t1"}


def _created(in_tabs: bool, context_id: str | None) -> JsonObject:
    recorder = Recorder()
    targets = Targets(
        lambda: cast(Connection, recorder), Path("/tmp"), net_gate=False,
        commit_policy=Policy.ASK, in_tabs=in_tabs,
    )
    page = cast(Page, object())
    targets.by_target["t1"] = page

    async def scenario() -> Any:
        return await targets.new_page(context_id=context_id)

    assert asyncio.run(scenario()) is page
    [(method, params)] = recorder.sent
    assert method == "Target.createTarget"
    return params


@pytest.mark.parametrize(
    ("in_tabs", "context_id", "new_window"),
    [(True, None, False), (False, None, True), (True, "ctx", True)],
)
def test_a_watched_browser_opens_tabs_except_for_separate_contexts(
    in_tabs: bool, context_id: str | None, new_window: bool
) -> None:
    params = _created(in_tabs, context_id)
    assert params["newWindow"] is new_window
    assert params["background"] is new_window
    assert params.get("browserContextId") == context_id
