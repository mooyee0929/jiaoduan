"""Running apps, looked up fresh each time.

NSWorkspace's app lists are caches refreshed by the main run loop, which a daemon never
spins: an app launched later would stay invisible. Asking per pid is always current.
"""

from __future__ import annotations

import ctypes
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from jiaoduan.backends.focus import frontmost_bundle
from jiaoduan.core.errors import AMBIGUOUS, NOT_FOUND, LayerError

CHROMIUM_BUNDLES = frozenset({
    "com.google.Chrome", "org.chromium.Chromium", "com.microsoft.edgemac", "com.brave.Browser",
    "com.vivaldi.Vivaldi", "com.operasoftware.Opera", "company.thebrowser.Browser",
})
ELECTRON_FRAMEWORK = "Contents/Frameworks/Electron Framework.framework"


@dataclass(frozen=True)
class RunningApp:
    pid: int
    name: str
    bundle_id: str
    bundle_path: str
    regular: bool


def _pids() -> list[int]:
    libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
    count = int(libproc.proc_listallpids(None, 0))
    if count <= 0:
        raise LayerError(NOT_FOUND, "could not list processes")
    buffer = (ctypes.c_int * (count + 64))()
    filled = int(libproc.proc_listallpids(buffer, ctypes.sizeof(buffer)))
    return [pid for pid in buffer[: max(filled, 0)] if pid > 0]


def running_apps() -> list[RunningApp]:
    import AppKit

    apps: list[RunningApp] = []
    for pid in _pids():
        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None:
            continue
        url = app.bundleURL()
        apps.append(RunningApp(
            pid=pid,
            name=str(app.localizedName() or ""),
            bundle_id=str(app.bundleIdentifier() or ""),
            bundle_path=str(url.path()) if url is not None else "",
            regular=int(app.activationPolicy()) == 0,
        ))
    return apps


def find_app(name: str, apps: Sequence[RunningApp]) -> RunningApp:
    """An exact name wins, then a unique substring; regular apps before helpers."""
    if name.startswith("pid:") and name[4:].isdigit():
        pid = int(name[4:])
        match = next((a for a in apps if a.pid == pid), None)
        if match is None:
            raise LayerError(NOT_FOUND, f"no app with pid {pid}")
        return match
    needle = name.strip().casefold()
    ordered = sorted(apps, key=lambda a: (not a.regular, a.pid))
    exact = [a for a in ordered if a.name.casefold() == needle]
    if exact:
        return exact[0]
    partial = [a for a in ordered if needle and needle in a.name.casefold()]
    if len(partial) == 1:
        return partial[0]
    if partial:
        names = ", ".join(sorted({a.name for a in partial}))
        raise LayerError(AMBIGUOUS, f"{name!r} matches several apps: {names}")
    raise LayerError(NOT_FOUND, f"no running app named {name!r}")


def launch_in_background(name: str) -> None:
    """Start an app without bringing it to the front, so a person's focus stays put."""
    result = subprocess.run(["open", "-g", "-a", name], capture_output=True, text=True,
                            check=False)
    if result.returncode != 0:
        raise LayerError(NOT_FOUND, f"could not open {name!r}: {result.stderr.strip()}")


_HAND_BACK_WATCH = 1.5
_HAND_BACK_POLL = 0.1


def bring_into_view(
    app: RunningApp,
    front: str | None,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    now_front: Callable[[], str | None] = frontmost_bundle,
    sleep: Callable[[float], None] = time.sleep,
    *,
    launched: bool = False,
) -> str | None:
    """Put an app's windows on screen, then give the keyboard back to ``front``.

    An app that was ``launched`` just now takes the front again once it finishes, after the
    keyboard was handed back, so the front is watched for a moment and handed back once more
    if it does. The watch ends early when that happened or when the person moved on to
    another app. Returns why it could not be shown, or None once it is.
    """
    if app.bundle_id and app.bundle_id == front:
        return None
    target = ["-b", app.bundle_id] if app.bundle_id else ["-a", app.name]
    shown = run(["open", *target], capture_output=True, text=True, check=False)
    if shown.returncode != 0:
        return shown.stderr.strip() or "open failed"
    if front is None:
        return None
    hand_back = ["open", "-b", front]
    run(hand_back, capture_output=True, text=True, check=False)
    if not launched or not app.bundle_id:
        return None
    waited = 0.0
    while waited < _HAND_BACK_WATCH:
        sleep(_HAND_BACK_POLL)
        waited += _HAND_BACK_POLL
        current = now_front()
        if current == app.bundle_id:
            run(hand_back, capture_output=True, text=True, check=False)
            return None
        if current is not None and current != front:
            return None
    return None


def renderer(app: RunningApp) -> str | None:
    """Electron and Chromium build their accessibility tree only when asked to."""
    if app.bundle_id in CHROMIUM_BUNDLES:
        return "chromium"
    if app.bundle_path and (Path(app.bundle_path) / ELECTRON_FRAMEWORK).exists():
        return "electron"
    return None
