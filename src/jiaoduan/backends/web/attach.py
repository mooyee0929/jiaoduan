"""Reach the Chrome a person already has open, through the remote debugging Chrome itself offers.

The person turns it on at chrome://inspect/#remote-debugging, and Chrome asks them to allow each
connection. Nothing here can turn it on or answer that question for them.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from jiaoduan.backends.web.websocket import HandshakeRefused, WebSocketTransport
from jiaoduan.core.errors import BACKEND_UNAVAILABLE, LayerError

CHROME_DIR_ENV = "JIAODUAN_CHROME_DIR"
_ALLOW_SECONDS = 60.0
_TURN_ON = "in Chrome, open chrome://inspect/#remote-debugging and turn on remote debugging"


def chrome_dir() -> Path:
    """Where the person's own Chrome keeps its profiles."""
    configured = os.environ.get(CHROME_DIR_ENV)
    if configured:
        return Path(configured)
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Google/Chrome"
    return Path.home() / ".config/google-chrome"


async def connect(directory: Path, allow_within: float = _ALLOW_SECONDS) -> WebSocketTransport:
    try:
        port, path = (directory / "DevToolsActivePort").read_text().split("\n")[:2]
        number = int(port)
    except (OSError, ValueError) as exc:
        raise LayerError(
            BACKEND_UNAVAILABLE, "the person's Chrome does not allow remote debugging",
            hint=f"ask them: {_TURN_ON}",
        ) from exc
    try:
        return await asyncio.wait_for(WebSocketTransport.connect(number, path), allow_within)
    except TimeoutError as exc:
        raise LayerError(
            BACKEND_UNAVAILABLE, "nobody answered Chrome's question to allow this connection",
            hint="ask the person to be at the computer and press Allow, then open again",
        ) from exc
    except HandshakeRefused as exc:
        raise LayerError(
            BACKEND_UNAVAILABLE, f"Chrome refused the connection ({exc})",
            hint="either the person did not allow it, or Chrome had no window open to ask in: "
            "ask them to open one; do not retry unless they say so",
        ) from exc
    except OSError as exc:
        raise LayerError(
            BACKEND_UNAVAILABLE, "the person's Chrome is not running with remote debugging",
            hint=f"ask them to start Chrome; {_TURN_ON}",
        ) from exc
