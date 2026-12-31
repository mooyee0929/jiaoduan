"""Reading a tab: its accessibility tree across frames, its content, its file inputs, a picture."""

from __future__ import annotations

import asyncio
import importlib.resources
import json
import logging

from jiaoduan.backends.web.cdp import CdpError, CdpTimeout, Session
from jiaoduan.backends.web.page import JsonObject, Page, content_box
from jiaoduan.backends.web.scripts import HUMAN_CHECK_JS, WORLD
from jiaoduan.backends.web.tree import WebHandle, convert, dom_facts, mark_clickable
from jiaoduan.core.errors import NOT_ACTIONABLE, LayerError
from jiaoduan.core.humancheck import HumanCheck, classify
from jiaoduan.core.model import RawNode, Role

log = logging.getLogger(__name__)

_READ_ATTEMPTS = 4
_READ_RETRY = 0.1
_PREVIEW_TIMEOUT = 5.0
_HUMAN_CHECK_TIMEOUT = 2.0


async def read_tree(page: Page) -> list[RawNode]:
    if (
        page.cached_tree is not None
        and page.cached_generation == page.tracker.dom_generation
    ):
        return page.cached_tree
    for attempt in range(_READ_ATTEMPTS):
        try:
            tree = [await _read_page(page)]
            page.cached_tree = tree
            page.cached_generation = page.tracker.dom_generation
            return tree
        except CdpError as exc:  # the document was swapped under the read
            log.debug("tree read attempt %d failed: %s", attempt, exc)
            await asyncio.sleep(_READ_RETRY)
    tree = [await _read_page(page)]
    page.cached_tree = tree
    page.cached_generation = page.tracker.dom_generation
    return tree


async def _read_page(page: Page) -> RawNode:
    tree = await page.session.send("Page.getFrameTree")
    root = await _read_frame(page, page.session, tree["frameTree"], is_oopif=False)
    if root is None:
        return RawNode(None, Role.DOCUMENT, "RootWebArea", page.title)
    # A frame tree only lists frames in its own process; out-of-process ones are targets.
    for frame_id, child in tuple(page.frames.items()):
        await _attach_out_of_process(page, frame_id, child, root)
    return root


async def _attach_out_of_process(
    page: Page, frame_id: str, child: Session, root: RawNode
) -> None:
    try:
        parent, owner = await _owner_of(page, frame_id, child)
        tree = await child.send("Page.getFrameTree")
        subtree = await _read_frame(page, child, tree["frameTree"], is_oopif=True)
    except CdpError as exc:
        log.debug("skipping out-of-process frame %s: %s", frame_id, exc)
        return
    if subtree is None:
        return
    host = _find_handle(root, WebHandle(parent.session_id, owner))
    if host is not None:
        host.children.append(subtree)
        return
    # The iframe element is not in the tree. If it is not rendered either (a hidden step,
    # a closed tab), neither is its content; otherwise keep the content reachable.
    try:
        await content_box(parent, owner)
    except LayerError:
        return
    root.children.append(subtree)


async def _owner_of(page: Page, frame_id: str, child: Session) -> tuple[Session, int]:
    candidates = [page.session, *(s for s in page.frames.values() if s is not child)]
    last: CdpError | None = None
    for session in candidates:
        try:
            owner = await session.send("DOM.getFrameOwner", {"frameId": frame_id})
        except CdpError as exc:
            last = exc
            continue
        return session, int(owner["backendNodeId"])
    raise last or CdpError("DOM.getFrameOwner", 0, "no session owns the frame")


async def _read_frame(
    page: Page, session: Session, frame_node: JsonObject, is_oopif: bool
) -> RawNode | None:
    frame_id = frame_node["frame"]["id"]
    params: JsonObject = {} if is_oopif else {"frameId": frame_id}
    tree = await session.send("Accessibility.getFullAXTree", params)
    snapshot = await session.send(
        "DOMSnapshot.captureSnapshot", {"computedStyles": ["cursor"], "includeDOMRects": False}
    )
    facts = dom_facts(snapshot)
    root = convert(tree["nodes"], session.session_id, facts)
    if root is None:
        return None
    mark_clickable(root, session.session_id, facts)
    for child in frame_node.get("childFrames", []):
        await _attach_child(page, session, child, root)
    return root


async def _attach_child(
    page: Page, session: Session, child: JsonObject, parent_root: RawNode
) -> None:
    frame_id = child["frame"]["id"]
    try:
        owner = await session.send("DOM.getFrameOwner", {"frameId": frame_id})
        subtree = await _read_frame(page, session, child, is_oopif=False)
    except CdpError as exc:
        log.debug("skipping frame %s: %s", frame_id, exc)
        return
    if subtree is None:
        return
    host = _find_handle(parent_root, WebHandle(session.session_id, owner["backendNodeId"]))
    (host or parent_root).children.append(subtree)


def _find_handle(root: RawNode, handle: WebHandle) -> RawNode | None:
    stack = [root]
    while stack:
        node = stack.pop()
        if node.handle == handle:
            return node
        stack.extend(node.children)
    return None


async def extract_raw(page: Page, full: bool) -> JsonObject:
    source = (
        importlib.resources.files("jiaoduan.reading.extract")
        .joinpath("inpage.js")
        .read_text("utf-8")
    )
    expr = f"({source})({json.dumps({'full': full})})"
    params: JsonObject = {"expression": expr, "returnByValue": True}
    if page.tracker.main_frame_id:
        world = await page.session.send(
            "Page.createIsolatedWorld",
            {"frameId": page.tracker.main_frame_id, "worldName": WORLD},
        )
        params["contextId"] = int(world["executionContextId"])
    res = await page.session.send("Runtime.evaluate", params)
    value = res.get("result", {}).get("value")
    if not isinstance(value, dict):
        raise LayerError(NOT_ACTIONABLE, "could not extract structured content from page")
    return value


async def preview(page: Page, width: int) -> str:
    return (await viewport_picture(page, width))[0]


async def viewport_picture(page: Page, width: int) -> tuple[str, float, float, float]:
    """The visible part of a tab: a base64 JPEG, its width and height in CSS pixels, its scale."""
    metrics = await page.session.send("Page.getLayoutMetrics", timeout=_PREVIEW_TIMEOUT)
    view = metrics["cssVisualViewport"]
    client_width = max(1.0, float(view["clientWidth"]))
    client_height = max(1.0, float(view["clientHeight"]))
    scale = min(1.0, width / client_width)
    shot = await page.session.send("Page.captureScreenshot", {
        "format": "jpeg", "quality": 70, "fromSurface": True,
        "clip": {
            "x": view["pageX"], "y": view["pageY"], "width": client_width,
            "height": client_height, "scale": scale,
        },
    }, timeout=_PREVIEW_TIMEOUT)
    return str(shot["data"]), client_width, client_height, scale


async def file_inputs(page: Page) -> list[WebHandle]:
    found: list[WebHandle] = []
    for session in (page.session, *page.frames.values()):
        document = await session.send("DOM.getDocument", {"depth": -1, "pierce": True})
        stack = [document["root"]]
        while stack:
            node = stack.pop()
            attributes = node.get("attributes", [])
            pairs = dict(zip(attributes[0::2], attributes[1::2], strict=True))
            if node.get("nodeName") == "INPUT" and pairs.get("type", "").lower() == "file":
                found.append(WebHandle(session.session_id, int(node["backendNodeId"])))
            stack.extend(reversed(node.get("children", [])))
            stack.extend(node.get("shadowRoots", []))
            if "contentDocument" in node:
                stack.append(node["contentDocument"])
    return found


async def human_check(page: Page) -> HumanCheck | None:
    """The human check the tab is stuck on. While the page loads, the last answer stands."""
    if page.tracker.pending_dialog is not None or page.tracker.loading:
        return page.human_check
    top, *framed = await asyncio.gather(
        _check_facts(page.session), *(_check_facts(s) for s in page.frames.values())
    )
    if top is not None:
        page.human_check = classify(page.url, [top, *(f for f in framed if f is not None)])
    return page.human_check


async def _check_facts(session: Session) -> JsonObject | None:
    try:
        result = await asyncio.wait_for(
            session.send(
                "Runtime.evaluate", {"expression": HUMAN_CHECK_JS, "returnByValue": True}
            ),
            _HUMAN_CHECK_TIMEOUT,
        )
    except (CdpError, CdpTimeout, TimeoutError):
        return None
    value = result["result"].get("value")
    return value if isinstance(value, dict) else None
