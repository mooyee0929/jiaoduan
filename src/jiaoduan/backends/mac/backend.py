"""The macOS backend: native apps through the Accessibility API.

Headless: no pointer motion, no focus changes, no clipboard. Keys go to one process with
CGEventPostToPid, so a person can keep working in another app.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, TypeVar

from jiaoduan.backends.mac import apps as applist
from jiaoduan.backends.mac import keys as keymap
from jiaoduan.backends.mac import tree as axtree
from jiaoduan.backends.mac.ax import (
    AX_ACTION_UNSUPPORTED,
    AX_API_DISABLED,
    AX_ATTRIBUTE_UNSUPPORTED,
    AX_CANNOT_COMPLETE,
    AX_INVALID_ELEMENT,
    AX_SUCCESS,
    ENHANCED_USER_INTERFACE,
    MANUAL_ACCESSIBILITY,
    AXApi,
    SystemAX,
)
from jiaoduan.backends.mac.screen import Screen, SystemScreen
from jiaoduan.backends.mac.tree import MacHandle
from jiaoduan.core.errors import (
    INVALID_ARGS,
    NO_SURFACE,
    NOT_ACTIONABLE,
    NOT_SUPPORTED,
    PERMISSION_DENIED,
    STALE_REF,
    LayerError,
)
from jiaoduan.core.model import (
    Action,
    ActionKind,
    CommitFacts,
    Delivery,
    Frame,
    Gesture,
    GestureKind,
    Handle,
    KeyContext,
    Mark,
    Picture,
    RawNode,
    Settle,
    Surface,
    SurfaceId,
)

if TYPE_CHECKING:
    from jiaoduan.forms.schema import FormSupport

log = logging.getLogger(__name__)

T = TypeVar("T")

_LAUNCH_WAIT = 10.0
_RENDERER_SETTLE = 2.0
# Fewer nodes than this under an app's windows hints at a renderer that builds its tree only
# when asked; the harmless Electron switch is then tried once.
_SPARSE_TREE = 6
_MENU_DEPTH = 12
_POINT_ANCESTORS = 6
_SETTLE_POLL = 0.12
_SETTLE_MIN = 0.1
_SCROLL_ACTIONS = {
    "up": "AXScrollUpByPage", "down": "AXScrollDownByPage",
    "left": "AXScrollLeftByPage", "right": "AXScrollRightByPage",
}


def _post_key(pid: int, keycode: int, flags: int) -> None:
    import Quartz

    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, keycode, down)
        Quartz.CGEventSetFlags(event, flags)
        Quartz.CGEventPostToPid(pid, event)


def _post_text(pid: int, text: str) -> None:
    import Quartz

    for character in text:
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
            Quartz.CGEventKeyboardSetUnicodeString(
                event, len(character.encode("utf-16-le")) // 2, character
            )
            Quartz.CGEventPostToPid(pid, event)
        time.sleep(0.01)


def _coerce(current: Any, text: str) -> Any:
    """A slider or stepper holds a number and refuses a string."""
    if isinstance(current, bool) or not isinstance(current, int | float):
        return text
    try:
        number = float(text)
    except ValueError as exc:
        raise LayerError(
            INVALID_ARGS, f"this element holds a number ({current:g}); {text!r} is not one"
        ) from exc
    return int(number) if isinstance(current, int) and number.is_integer() else number


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _check(status: int, what: str) -> Delivery:
    if status == AX_SUCCESS:
        return Delivery.DELIVERED
    if status == AX_INVALID_ELEMENT:
        raise LayerError(STALE_REF, f"{what}: the element no longer exists", hint="call observe")
    if status in {AX_ACTION_UNSUPPORTED, AX_ATTRIBUTE_UNSUPPORTED}:
        raise LayerError(NOT_SUPPORTED, f"{what}: the element does not support it")
    if status == AX_CANNOT_COMPLETE:
        # Typical when the action opened a menu or a dialog that is now waiting.
        return Delivery.UNCERTAIN
    if status == AX_API_DISABLED:
        raise LayerError(PERMISSION_DENIED, "Accessibility access is off for this process")
    raise LayerError(NOT_ACTIONABLE, f"{what}: the app refused (AXError {status})")


def _gesture(
    screen: Screen, kind: GestureKind, points: list[tuple[float, float]], lines: int
) -> None:
    (x, y), *rest = points
    if kind is GestureKind.CLICK:
        screen.click(x, y, "left", 1)
    elif kind is GestureKind.DOUBLE:
        screen.click(x, y, "left", 2)
    elif kind is GestureKind.RIGHT:
        screen.click(x, y, "right", 1)
    elif kind is GestureKind.HOVER:
        screen.move(x, y)
    elif kind is GestureKind.DRAG:
        if not rest:
            raise LayerError(INVALID_ARGS, "drag needs to=[x, y]")
        screen.drag((x, y), rest[0])
    elif kind is GestureKind.SCROLL:
        screen.scroll(x, y, lines)


def _box(box: tuple[float, float, float, float]) -> str:
    x, y, width, height = box
    return f"{width:g}x{height:g} at ({x:g}, {y:g})"


def _window_nodes(nodes: list[RawNode]) -> int:
    stack = [n for n in nodes if n.native_role != "AXMenuBar"]
    count = 0
    while stack:
        node = stack.pop()
        count += 1
        stack.extend(node.children)
    return count


class MacBackend:
    name = "mac"

    def __init__(self, api: AXApi | None = None, screen: Screen | None = None) -> None:
        self._api = api
        self._screen = screen
        self._surfaces: dict[SurfaceId, applist.RunningApp] = {}
        self._executors: dict[int, ThreadPoolExecutor] = {}
        self._woken: set[int] = set()
        # Menu bar menus an agent opened, outermost first. They are opened in the tree only:
        # nothing appears on screen, and any other action closes them, as a click would.
        self._open_menus: dict[int, list[Any]] = {}
        self._forms: FormSupport | None = None
        self._sequence = 0

    @property
    def api(self) -> AXApi:
        if self._api is None:
            self._api = SystemAX()
        return self._api

    @property
    def screen(self) -> Screen:
        if self._screen is None:
            self._screen = SystemScreen()
        return self._screen

    async def start(self) -> None:
        if not await asyncio.to_thread(lambda: self.api.trusted()):
            raise LayerError(
                PERMISSION_DENIED,
                "this process has no Accessibility access",
                hint="System Settings > Privacy & Security > Accessibility: allow the terminal",
            )

    async def stop(self) -> None:
        for executor in self._executors.values():
            executor.shutdown(wait=False, cancel_futures=True)
        self._executors.clear()

    async def _run(self, pid: int, work: Callable[[], T]) -> T:
        """One thread per app: a hung app blocks only the agent using it."""
        executor = self._executors.get(pid)
        if executor is None:
            executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"ax-{pid}")
            self._executors[pid] = executor
        return await asyncio.get_running_loop().run_in_executor(executor, work)

    def _app(self, surface: SurfaceId) -> applist.RunningApp:
        app = self._surfaces.get(surface)
        if app is None:
            raise LayerError(NO_SURFACE, f"{surface} is not open", hint="call open(app)")
        return app

    # Surfaces

    async def surfaces(self) -> list[Surface]:
        return [await self.describe(s) for s in self._surfaces]

    async def open(self, target: str, *, guard: bool = True) -> Surface:
        app = await self._find_or_launch(target)
        surface = SurfaceId(f"mac:{app.pid}")
        self._surfaces[surface] = app
        await self._wake(app)
        return await self.describe(surface)

    async def _find_or_launch(self, target: str) -> applist.RunningApp:
        try:
            return applist.find_app(target, await asyncio.to_thread(applist.running_apps))
        except LayerError as exc:
            if exc.code != "NOT_FOUND" or target.startswith("pid:"):
                raise
        await asyncio.to_thread(applist.launch_in_background, target)
        deadline = time.monotonic() + _LAUNCH_WAIT
        while time.monotonic() < deadline:
            await asyncio.sleep(0.25)
            try:
                return applist.find_app(target, await asyncio.to_thread(applist.running_apps))
            except LayerError:
                continue
        raise LayerError(NOT_ACTIONABLE, f"{target} did not start within {_LAUNCH_WAIT:g}s")

    async def _wake(self, app: applist.RunningApp) -> None:
        kind = applist.renderer(app)
        if kind is None or app.pid in self._woken:
            return
        self._woken.add(app.pid)
        attribute = ENHANCED_USER_INTERFACE if kind == "chromium" else MANUAL_ACCESSIBILITY
        await self._switch_on(app.pid, attribute)

    async def _switch_on(self, pid: int, attribute: str) -> bool:
        """Turn on a renderer's tree, and give it time to build. True if it was off."""

        def switch() -> bool:
            element = self.api.app(pid)
            if self.api.attribute(element, attribute) is True:
                return False
            return self.api.set(element, attribute, True) == AX_SUCCESS

        if not await self._run(pid, switch):
            return False
        await asyncio.sleep(_RENDERER_SETTLE)
        return True

    async def navigate(self, surface: SurfaceId, target: str) -> None:
        raise LayerError(NOT_SUPPORTED, "apps have no URL to navigate to")

    async def describe(self, surface: SurfaceId) -> Surface:
        app = self._app(surface)

        def title() -> str:
            element = self.api.app(app.pid)
            window = self.api.attribute(element, "AXFocusedWindow") or self.api.attribute(
                element, "AXMainWindow"
            )
            name = self.api.attribute(window, "AXTitle") if window is not None else None
            return str(name) if isinstance(name, str) and name else app.name

        return Surface(surface, "mac", await self._run(app.pid, title), app.name)

    async def close_surface(self, surface: SurfaceId) -> None:
        raise LayerError(NOT_SUPPORTED, "the layer never quits a person's app; release it instead")

    def form_support(self) -> FormSupport:
        from jiaoduan.backends.mac.forms import MacForms

        if self._forms is None:
            self._forms = MacForms(self)
        return self._forms

    # Reading

    async def read_tree(self, surface: SurfaceId) -> list[RawNode]:
        app = self._app(surface)

        def work() -> list[RawNode]:
            element = self.api.app(app.pid)
            return axtree.read(
                self.api, app.pid, axtree.app_roots(self.api, element),
                open_menus=self._open_menus.get(app.pid, ()),
            )

        nodes = await self._run(app.pid, work)
        if app.pid in self._woken or _window_nodes(nodes) >= _SPARSE_TREE:
            return nodes
        self._woken.add(app.pid)
        if await self._switch_on(app.pid, MANUAL_ACCESSIBILITY):
            nodes = await self._run(app.pid, work)
        return nodes

    # Acting

    def _handle(self, handle: Handle) -> MacHandle:
        if not isinstance(handle, MacHandle):
            raise LayerError(INVALID_ARGS, "that element does not belong to the macOS backend")
        return handle

    async def perform(self, surface: SurfaceId, handle: Handle, action: Action) -> Delivery:
        mac = self._handle(handle)
        api = self.api
        kind = action.kind

        def work() -> Delivery:
            element = mac.element
            role = api.attribute(element, "AXRole")
            if role is None:
                raise LayerError(STALE_REF, "the element no longer exists", hint="call observe")
            if role in {"AXMenuBarItem", "AXMenuItem"} and kind is ActionKind.PRESS:
                opened = self._toggle_menu(mac.pid, element, role)
                if opened is not None:
                    return opened
                self._refuse_closing(element)
            self._open_menus.pop(mac.pid, None)
            if kind is ActionKind.PRESS:
                return _check(api.perform(element, self._press_action(element)), "press")
            if kind is ActionKind.DOUBLE:
                return _check(api.perform(element, "AXOpen"), "double")
            if kind is ActionKind.RIGHT:
                return _check(api.perform(element, "AXShowMenu"), "right")
            if kind is ActionKind.FOCUS:
                return _check(api.set(element, "AXFocused", True), "focus")
            if kind in {ActionKind.SET, ActionKind.APPEND}:
                return self._write_text(element, action.text or "", kind is ActionKind.APPEND)
            if kind is ActionKind.SCROLL:
                return self._scroll(element, action.direction)
            raise LayerError(NOT_SUPPORTED, f"{kind.value} has no accessibility route on macOS")

        return await self._run(mac.pid, work)

    def _menu_path(self, element: Any) -> list[Any] | None:
        """The element's ancestors up to the menu bar, nearest last; None outside the bar."""
        path: list[Any] = []
        current = self.api.attribute(element, "AXParent")
        for _ in range(_MENU_DEPTH):
            if current is None:
                return None
            if self.api.attribute(current, "AXRole") == "AXMenuBar":
                return path[::-1]
            path.append(current)
            current = self.api.attribute(current, "AXParent")
        return None

    def _toggle_menu(self, pid: int, element: Any, role: str) -> Delivery | None:
        """Open or close a menu bar menu in the tree. None when the element is a plain item."""
        path = self._menu_path(element)
        children = self.api.attribute(element, "AXChildren")
        if path is None or not axtree.is_menu_opener(role, list(children or ()), True):
            return None
        opened = self._open_menus.get(pid, [])
        if element in opened:
            self._open_menus[pid] = opened[: opened.index(element)]
        else:
            self._open_menus[pid] = [*(m for m in opened if m in path), element]
        return Delivery.DELIVERED

    def _refuse_closing(self, element: Any) -> None:
        command = self.api.attribute(element, "AXMenuItemCmdChar")
        modifiers = self.api.attribute(element, "AXMenuItemCmdModifiers")
        if keymap.refuses_menu_item(command, modifiers):
            raise LayerError(
                INVALID_ARGS, "this menu item would quit or close the app; refused",
                hint="the layer never quits a person's app; release it instead",
            )

    def _press_action(self, element: Any) -> str:
        available = self.api.actions(element)
        for name in ("AXPress", "AXPick", "AXConfirm", "AXOpen"):
            if name in available:
                return name
        raise LayerError(NOT_SUPPORTED, "the element has no press action")

    def _write_text(self, element: Any, text: str, append: bool) -> Delivery:
        api = self.api
        if api.settable(element, "AXValue"):
            current = api.attribute(element, "AXValue")
            if append:
                value: Any = (current if isinstance(current, str) else "") + text
            else:
                value = _coerce(current, text)
            api.set(element, "AXFocused", True)
            return _check(api.set(element, "AXValue", value), "set")
        if api.settable(element, "AXSelectedText"):
            return self._write_selection(element, text, append)
        raise LayerError(NOT_SUPPORTED, "this field's value cannot be written")

    def _write_selection(self, element: Any, text: str, append: bool) -> Delivery:
        """Text views whose value is read-only still take text in place of their selection."""
        api = self.api
        length = api.attribute(element, "AXNumberOfCharacters")
        if not isinstance(length, int) or isinstance(length, bool):
            current = api.attribute(element, "AXValue")
            if not isinstance(current, str):
                raise LayerError(NOT_SUPPORTED, "cannot tell where this field's text ends")
            length = _utf16_length(current)
        api.set(element, "AXFocused", True)
        start, span = (length, 0) if append else (0, length)
        _check(api.select_range(element, start, span), "select")
        return _check(api.set(element, "AXSelectedText", text), "set")

    def _scroll(self, element: Any, direction: str) -> Delivery:
        action = _SCROLL_ACTIONS[direction]
        current: Any = element
        for _ in range(8):
            if current is None:
                break
            if action in self.api.actions(current):
                return _check(self.api.perform(current, action), "scroll")
            current = self.api.attribute(current, "AXParent")
        raise LayerError(NOT_SUPPORTED, "nothing around the element scrolls")

    async def key(self, surface: SurfaceId, keys: str) -> Delivery:
        app = self._app(surface)
        strokes = keymap.parse_keys(keys)
        self._open_menus.pop(app.pid, None)

        def work() -> Delivery:
            element = self.api.app(app.pid)
            focused = self.api.attribute(element, "AXFocusedUIElement")
            if focused is None:
                raise LayerError(
                    NOT_ACTIONABLE, f"{app.name} has no focused element to receive keys",
                    hint="focus a field first with act(ref, focus)",
                )
            for stroke in strokes:
                semantic = "AXConfirm" if stroke.is_return else "AXCancel" if (
                    stroke.is_escape
                ) else None
                if semantic and semantic in self.api.actions(focused):
                    self.api.perform(focused, semantic)
                    continue
                _post_key(app.pid, stroke.keycode, stroke.flags)
            return Delivery.DELIVERED

        return await self._run(app.pid, work)

    async def type_keys(self, surface: SurfaceId, text: str) -> None:
        app = self._app(surface)
        await self._run(app.pid, lambda: _post_text(app.pid, text))

    async def key_context(self, surface: SurfaceId, keys: str) -> KeyContext:
        if not any(stroke.is_return for stroke in keymap.parse_keys(keys)):
            return KeyContext()
        app = self._app(surface)

        def work() -> KeyContext:
            element = self.api.app(app.pid)
            focused = self.api.attribute(element, "AXFocusedUIElement")
            window = self.api.attribute(element, "AXFocusedWindow")
            default = self.api.attribute(window, "AXDefaultButton") if window else None
            role = self.api.attribute(focused, "AXRole") if focused is not None else None
            if default is not None and role in {"AXTextField", "AXComboBox"}:
                return KeyContext(True, "Return in this window presses its default button")
            return KeyContext()

        return await self._run(app.pid, work)

    async def commit_facts(self, surface: SurfaceId, handle: Handle) -> CommitFacts:
        mac = self._handle(handle)

        def work() -> CommitFacts:
            window = self.api.attribute(mac.element, "AXWindow")
            default = self.api.attribute(window, "AXDefaultButton") if window else None
            return CommitFacts(submit_button=default is not None and default == mac.element)

        return await self._run(mac.pid, work)

    async def arm_commit(self, surface: SurfaceId, milliseconds: int) -> None:
        return None

    # Looking and pointing: not headless, for what the tree cannot reach

    async def look(self, surface: SurfaceId, width: int) -> Picture:
        app = self._app(surface)
        window = await asyncio.to_thread(self.screen.front_window, app.pid)
        if window is None:
            raise LayerError(
                NOT_ACTIONABLE, f"{app.name} has no window on screen",
                hint="a minimised window, or one on another Space, cannot be seen",
            )
        scale = min(1.0, width / window.width)
        jpeg = await asyncio.to_thread(self.screen.capture, window, scale)
        return Picture(jpeg, Frame(
            surface, window.id, window.x, window.y, window.width, window.height, scale
        ))

    async def handles_at(self, frame: Frame, x: float, y: float) -> list[Handle]:
        app = self._app(frame.surface)
        screen_x, screen_y = frame.to_screen(x, y)

        def work() -> list[Handle]:
            found: list[Handle] = []
            current = self.api.element_at(app.pid, screen_x, screen_y)
            while current is not None and len(found) < _POINT_ANCESTORS:
                found.append(MacHandle(app.pid, current))
                current = self.api.attribute(current, "AXParent")
            return found

        return await self._run(app.pid, work)

    async def point(self, frame: Frame, gesture: Gesture) -> Delivery:
        """Real input: brings the app to the front and moves the pointer, then puts it back."""
        app = self._app(frame.surface)
        current = await asyncio.to_thread(self.screen.window, frame.window)
        if current is None:
            raise LayerError(
                NOT_ACTIONABLE, "the window from look is not on screen now",
                hint="it was closed, minimised or is on another Space; bring it back, then look",
            )
        where = (frame.x, frame.y, frame.width, frame.height)
        now = (current.x, current.y, current.width, current.height)
        if now != where:
            raise LayerError(
                STALE_REF, "the window moved or changed size since look: "
                f"{_box(where)} then, {_box(now)} now",
                hint="call look again and use its coordinates",
            )
        targets = [(gesture.x, gesture.y), *([gesture.to] if gesture.to else [])]
        width, height = frame.pixels
        for x, y in targets:
            if not frame.contains(x, y):
                raise LayerError(INVALID_ARGS, f"({x:g}, {y:g}) is outside the {width}x{height} "
                                 "picture from look")
        on_screen = [frame.to_screen(x, y) for x, y in targets]
        self._open_menus.pop(app.pid, None)

        def work() -> Delivery:
            if not self.screen.can_post():
                raise LayerError(
                    PERMISSION_DENIED, "this process may not send input events",
                    hint="System Settings > Privacy & Security > Accessibility: allow the "
                    "terminal or app that runs jiaoduan",
                )
            self.screen.activate(app.pid)
            for (x, y), (screen_x, screen_y) in zip(targets, on_screen, strict=True):
                top = self.screen.window_at(screen_x, screen_y)
                if top is None or top.pid != app.pid:
                    raise LayerError(
                        NOT_ACTIONABLE, f"({x:g}, {y:g}) is covered by another app's window",
                        hint="call look again; the input would land in the other app",
                    )
            home = self.screen.pointer()
            _gesture(self.screen, gesture.kind, on_screen, gesture.lines)
            if gesture.kind is not GestureKind.HOVER:
                self.screen.warp(*home)
            return Delivery.DELIVERED

        return await self._run(app.pid, work)

    # Settling

    def begin(self, surface: SurfaceId) -> Mark:
        self._sequence += 1
        return Mark(self._sequence, time.monotonic())

    async def _fingerprint(self, surface: SurfaceId) -> str:
        nodes = await self.read_tree(surface)
        digest = hashlib.sha1(usedforsecurity=False)
        stack = list(nodes)
        while stack:
            node = stack.pop()
            digest.update(f"{node.role}|{node.name}|{node.value}|{sorted(node.states)}".encode())
            stack.extend(node.children)
        return digest.hexdigest()

    async def settle(self, surface: SurfaceId, mark: Mark, budget: float) -> Settle:
        """Done when two readings in a row match. No notifications yet: this polls."""
        await asyncio.sleep(_SETTLE_MIN)
        previous = await self._fingerprint(surface)
        while True:
            elapsed = time.monotonic() - mark.at
            if elapsed >= budget:
                return Settle(False, int(elapsed * 1000))
            await asyncio.sleep(_SETTLE_POLL)
            current = await self._fingerprint(surface)
            if current == previous:
                return Settle(True, int((time.monotonic() - mark.at) * 1000))
            previous = current

    # Used by drivers

    async def value_of(self, handle: Handle) -> Any:
        mac = self._handle(handle)
        return await self._run(mac.pid, lambda: self.api.attribute(mac.element, "AXValue"))

    async def attribute(self, handle: Handle, name: str) -> Any:
        mac = self._handle(handle)
        return await self._run(mac.pid, lambda: self.api.attribute(mac.element, name))
