"""Windows on screen, pictures of them, and real pointer input, behind a Protocol for tests.

This is the part of the layer that is not headless: a picture needs Screen Recording access,
and pointer input moves the person's pointer and lands in whatever is under it. It exists for
what the accessibility tree cannot reach (canvases, games, custom-drawn controls).
"""

from __future__ import annotations

import base64
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from jiaoduan.core.errors import NOT_ACTIONABLE, PERMISSION_DENIED, LayerError

JPEG_QUALITY = 0.7
_CAPTURE_TIMEOUT = 10.0
_ACTIVATE_WAIT = 2.0
_MIN_SIDE = 40
_PRESS_HOLD = 0.02
_DOUBLE_GAP = 0.06
_MOVE_SETTLE = 0.03
_DRAG_STEPS = 12
_DRAG_SECONDS = 0.3


@dataclass(frozen=True)
class WindowInfo:
    id: int
    pid: int
    x: float
    y: float
    width: float
    height: float


class Screen(Protocol):
    def can_record(self) -> bool: ...

    def can_post(self) -> bool: ...

    def front_window(self, pid: int) -> WindowInfo | None:
        """The app's frontmost ordinary window that is on screen."""
        ...

    def window(self, window_id: int) -> WindowInfo | None: ...

    def window_at(self, x: float, y: float) -> WindowInfo | None:
        """The frontmost ordinary window under a screen point."""
        ...

    def capture(self, window: WindowInfo, scale: float) -> str:
        """A base64 JPEG of the window at its size in points times scale."""
        ...

    def activate(self, pid: int) -> None: ...

    def pointer(self) -> tuple[float, float]: ...

    def warp(self, x: float, y: float) -> None: ...

    def click(self, x: float, y: float, button: str, count: int) -> None: ...

    def move(self, x: float, y: float) -> None: ...

    def drag(self, start: tuple[float, float], end: tuple[float, float]) -> None: ...

    def scroll(self, x: float, y: float, lines: int) -> None:
        """Wheel input; positive lines scroll down."""
        ...


def window_from_info(info: Any) -> WindowInfo | None:
    """An ordinary window from a CGWindowList entry; None for menus, panels and slivers."""
    bounds = info.get("kCGWindowBounds") or {}
    width = float(bounds.get("Width", 0))
    height = float(bounds.get("Height", 0))
    if int(info.get("kCGWindowLayer", 0)) != 0 or width < _MIN_SIDE or height < _MIN_SIDE:
        return None
    return WindowInfo(
        id=int(info.get("kCGWindowNumber", 0)), pid=int(info.get("kCGWindowOwnerPID", 0)),
        x=float(bounds.get("X", 0)), y=float(bounds.get("Y", 0)), width=width, height=height,
    )


class SystemScreen:
    def can_record(self) -> bool:
        import Quartz

        return bool(Quartz.CGPreflightScreenCaptureAccess())

    def can_post(self) -> bool:
        import Quartz

        return bool(Quartz.CGPreflightPostEventAccess())

    def _windows(self) -> list[WindowInfo]:
        import Quartz

        options = (
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        )
        infos = Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []
        return [w for w in (window_from_info(info) for info in infos) if w is not None]

    def front_window(self, pid: int) -> WindowInfo | None:
        # The list is ordered front to back.
        return next((w for w in self._windows() if w.pid == pid), None)

    def window(self, window_id: int) -> WindowInfo | None:
        return next((w for w in self._windows() if w.id == window_id), None)

    def window_at(self, x: float, y: float) -> WindowInfo | None:
        # Ordinary windows only: the Dock keeps an invisible window over the whole screen that
        # clicks pass through, and an accessibility hit test reports it as covering everything.
        return next((
            w for w in self._windows()
            if w.x <= x < w.x + w.width and w.y <= y < w.y + w.height
        ), None)

    def capture(self, window: WindowInfo, scale: float) -> str:
        if not self.can_record():
            raise LayerError(
                PERMISSION_DENIED, "this process has no Screen Recording access",
                hint="System Settings > Privacy & Security > Screen Recording: allow the "
                "terminal or app that runs jiaoduan, then restart it",
            )
        image = _load(_screencapture(window.id))
        width = max(1, round(window.width * scale))
        height = max(1, round(window.height * scale))
        return base64.b64encode(_jpeg(_scaled(image, width, height))).decode("ascii")

    def activate(self, pid: int) -> None:
        import AppKit

        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None:
            raise LayerError(NOT_ACTIONABLE, f"pid {pid} is not running")
        app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
        deadline = time.monotonic() + _ACTIVATE_WAIT
        while not app.isActive() and time.monotonic() < deadline:
            time.sleep(0.05)

    def pointer(self) -> tuple[float, float]:
        import Quartz

        location = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return float(location.x), float(location.y)

    def warp(self, x: float, y: float) -> None:
        import Quartz

        Quartz.CGWarpMouseCursorPosition((x, y))
        # Without this the person's next mouse movement is ignored for a moment.
        Quartz.CGAssociateMouseAndMouseCursorPosition(True)

    def move(self, x: float, y: float) -> None:
        import Quartz

        _post(_mouse(Quartz.kCGEventMouseMoved, x, y, "left"))

    def click(self, x: float, y: float, button: str, count: int) -> None:
        import Quartz

        down_kind, up_kind = {
            "left": (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp),
            "right": (Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp),
        }[button]
        self.move(x, y)
        time.sleep(_MOVE_SETTLE)
        for n in range(1, count + 1):
            down = _mouse(down_kind, x, y, button)
            up = _mouse(up_kind, x, y, button)
            Quartz.CGEventSetIntegerValueField(down, Quartz.kCGMouseEventClickState, n)
            Quartz.CGEventSetIntegerValueField(up, Quartz.kCGMouseEventClickState, n)
            _post(down)
            time.sleep(_PRESS_HOLD)
            _post(up)
            if n < count:
                time.sleep(_DOUBLE_GAP)

    def drag(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        import Quartz

        (x1, y1), (x2, y2) = start, end
        self.move(x1, y1)
        time.sleep(_MOVE_SETTLE)
        _post(_mouse(Quartz.kCGEventLeftMouseDown, x1, y1, "left"))
        for step in range(1, _DRAG_STEPS + 1):
            t = step / _DRAG_STEPS
            _post(_mouse(
                Quartz.kCGEventLeftMouseDragged, x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, "left"
            ))
            time.sleep(_DRAG_SECONDS / _DRAG_STEPS)
        _post(_mouse(Quartz.kCGEventLeftMouseUp, x2, y2, "left"))

    def scroll(self, x: float, y: float, lines: int) -> None:
        import Quartz

        self.move(x, y)
        time.sleep(_MOVE_SETTLE)
        # A positive wheel value moves content down, which reads as scrolling up.
        _post(Quartz.CGEventCreateScrollWheelEvent(
            None, Quartz.kCGScrollEventUnitLine, 1, -lines
        ))


def _mouse(kind: int, x: float, y: float, button: str) -> Any:
    import Quartz

    which = Quartz.kCGMouseButtonRight if button == "right" else Quartz.kCGMouseButtonLeft
    return Quartz.CGEventCreateMouseEvent(None, kind, (x, y), which)


def _post(event: Any) -> None:
    import Quartz

    Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


def _screencapture(window_id: int) -> bytes:
    """One window, even when covered. CGWindowListCreateImage returns nothing on macOS 15+."""
    with tempfile.TemporaryDirectory(prefix="jiaoduan-look-") as folder:
        target = Path(folder) / "window.png"
        result = subprocess.run(
            ["/usr/sbin/screencapture", "-x", "-o", "-l", str(window_id), "-t", "png",
             str(target)],
            capture_output=True, text=True, timeout=_CAPTURE_TIMEOUT, check=False,
        )
        if result.returncode != 0 or not target.exists():
            detail = result.stderr.strip() or f"exit {result.returncode}"
            raise LayerError(NOT_ACTIONABLE, f"the window could not be captured: {detail}")
        return target.read_bytes()


def _load(png: bytes) -> Any:
    import Quartz

    source = Quartz.CGImageSourceCreateWithData(png, None)
    image = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None) if source else None
    if image is None:
        raise LayerError(NOT_ACTIONABLE, "the window picture could not be read")
    return image


def _scaled(image: Any, width: int, height: int) -> Any:
    import Quartz

    context = Quartz.CGBitmapContextCreate(
        None, width, height, 8, 0, Quartz.CGColorSpaceCreateDeviceRGB(),
        Quartz.kCGImageAlphaPremultipliedLast,
    )
    Quartz.CGContextSetInterpolationQuality(context, Quartz.kCGInterpolationHigh)
    Quartz.CGContextDrawImage(context, Quartz.CGRectMake(0, 0, width, height), image)
    return Quartz.CGBitmapContextCreateImage(context)


def _jpeg(image: Any) -> bytes:
    import Foundation
    import Quartz

    data = Foundation.NSMutableData.data()
    destination = Quartz.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
    Quartz.CGImageDestinationAddImage(
        destination, image, {Quartz.kCGImageDestinationLossyCompressionQuality: JPEG_QUALITY}
    )
    if not Quartz.CGImageDestinationFinalize(destination):
        raise LayerError(NOT_ACTIONABLE, "could not encode the picture")
    return bytes(data)
