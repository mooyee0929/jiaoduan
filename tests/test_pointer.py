"""look and pointer: off by default, mapped through the last picture, and behind the gate."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Sequence
from typing import Any, TypeVar

import pytest

from jiaoduan.backends.mac import apps
from jiaoduan.backends.mac.screen import WindowInfo, window_from_info
from jiaoduan.core.errors import LayerError
from jiaoduan.core.gate import Gate, Policy
from jiaoduan.core.model import (
    Delivery,
    Frame,
    Gesture,
    GestureKind,
    Handle,
    Picture,
    RawNode,
    SurfaceId,
)
from jiaoduan.daemon import settings
from jiaoduan.daemon.activity import describe
from jiaoduan.engine import Engine
from tests.fakes import SURFACE, FakeBackend, button

T = TypeVar("T")


def run(coroutine: Awaitable[T]) -> T:
    async def wrapper() -> T:
        return await coroutine

    return asyncio.run(wrapper())


class PointingBackend(FakeBackend):
    """A fake whose picture is 400x300 points shown at half size."""

    def __init__(self, tree: list[RawNode]) -> None:
        super().__init__(tree)
        self.at: dict[tuple[float, float], list[Handle]] = {}
        self.gestures: list[Gesture] = []

    async def look(self, surface: SurfaceId, width: int) -> Picture:
        return Picture("anBlZw==", Frame(surface, 9, 100.0, 50.0, 400.0, 300.0, 0.5))

    async def handles_at(self, frame: Frame, x: float, y: float) -> list[Handle]:
        return self.at.get((x, y), [])

    async def point(self, frame: Frame, gesture: Gesture) -> Delivery:
        self.gestures.append(gesture)
        return Delivery.DELIVERED


class LookOnlyBackend(FakeBackend):
    async def look(self, surface: SurfaceId, width: int) -> Picture:
        return Picture("anBlZw==", Frame(surface, 0, 0.0, 0.0, 800.0, 600.0, 1.0))


def make(
    tree: list[RawNode], policy: Policy = Policy.ASK, pointer: bool = True
) -> tuple[Engine, PointingBackend]:
    backend = PointingBackend(tree)
    return Engine({"fake": backend}, gate=Gate(policy), pointer=pointer), backend


def test_look_and_pointer_are_off_unless_the_person_turned_them_on() -> None:
    engine, backend = make([button(1, "Play")], pointer=False)
    for call in (engine.look("a", str(SURFACE)), engine.pointer("a", "click", 1, 1,
                                                                  surface=str(SURFACE))):
        with pytest.raises(LayerError) as caught:
            run(call)
        assert caught.value.code == "PERMISSION_DENIED"
        assert "jiaoduan settings pointer on" in (caught.value.hint or "")
    assert backend.gestures == []


def test_look_returns_the_picture_and_how_big_it_is() -> None:
    engine, _ = make([button(1, "Play")])
    reply = json.loads(run(engine.look("a", str(SURFACE))))
    assert reply["jpeg"] == "anBlZw=="
    assert "200x150 picture; pointer(x, y) takes pixels of this picture" in reply["text"]


def test_pointer_needs_a_picture_first() -> None:
    engine, _ = make([button(1, "Play")])
    with pytest.raises(LayerError) as caught:
        run(engine.pointer("a", "click", 10, 10, surface=str(SURFACE)))
    assert caught.value.code == "NOT_ACTIONABLE" and caught.value.hint == "call look first"


def test_a_click_on_a_harmless_element_goes_through_unverified() -> None:
    engine, backend = make([button(1, "Play")])
    backend.at[(20, 30)] = [1]

    async def scenario() -> str:
        await engine.look("a", str(SURFACE))
        return await engine.pointer("a", "click", 20, 30)

    text = run(scenario())
    assert text.startswith('pointer click at (20, 30) button "Play"')
    assert "evidence none" in text and "not verified" in text
    assert backend.gestures == [Gesture(GestureKind.CLICK, 20, 30)]


def test_a_click_on_a_commit_waits_for_a_person() -> None:
    engine, backend = make([button(1, "Send payment")])
    backend.at[(20, 30)] = [7, 1]

    async def scenario() -> None:
        await engine.look("a", str(SURFACE))
        await engine.pointer("a", "click", 20, 30)

    with pytest.raises(LayerError) as caught:
        run(scenario())
    assert caught.value.code == "COMMIT_GATED"
    assert 'button "Send payment"' in caught.value.message
    assert backend.gestures == []


def test_a_click_on_the_label_inside_a_commit_button_waits_too() -> None:
    from tests.fakes import text

    label = text("Hello")
    label.handle = 8
    engine, backend = make([button(1, "Submit", children=[label])])
    backend.at[(20, 30)] = [8, 1]

    async def scenario() -> None:
        await engine.look("a", str(SURFACE))
        await engine.pointer("a", "click", 20, 30)

    with pytest.raises(LayerError) as caught:
        run(scenario())
    assert caught.value.code == "COMMIT_GATED" and '"Submit"' in caught.value.message


def test_a_click_the_tree_cannot_name_waits_for_a_person_and_then_runs_once() -> None:
    engine, backend = make([button(1, "Play")])

    async def scenario() -> str:
        await engine.look("a", str(SURFACE))
        try:
            await engine.pointer("a", "double", 50, 60)
        except LayerError as exc:
            assert exc.code == "COMMIT_GATED"
            assert "does not show what is there" in exc.message
        gate_id = engine.gate.pending()[0].id
        engine.gate_approve(gate_id)
        done = await engine.pointer("a", "double", 50, 60, gate=gate_id)
        with pytest.raises(LayerError):
            await engine.pointer("a", "double", 50, 60, gate=gate_id)
        return done

    assert "delivered" in run(scenario())
    assert len(backend.gestures) == 1


def test_a_drag_is_judged_by_where_it_drops() -> None:
    engine, backend = make([button(1, "Card"), button(2, "Delete")])
    backend.at[(10, 10)] = [1]
    backend.at[(90, 90)] = [2]

    async def scenario() -> None:
        await engine.look("a", str(SURFACE))
        await engine.pointer("a", "drag", 10, 10, to=(90, 90))

    with pytest.raises(LayerError) as caught:
        run(scenario())
    assert caught.value.code == "COMMIT_GATED" and '"Delete"' in caught.value.message


@pytest.mark.parametrize("action, lines", [("hover", 0), ("right", 0), ("scroll", 3)])
def test_gestures_that_cannot_commit_are_never_gated(action: str, lines: int) -> None:
    engine, backend = make([button(1, "Play")])

    async def scenario() -> None:
        await engine.look("a", str(SURFACE))
        await engine.pointer("a", action, 50, 60, lines=lines)

    run(scenario())
    assert [g.kind.value for g in backend.gestures] == [action]


def test_allow_policy_lets_unseen_clicks_through() -> None:
    engine, backend = make([button(1, "Play")], policy=Policy.ALLOW)

    async def scenario() -> None:
        await engine.look("a", str(SURFACE))
        await engine.pointer("a", "click", 5, 5)

    run(scenario())
    assert len(backend.gestures) == 1


@pytest.mark.parametrize("action, to, lines, words", [
    ("tap", None, 0, "unknown pointer action"), ("drag", None, 0, "drag needs to"),
    ("scroll", None, 0, "scroll needs lines"),
])
def test_bad_gestures_are_refused_before_anything_moves(
    action: str, to: tuple[float, float] | None, lines: int, words: str
) -> None:
    engine, backend = make([button(1, "Play")])
    with pytest.raises(LayerError) as caught:
        run(engine.pointer("a", action, 1, 1, to=to, lines=lines, surface=str(SURFACE)))
    assert caught.value.code == "INVALID_ARGS" and words in caught.value.message
    assert backend.gestures == []


def test_a_surface_that_can_only_be_looked_at_takes_no_pointer_input() -> None:
    backend = LookOnlyBackend([button(1, "Play")])
    engine = Engine({"fake": backend}, gate=Gate(Policy.ASK), pointer=True)

    async def scenario() -> str:
        reply = json.loads(await engine.look("a", str(SURFACE)))
        with pytest.raises(LayerError) as caught:
            await engine.pointer("a", "click", 1, 1)
        assert caught.value.code == "NOT_SUPPORTED"
        return str(reply["text"])

    assert "takes no pointer input; act on refs" in run(scenario())


def test_the_setting_is_off_by_default_and_the_environment_wins(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "settings.json"
    monkeypatch.delenv(settings.POINTER_ENV, raising=False)
    assert settings.pointer_enabled(path) is False
    settings.update("pointer", "on", path)
    assert settings.pointer_enabled(path) is True
    monkeypatch.setenv(settings.POINTER_ENV, "0")
    assert settings.pointer_enabled(path) is False


def test_the_activity_log_names_the_gesture_and_point() -> None:
    assert describe("pointer", {"action": "click", "x": 3, "y": 4}) == "pointer click at (3, 4)"


# The macOS backend's half, against a scripted screen and AX tree.


class Element:
    def __init__(self, role: str, pid: int = 7, **attributes: Any) -> None:
        self.attributes = {"AXRole": role, **attributes}
        self.pid = pid


class PointAX:
    def __init__(self, inside: Element) -> None:
        self.inside = inside

    def element_at(self, pid: int, x: float, y: float) -> Any:
        return self.inside

    def attribute(self, element: Any, name: str) -> Any:
        return element.attributes.get(name)


class FakeScreen:
    def __init__(self, window: WindowInfo) -> None:
        self.current: WindowInfo | None = window
        self.on_top: WindowInfo | None = window
        self.calls: list[tuple[str, Sequence[Any]]] = []
        self.home = (5.0, 5.0)

    def can_record(self) -> bool:
        return True

    def can_post(self) -> bool:
        return True

    def front_window(self, pid: int) -> WindowInfo | None:
        return self.current

    def window(self, window_id: int) -> WindowInfo | None:
        return self.current

    def window_at(self, x: float, y: float) -> WindowInfo | None:
        return self.on_top

    def capture(self, window: WindowInfo, scale: float) -> str:
        self.calls.append(("capture", (scale,)))
        return "anBlZw=="

    def activate(self, pid: int) -> None:
        self.calls.append(("activate", (pid,)))

    def pointer(self) -> tuple[float, float]:
        return self.home

    def warp(self, x: float, y: float) -> None:
        self.calls.append(("warp", (x, y)))

    def click(self, x: float, y: float, button: str, count: int) -> None:
        self.calls.append(("click", (x, y, button, count)))

    def move(self, x: float, y: float) -> None:
        self.calls.append(("move", (x, y)))

    def drag(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        self.calls.append(("drag", (start, end)))

    def scroll(self, x: float, y: float, lines: int) -> None:
        self.calls.append(("scroll", (x, y, lines)))


WINDOW = WindowInfo(id=9, pid=7, x=100.0, y=50.0, width=800.0, height=600.0)


def mac(window: WindowInfo = WINDOW, covered: bool = False) -> tuple[Any, FakeScreen, Frame]:
    from jiaoduan.backends.mac.backend import MacBackend

    screen = FakeScreen(window)
    if covered:
        screen.on_top = WindowInfo(id=4, pid=99, x=0.0, y=0.0, width=1920.0, height=1080.0)
    backend = MacBackend(PointAX(Element("AXGroup")), screen)  # type: ignore[arg-type]
    surface = SurfaceId("mac:7")
    backend._surfaces[surface] = apps.RunningApp(7, "Paint", "com.example.Paint", "", True)
    picture = run(backend.look(surface, 400))
    return backend, screen, picture.frame


def test_a_mac_picture_is_scaled_to_the_width_asked_for() -> None:
    _, screen, frame = mac()
    assert frame.scale == 0.5 and frame.pixels == (400, 300)
    assert screen.calls == [("capture", (0.5,))]


def test_a_mac_click_lands_at_the_screen_point_and_the_pointer_goes_home() -> None:
    backend, screen, frame = mac()
    run(backend.point(frame, Gesture(GestureKind.CLICK, 40, 20)))
    assert screen.calls[1:] == [
        ("activate", (7,)), ("click", (180.0, 90.0, "left", 1)), ("warp", (5.0, 5.0)),
    ]


def test_a_mac_hover_leaves_the_pointer_where_it_hovers() -> None:
    backend, screen, frame = mac()
    run(backend.point(frame, Gesture(GestureKind.HOVER, 40, 20)))
    assert screen.calls[-1] == ("move", (180.0, 90.0))


def test_a_window_that_left_the_screen_is_named_as_such() -> None:
    backend, screen, frame = mac()
    screen.current = None
    with pytest.raises(LayerError) as caught:
        run(backend.point(frame, Gesture(GestureKind.CLICK, 40, 20)))
    assert caught.value.code == "NOT_ACTIONABLE" and "not on screen" in caught.value.message
    assert "another Space" in (caught.value.hint or "")


def test_a_moved_window_needs_a_new_look() -> None:
    backend, screen, frame = mac()
    screen.current = WindowInfo(9, 7, 120.0, 50.0, 800.0, 600.0)
    with pytest.raises(LayerError) as caught:
        run(backend.point(frame, Gesture(GestureKind.CLICK, 40, 20)))
    assert caught.value.code == "STALE_REF"


def test_a_point_outside_the_picture_is_refused() -> None:
    backend, screen, frame = mac()
    with pytest.raises(LayerError) as caught:
        run(backend.point(frame, Gesture(GestureKind.DRAG, 40, 20, to=(400, 10))))
    assert caught.value.code == "INVALID_ARGS" and "outside the 400x300" in caught.value.message
    assert [c[0] for c in screen.calls] == ["capture"]


def test_input_is_refused_when_another_app_covers_the_point() -> None:
    backend, screen, frame = mac(covered=True)
    with pytest.raises(LayerError) as caught:
        run(backend.point(frame, Gesture(GestureKind.CLICK, 40, 20)))
    assert caught.value.code == "NOT_ACTIONABLE" and "covered" in caught.value.message
    assert "click" not in [c[0] for c in screen.calls]


def test_window_list_entries_skip_menus_and_slivers() -> None:
    def info(layer: int, width: float) -> dict[str, Any]:
        return {"kCGWindowLayer": layer, "kCGWindowNumber": 3, "kCGWindowOwnerPID": 7,
                "kCGWindowBounds": {"X": 1, "Y": 2, "Width": width, "Height": 300}}

    assert window_from_info(info(0, 500)) == WindowInfo(3, 7, 1.0, 2.0, 500.0, 300.0)
    assert window_from_info(info(25, 500)) is None
    assert window_from_info(info(0, 20)) is None
