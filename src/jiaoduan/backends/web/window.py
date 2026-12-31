"""Putting the window of one particular Chrome in front; two of them can be running."""

from __future__ import annotations

import subprocess
import sys
import time

_COMES_UP_WITHIN = 2.0


def activate_app(pid: int) -> bool:
    """Whether the app with this pid ended up in front. Only macOS can be asked."""
    if sys.platform != "darwin":
        return False
    import AppKit

    app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is None:
        return False
    app.unhide()
    app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
    deadline = time.monotonic() + _COMES_UP_WITHIN
    while time.monotonic() < deadline:
        if _front_pid() == pid:
            return True
        time.sleep(0.05)
    return False


def _front_pid() -> int | None:
    """Asked of the window server: NSWorkspace needs a run loop to notice a change."""
    asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, check=False)
    info = subprocess.run(
        ["lsappinfo", "info", "-only", "pid", asn.stdout.strip()],
        capture_output=True, text=True, check=False,
    )
    value = info.stdout.partition("=")[2].strip().strip('"')
    return int(value) if value.isdigit() else None
