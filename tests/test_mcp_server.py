"""The tool definitions a model actually sees."""

from __future__ import annotations

import asyncio
from typing import Any

from jiaoduan.daemon.client import Client
from jiaoduan.mcp.server import build_server


def tools() -> dict[str, Any]:
    server = build_server(Client("test", spawn=False))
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


def test_act_can_be_pinned_to_a_surface_as_from_the_cli() -> None:
    properties = tools()["act"].input_schema["properties"]
    assert "surface" in properties
