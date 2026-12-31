"""One open tab's state, and the element primitives every part of the web backend shares."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from jiaoduan.backends.web.cdp import CdpError, Session
from jiaoduan.backends.web.netgate import NetGate
from jiaoduan.backends.web.settle import SettleTracker
from jiaoduan.backends.web.tree import WebHandle
from jiaoduan.core.errors import DIALOG_OPEN, INVALID_ARGS, NOT_ACTIONABLE, STALE_REF, LayerError
from jiaoduan.core.humancheck import HumanCheck
from jiaoduan.core.model import Handle, RawNode, Surface, SurfaceId

JsonObject = dict[str, Any]

GONE_MESSAGES = ("no node", "could not find node", "does not belong", "cannot find context")


@dataclass
class Page:
    surface: SurfaceId
    target_id: str
    session: Session
    tracker: SettleTracker = field(default_factory=SettleTracker)
    frames: dict[str, Session] = field(default_factory=dict)
    title: str = ""
    url: str = "about:blank"
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    guard_script: str | None = None
    armed_contexts: dict[str, set[int]] = field(default_factory=dict)
    reserved: bool = False
    load_seen: asyncio.Event = field(default_factory=asyncio.Event)
    chooser: JsonObject | None = None
    chooser_event: asyncio.Event = field(default_factory=asyncio.Event)
    context_id: str | None = None
    opener_target_id: str | None = None
    cached_generation: int = -1
    cached_tree: list[RawNode] | None = None
    netgate: NetGate | None = None
    dialog_event: asyncio.Event = field(default_factory=asyncio.Event)
    human_check: HumanCheck | None = None

    def invalidate(self) -> None:
        self.cached_tree = None
        self.cached_generation = -1

    def session_for(self, session_id: str) -> Session:
        if session_id == self.session.session_id:
            return self.session
        for session in self.frames.values():
            if session.session_id == session_id:
                return session
        raise LayerError(STALE_REF, "the frame holding that element is gone",
                         hint="call observe")


def describe(page: Page) -> Surface:
    return Surface(page.surface, "web", page.title, page.url)


def guard_no_dialog(page: Page) -> None:
    dlg = page.tracker.pending_dialog
    if dlg is not None:
        raise LayerError(
            DIALOG_OPEN,
            f"a {dlg.kind} dialog is blocking {page.surface}: {dlg.message!r}",
            hint="call dialog(accept=true|false, text=...) before continuing",
        )


def as_web(handle: Handle) -> WebHandle:
    if not isinstance(handle, WebHandle):
        raise LayerError(INVALID_ARGS, "that element does not belong to the web backend")
    return handle


def is_gone(error: CdpError) -> bool:
    detail = error.detail.lower()
    return any(word in detail for word in GONE_MESSAGES)


async def call_function_on(
    session: Session,
    backend_id: int,
    function: str,
    args: list[JsonObject] | None = None,
    by_value: bool = True,
) -> JsonObject:
    resolved = await session.send("DOM.resolveNode", {"backendNodeId": backend_id})
    object_id = resolved["object"]["objectId"]
    try:
        return await session.send("Runtime.callFunctionOn", {
            "functionDeclaration": function,
            "objectId": object_id,
            "arguments": args or [],
            "returnByValue": by_value,
        })
    finally:
        if by_value:
            await session.send("Runtime.releaseObject", {"objectId": object_id})


async def content_box(session: Session, backend_id: int) -> tuple[float, float, float, float]:
    try:
        result = await session.send("DOM.getContentQuads", {"backendNodeId": backend_id})
    except CdpError as exc:
        raise LayerError(NOT_ACTIONABLE, f"the element has no box: {exc.detail}") from exc
    for quad in result["quads"]:
        xs, ys = quad[0::2], quad[1::2]
        box = (min(xs), min(ys), max(xs), max(ys))
        if box[2] - box[0] >= 1 and box[3] - box[1] >= 1:
            return box
    raise LayerError(NOT_ACTIONABLE, "the element has no visible box")
