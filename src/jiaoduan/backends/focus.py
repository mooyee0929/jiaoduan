"""Which app a person is using, so a window jiaoduan shows does not take the keyboard from them."""

from __future__ import annotations

import subprocess
import sys


def frontmost_bundle() -> str | None:
    """The bundle id of the app a person is using, or None off macOS or when it cannot tell."""
    if sys.platform != "darwin":
        return None
    asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, check=False)
    info = subprocess.run(
        ["lsappinfo", "info", "-only", "bundleid", asn.stdout.strip()],
        capture_output=True, text=True, check=False,
    )
    _, _, value = info.stdout.partition("=")
    bundle = value.strip().strip('"')
    return bundle if bundle and bundle != "NULL" else None
