"""The tool definitions a model actually sees."""

from __future__ import annotations

import asyncio
from typing import Any

from jiaoduan.daemon.client import Client
from jiaoduan.mcp.server import build_server


def tools(pointer: bool = False) -> dict[str, Any]:
    server = build_server(Client("test", spawn=False), pointer=pointer)
    return {tool.name: tool for tool in asyncio.run(server.list_tools())}


def test_every_documented_tool_is_offered_and_nothing_approves_gates() -> None:
    names = set(tools())
    assert names == {
        "surfaces", "open", "nav", "observe", "act", "key", "read", "fetch", "dialog",
        "downloads", "wait", "form", "fill", "tools", "call", "report", "request_approval",
    }
    # request_approval only asks: the daemon shows the person a Touch ID sheet and their answer
    # decides (tests/test_daemon.py). No other tool may touch gates at all.
    others = names - {"request_approval"}
    assert not any("gate" in name or "approve" in name for name in others)


def test_request_approval_asks_the_person_rather_than_approving() -> None:
    description = tools()["request_approval"].description or ""
    assert description.startswith("Ask the person")
    assert "Touch ID" in description


def test_act_offers_every_engine_action() -> None:
    from jiaoduan.core.model import ActionKind

    schema = tools()["act"].input_schema["properties"]["action"]
    offered = set(schema.get("enum") or [option["const"] for option in schema["anyOf"]])
    assert offered == {kind.value for kind in ActionKind}


def test_look_and_pointer_are_offered_only_when_turned_on() -> None:
    from jiaoduan.core.model import GestureKind

    offered = tools(pointer=True)
    assert set(offered) - set(tools()) == {"look", "pointer"}
    assert not any("gate" in name or "approve" in name for name in offered
                   if name != "request_approval")
    schema = offered["pointer"].input_schema["properties"]["action"]
    actions = set(schema.get("enum") or [option["const"] for option in schema["anyOf"]])
    assert actions == {kind.value for kind in GestureKind}


def test_the_instructions_mention_pictures_only_when_they_exist() -> None:
    from jiaoduan.daemon.client import Client as DaemonClient

    def instructions(pointer: bool) -> str:
        return build_server(DaemonClient("test", spawn=False), pointer=pointer).instructions or ""

    assert "look" not in instructions(False).split("without screenshots", 1)[1]
    assert "pointer(action, x, y)" in instructions(True)


def test_the_instructions_say_a_rule_may_approve_a_commit_or_it_may_still_wait() -> None:
    from jiaoduan.daemon.client import Client as DaemonClient

    text = build_server(DaemonClient("test", spawn=False), pointer=False).instructions or ""
    assert "rule the person applied with Touch ID" in text
    assert "or still return COMMIT_GATED" in text
