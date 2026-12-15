"""Acting on elements with trusted input: aiming the pointer, clicking, typing, scrolling."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from jiaoduan.backends.web import keys as keymap
from jiaoduan.backends.web.cdp import Session
from jiaoduan.backends.web.page import (
    JsonObject,
    Page,
    as_web,
    call_function_on,
    content_box,
)
from jiaoduan.backends.web.scripts import (
    CARET_END_JS,
    CENTER_JS,
    HIT_JS,
    IS_FILE_INPUT_JS,
    LABEL_OF_JS,
    SCROLL_JS,
    SELECT_ALL_JS,
)
from jiaoduan.backends.web.tree import WebHandle
from jiaoduan.core.errors import (
    INVALID_ARGS,
    NOT_ACTIONABLE,
    NOT_SUPPORTED,
    STALE_REF,
    LayerError,
)
from jiaoduan.core.model import Action, ActionKind, Delivery

INPUT_TIMEOUT = 5.0
_CHOOSER_WAIT = 3.0
_STABLE_ATTEMPTS = 12
_STABLE_WAIT = 0.03
_SCROLL_FRACTION = 0.8


class Actor:
    """Turns actions into input events; keeps input that a JS dialog interrupted alive."""

    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()

    async def perform(self, page: Page, web: WebHandle, action: Action) -> Delivery:
        kind = action.kind
        handlers: dict[ActionKind, Callable[[], Awaitable[Delivery]]] = {
            ActionKind.PRESS: lambda: self._click(page, web, 1, "left"),
            ActionKind.DOUBLE: lambda: self._click(page, web, 2, "left"),
            ActionKind.RIGHT: lambda: self._click(page, web, 1, "right"),
            ActionKind.HOVER: lambda: self._hover(page, web),
            ActionKind.FOCUS: lambda: _focus(page, web),
            ActionKind.SET: lambda: self._set_text(page, web, action.text or ""),
            ActionKind.APPEND: lambda: _append_text(page, web, action.text or ""),
            ActionKind.SCROLL: lambda: _scroll(page, web, action.direction),
            ActionKind.SCROLL_TO: lambda: _scroll_to(page, web),
            ActionKind.DRAG: lambda: self._drag(page, web, action),
            ActionKind.UPLOAD: lambda: self._upload(page, web, action.paths),
        }
        handler = handlers.get(kind)
        if handler is None:
            raise LayerError(NOT_SUPPORTED, f"{kind.value} is handled by a widget driver")
        return await handler()

    async def _send_may_open_dialog(
        self, page: Page, method: str, params: JsonObject
    ) -> None:
        """Send an input event that may trigger a synchronous JS alert/confirm/prompt."""
        send_task = asyncio.create_task(
            page.session.send(method, params, timeout=INPUT_TIMEOUT)
        )
        dlg_task = asyncio.create_task(page.dialog_event.wait())
        done, pending = await asyncio.wait(
            {send_task, dlg_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            if task is dlg_task:
                task.cancel()
            else:
                self._tasks.add(task)
                task.add_done_callback(self._finish_deferred_input)
        if send_task in done:
            await send_task

    def _finish_deferred_input(self, task: asyncio.Task[object]) -> None:
        self._tasks.discard(task)
        if not task.cancelled():
            task.exception()

    async def _click(self, page: Page, web: WebHandle, count: int, button: str) -> Delivery:
        x, y = await _aim(page, web)
        send = page.session.send
        pointer = {"x": x, "y": y}
        page.dialog_event.clear()
        await send("Input.dispatchMouseEvent", {"type": "mouseMoved", **pointer},
                   timeout=INPUT_TIMEOUT)
        for click in range(1, count + 1):
            for phase in ("mousePressed", "mouseReleased"):
                await self._send_may_open_dialog(
                    page,
                    "Input.dispatchMouseEvent",
                    {"type": phase, **pointer, "button": button, "clickCount": click},
                )
                if page.dialog_event.is_set():
                    return Delivery.DELIVERED
        return Delivery.DELIVERED

    async def _hover(self, page: Page, web: WebHandle) -> Delivery:
        x, y = await _aim(page, web)
        await page.session.send(
            "Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y},
            timeout=INPUT_TIMEOUT,
        )
        return Delivery.DELIVERED

    async def _set_text(self, page: Page, web: WebHandle, text: str) -> Delivery:
        session = page.session_for(web.session_id)
        await call_function_on(session, web.backend_id, SELECT_ALL_JS)
        if text:
            await session.send("Input.insertText", {"text": text}, timeout=INPUT_TIMEOUT)
        else:
            await self.press_stroke(page, session, keymap.parse_chord("Backspace"))
        return Delivery.DELIVERED

    async def _drag(self, page: Page, web: WebHandle, action: Action) -> Delivery:
        sx, sy = await _aim(page, web)
        if action.target_handle is not None:
            target = as_web(action.target_handle)
            tx, ty = await _aim(page, target)
        elif action.offset is not None:
            tx, ty = sx + action.offset[0], sy + action.offset[1]
        else:
            raise LayerError(INVALID_ARGS, "drag needs a target ref or dx,dy offset")
        send = page.session.send
        await send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": sx, "y": sy},
                   timeout=INPUT_TIMEOUT)
        await send("Input.dispatchMouseEvent",
                   {"type": "mousePressed", "x": sx, "y": sy, "button": "left", "clickCount": 1},
                   timeout=INPUT_TIMEOUT)
        steps = 8
        for step in range(1, steps + 1):
            frac = step / steps
            mx = sx + (tx - sx) * frac
            my = sy + (ty - sy) * frac
            await send("Input.dispatchMouseEvent",
                       {"type": "mouseMoved", "x": mx, "y": my, "button": "left"},
                       timeout=INPUT_TIMEOUT)
        await send("Input.dispatchMouseEvent",
                   {"type": "mouseReleased", "x": tx, "y": ty, "button": "left", "clickCount": 1},
                   timeout=INPUT_TIMEOUT)
        return Delivery.DELIVERED

    async def _upload(self, page: Page, web: WebHandle, paths: tuple[str, ...]) -> Delivery:
        missing = [p for p in paths if not Path(p).is_file()]
        if missing:
            raise LayerError(INVALID_ARGS, f"no such file: {missing[0]}")
        session = page.session_for(web.session_id)
        files = [str(Path(p).resolve()) for p in paths]
        kind = await call_function_on(session, web.backend_id, IS_FILE_INPUT_JS)
        if kind["result"].get("value"):
            await session.send(
                "DOM.setFileInputFiles", {"files": files, "backendNodeId": web.backend_id}
            )
            return Delivery.DELIVERED
        # Real pages hide the file input behind a button; press it and fill the chooser it
        # opens. Choosers are intercepted, so no OS dialog ever appears.
        page.chooser = None
        page.chooser_event.clear()
        await self._click(page, web, 1, "left")
        try:
            await asyncio.wait_for(page.chooser_event.wait(), _CHOOSER_WAIT)
        except TimeoutError as exc:
            raise LayerError(
                NOT_ACTIONABLE, "pressing it opened no file chooser",
                delivery=Delivery.DELIVERED,
                hint="upload to the control that opens the file picker, or to the file input",
            ) from exc
        chooser: JsonObject = page.chooser or {}
        await session.send(
            "DOM.setFileInputFiles",
            {"files": files, "backendNodeId": int(chooser["backendNodeId"])},
        )
        return Delivery.DELIVERED

    async def press_stroke(
        self, page: Page | None, session: Session, stroke: keymap.KeyStroke
    ) -> None:
        base: JsonObject = {
            "key": stroke.key, "code": stroke.code,
            "windowsVirtualKeyCode": stroke.virtual, "nativeVirtualKeyCode": stroke.virtual,
            "modifiers": stroke.modifiers,
        }
        down: JsonObject = {**base, "type": "keyDown" if stroke.text else "rawKeyDown"}
        if stroke.text:
            down["text"] = stroke.text
            down["unmodifiedText"] = stroke.text
        if stroke.commands:
            down["commands"] = list(stroke.commands)
        if page is not None and session is page.session:
            await self._send_may_open_dialog(page, "Input.dispatchKeyEvent", down)
            if page.dialog_event.is_set():
                return
            await self._send_may_open_dialog(
                page, "Input.dispatchKeyEvent", {**base, "type": "keyUp"}
            )
            return
        await session.send("Input.dispatchKeyEvent", down, timeout=INPUT_TIMEOUT)
        await session.send(
            "Input.dispatchKeyEvent", {**base, "type": "keyUp"}, timeout=INPUT_TIMEOUT
        )


async def _frame_offset(page: Page, session: Session) -> tuple[float, float]:
    """Where an out-of-process frame sits in the page; input always goes to the page."""
    if session is page.session:
        return (0.0, 0.0)
    target_id = next(t for t, s in page.frames.items() if s is session)
    owner = await page.session.send("DOM.getFrameOwner", {"frameId": target_id})
    quads = await page.session.send(
        "DOM.getContentQuads", {"backendNodeId": owner["backendNodeId"]}
    )
    quad = quads["quads"][0]
    return (float(quad[0]), float(quad[1]))


async def _pointer_target(session: Session, web: WebHandle) -> int:
    """Elements that are visually hidden, such as custom checkboxes, click through a label."""
    try:
        await content_box(session, web.backend_id)
    except LayerError:
        resolved = await call_function_on(session, web.backend_id, LABEL_OF_JS, by_value=False)
        label_object = resolved["result"].get("objectId")
        if label_object is None:
            raise
        described = await session.send("DOM.describeNode", {"objectId": label_object})
        await session.send("Runtime.releaseObject", {"objectId": label_object})
        return int(described["node"]["backendNodeId"])
    return web.backend_id


async def _stable_point(session: Session, backend_id: int) -> tuple[float, float]:
    await session.send("DOM.scrollIntoViewIfNeeded", {"backendNodeId": backend_id})
    previous = None
    for _ in range(_STABLE_ATTEMPTS):
        box = await content_box(session, backend_id)
        if box == previous:
            return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        previous = box
        await asyncio.sleep(_STABLE_WAIT)
    raise LayerError(NOT_ACTIONABLE, "the element kept moving", hint="retry after it settles")


async def _covering(session: Session, backend_id: int, x: float, y: float) -> str | None:
    """The name of whatever sits on top of the element at (x, y), or None when nothing does."""
    result = await call_function_on(session, backend_id, HIT_JS, [{"value": x}, {"value": y}])
    verdict = result["result"].get("value") or {}
    return None if verdict.get("ok") else str(verdict.get("name", "unknown"))


async def _aim(page: Page, web: WebHandle) -> tuple[float, float]:
    session = page.session_for(web.session_id)
    backend = await _pointer_target(session, web)
    x, y = await _stable_point(session, backend)
    cover = await _covering(session, backend, x, y)
    if cover is not None:
        # Sticky headers and footers cover elements near the viewport edge.
        await call_function_on(session, backend, CENTER_JS)
        x, y = await _stable_point(session, backend)
        cover = await _covering(session, backend, x, y)
    if cover is not None:
        raise LayerError(
            NOT_ACTIONABLE,
            f"something else is on top of the element: {cover}",
            hint="close the overlay or scroll, then retry",
        )
    offset_x, offset_y = await _frame_offset(page, session)
    return x + offset_x, y + offset_y


async def _focus(page: Page, web: WebHandle) -> Delivery:
    session = page.session_for(web.session_id)
    await session.send("DOM.focus", {"backendNodeId": web.backend_id})
    return Delivery.DELIVERED


async def _append_text(page: Page, web: WebHandle, text: str) -> Delivery:
    session = page.session_for(web.session_id)
    await call_function_on(session, web.backend_id, CARET_END_JS)
    await session.send("Input.insertText", {"text": text}, timeout=INPUT_TIMEOUT)
    return Delivery.DELIVERED


async def _scroll(page: Page, web: WebHandle, direction: str) -> Delivery:
    session = page.session_for(web.session_id)
    vectors = {
        "up": (0, -_SCROLL_FRACTION), "down": (0, _SCROLL_FRACTION),
        "left": (-_SCROLL_FRACTION, 0), "right": (_SCROLL_FRACTION, 0),
    }
    dx, dy = vectors[direction]
    res = await call_function_on(
        session, web.backend_id, SCROLL_JS, [{"value": dx}, {"value": dy}]
    )
    info = res.get("result", {}).get("value")
    if isinstance(info, dict) and info.get("gone"):
        raise LayerError(
            STALE_REF, "the element left the page before it could be scrolled",
            hint="call observe and use a ref from it",
        )
    if isinstance(info, dict):
        pct = info.get("pct", 0)
        edge = " | at bottom" if info.get("atBottom") else ""
        page.tracker.note(f"scrolled {direction} ({pct}%{edge})")
    return Delivery.DELIVERED


async def _scroll_to(page: Page, web: WebHandle) -> Delivery:
    session = page.session_for(web.session_id)
    await call_function_on(session, web.backend_id, CENTER_JS)
    return Delivery.DELIVERED
