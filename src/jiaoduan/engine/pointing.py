"""look and pointer: a picture of a surface, and real pointer input at its pixels.

They are for what the accessibility tree cannot reach (canvases, games, custom-drawn
controls), and both are off until the person turns them on. A picture is not masked the way
text is, and pointer input moves the person's pointer and brings the app to the front.

The commit gate still applies. A click lands on whatever the tree shows at that point: when
that is a commit, the click waits for a person like a press would. When the tree shows
nothing there, the layer cannot tell what the click does, so it waits for a person too.
"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

from jiaoduan.core import render
from jiaoduan.core.diff import diff
from jiaoduan.core.errors import (
    INVALID_ARGS,
    NOT_ACTIONABLE,
    NOT_SUPPORTED,
    PERMISSION_DENIED,
    LayerError,
)
from jiaoduan.core.gate import commit_reason
from jiaoduan.core.model import (
    Delivery,
    Evidence,
    Frame,
    Gesture,
    GestureKind,
    Looking,
    Node,
    Pointing,
    SurfaceId,
)
from jiaoduan.core.trace import Trace, TraceRecord
from jiaoduan.engine.acting import require_commit
from jiaoduan.engine.outcome import failed_requests, replaced_view

if TYPE_CHECKING:
    from jiaoduan.engine.facade import Engine

DEFAULT_WIDTH = 1024
_MIN_WIDTH = 200
_MAX_WIDTH = 1600
_COMMITTING = frozenset({GestureKind.CLICK, GestureKind.DOUBLE, GestureKind.DRAG})
_GESTURES = {kind.value: kind for kind in GestureKind}
UNSEEN = "the accessibility tree does not show what is there"


def require_enabled(engine: Engine) -> None:
    if not engine.pointer_enabled:
        raise LayerError(
            PERMISSION_DENIED, "look and pointer are off",
            hint="observe and act on refs instead; a person can turn them on with "
            "`jiaoduan settings pointer on`",
        )


async def look(engine: Engine, agent: str, surface: str | None, width: int) -> str:
    """A JSON object: the picture as base64 JPEG and one line about it."""
    require_enabled(engine)
    chosen = engine.surfaces.choose(agent, surface)
    backend = engine.backend_for(chosen)
    if not isinstance(backend, Looking):
        raise LayerError(NOT_SUPPORTED, f"{chosen} cannot be looked at")
    async with engine.surfaces.lock(chosen):
        picture = await backend.look(chosen, max(_MIN_WIDTH, min(width, _MAX_WIDTH)))
        info = await backend.describe(chosen)
    engine.state(agent).frames[chosen] = picture.frame
    pixel_width, pixel_height = picture.frame.pixels
    usage = (
        "pointer(x, y) takes pixels of this picture"
        if isinstance(backend, Pointing)
        else "this surface takes no pointer input; act on refs"
    )
    size = f"{pixel_width}x{pixel_height} picture"
    text = engine.received(
        agent, info, engine.mask(f"{chosen} {render.quote(info.title, 80)} | {size}; {usage}")
    )
    return json.dumps({"text": text, "jpeg": picture.jpeg})


def gesture_of(
    action: str, x: float, y: float, to: tuple[float, float] | None, lines: int
) -> Gesture:
    kind = _GESTURES.get(action)
    if kind is None:
        raise LayerError(INVALID_ARGS, f"unknown pointer action {action!r}; one of "
                         f"{sorted(_GESTURES)}")
    if kind is GestureKind.DRAG and to is None:
        raise LayerError(INVALID_ARGS, "drag needs to=[x, y]")
    if kind is GestureKind.SCROLL and lines == 0:
        raise LayerError(INVALID_ARGS, "scroll needs lines: positive scrolls down")
    return Gesture(kind, x, y, to if kind is GestureKind.DRAG else None, lines)


async def pointer(
    engine: Engine,
    trace: Trace,
    agent: str,
    gesture: Gesture,
    surface: str | None,
    gate: str | None,
    settle_budget: float,
) -> str:
    require_enabled(engine)
    chosen = engine.surfaces.choose(agent, surface)
    backend = engine.backend_for(chosen)
    if not isinstance(backend, Pointing):
        raise LayerError(
            NOT_SUPPORTED, f"{chosen} takes no pointer input",
            hint="on a web page, act on refs: press, hover and drag are there",
        )
    frame = engine.state(agent).frames.get(chosen)
    if frame is None:
        raise LayerError(NOT_ACTIONABLE, f"no picture of {chosen} yet", hint="call look first")
    verb = f"pointer {gesture.kind.value} at {_where(gesture)}"
    started = time.monotonic()
    # Real input is global: two agents moving the one pointer would collide.
    async with engine.pointer_lock, engine.surfaces.lock(chosen):
        before, _ = await engine.read_surface(agent, chosen)
        under = await _nodes_at(backend, frame, before, gesture.x, gesture.y)
        target = under[0] if under else None
        committing = False
        if gesture.kind in _COMMITTING:
            landing = under
            if gesture.to is not None:
                landing = await _nodes_at(backend, frame, before, *gesture.to)
            committing = await _check_commit(engine, agent, chosen, gesture, landing, gate)
        mark = backend.begin(chosen)
        delivery = await backend.point(frame, gesture)
        if committing and delivery is Delivery.DELIVERED:
            engine.provenance.committed(agent, chosen)
        settle = await backend.settle(chosen, mark, settle_budget)
        engine.surfaces.claim_opened(agent, settle)
        after, sync = await engine.read_surface(agent, chosen)
        info = await backend.describe(chosen)
    effect = diff(before, after, sync, settle)
    warnings = ["pointer input is not verified: look again, or observe, to check the result"]
    warnings += failed_requests(settle)
    view = replaced_view(after) if effect.page_replaced else None
    trace.write(TraceRecord(
        agent=agent, surface=chosen, op="pointer", ok=True, action=gesture.kind.value,
        ms=int((time.monotonic() - started) * 1000), delivery=delivery.value,
        evidence=Evidence.NONE.label, url=info.location,
    ))
    return engine.received(agent, info, engine.mask(render.action_text(
        verb, target, delivery, Evidence.NONE, effect, (), warnings, view
    )))


def _where(gesture: Gesture) -> str:
    start = f"({gesture.x:g}, {gesture.y:g})"
    if gesture.to is not None:
        return f"{start} to ({gesture.to[0]:g}, {gesture.to[1]:g})"
    return start


async def _nodes_at(
    backend: Pointing, frame: Frame, nodes: list[Node], x: float, y: float
) -> list[Node]:
    """The elements under the point that the tree shows, nearest first.

    The ancestors matter: a click on the label inside a Send button sends.
    """
    found: list[Node] = []
    for handle in await backend.handles_at(frame, x, y):
        node = next((n for n in nodes if n.handle == handle), None)
        if node is not None:
            found.append(node)
    return found


async def _check_commit(
    engine: Engine,
    agent: str,
    surface: SurfaceId,
    gesture: Gesture,
    landing: list[Node],
    token: str | None,
) -> bool:
    """Whether the gesture commits; returns only once the gate lets it go ahead."""
    what = f"a {gesture.kind.value} at {_where(gesture)} on {surface} ({UNSEEN})"
    label = ""
    backend = engine.backend_for(surface)
    if landing:
        for node in landing:
            if node.handle is None:
                continue
            reason = commit_reason(node, await backend.commit_facts(surface, node.handle))
            if reason is not None:
                what = f"a {gesture.kind.value} on {render.describe_node(node)} ({reason})"
                label = node.name
                break
        else:
            return False
    require_commit(
        engine, agent, surface, await backend.describe(surface), ref=None,
        action=f"pointer:{gesture.kind.value}@{_where(gesture)}", what=what, token=token,
        label=label, blind=not landing,
    )
    return True
