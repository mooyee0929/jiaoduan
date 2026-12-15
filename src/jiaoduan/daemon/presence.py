"""Proof that a person, not a process, approved a commit.

The operator role on the daemon's socket is only a claim: any process running as the same
user can connect and say it is the operator, and an agent with a shell tool is such a process.
So the daemon itself asks the person before a gate is approved, whichever client asked.

On macOS that is the system's own authentication sheet (Touch ID, Apple Watch or the login
password), which a process cannot answer for the person. Elsewhere there is no such sheet yet,
and the old trust in the operator role has to be chosen explicitly with ``JIAODUAN_APPROVE=none``.
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading
import unicodedata
from typing import Any, Protocol

from jiaoduan.core.errors import COMMIT_DENIED, PERMISSION_DENIED, LayerError

APPROVE_ENV = "JIAODUAN_APPROVE"
TOUCH_ID = "touchid"
NONE = "none"
REASON_LIMIT = 160
_DEVICE_OWNER_AUTHENTICATION = 2
_LA_FRAMEWORK = "/System/Library/Frameworks/LocalAuthentication.framework"
_WAIT_SECONDS = 300.0


class PresenceCheck(Protocol):
    """Asks a person to confirm; returns when they did, raises LayerError when not."""

    name: str

    async def confirm(self, reason: str) -> None: ...


def clean_reason(reason: str) -> str:
    """One short line: the reason quotes page text, which must not reshape the system sheet."""
    printable = "".join(
        " " if unicodedata.category(ch)[0] in "CZ" else ch for ch in reason
    )
    line = " ".join(printable.split())
    return line if len(line) <= REASON_LIMIT else line[: REASON_LIMIT - 1] + "…"


class TrustOperatorRole:
    """No check: whoever connects as operator may approve. Only by explicit choice."""

    name = NONE

    async def confirm(self, reason: str) -> None:
        return None


class Unavailable:
    """Fails closed, saying why, when the platform check cannot run."""

    name = "unavailable"

    def __init__(self, why: str, hint: str) -> None:
        self.why = why
        self.hint = hint

    async def confirm(self, reason: str) -> None:
        raise LayerError(PERMISSION_DENIED, f"cannot ask a person to approve: {self.why}",
                         hint=self.hint)


class TouchIDPresence:
    """The macOS authentication sheet, through LocalAuthentication."""

    name = TOUCH_ID

    def __init__(self, context_class: Any) -> None:
        self._context_class = context_class

    async def confirm(self, reason: str) -> None:
        context = self._context_class.alloc().init()
        if not context.canEvaluatePolicy_error_(_DEVICE_OWNER_AUTHENTICATION, None)[0]:
            raise LayerError(
                PERMISSION_DENIED,
                "macOS cannot show its authentication sheet here",
                hint="approve from a logged-in desktop session, not over ssh",
            )
        done = threading.Event()
        outcome: dict[str, Any] = {}

        def reply(success: bool, error: Any) -> None:
            outcome["success"] = bool(success)
            outcome["error"] = None if error is None else str(error.localizedDescription())
            done.set()

        context.evaluatePolicy_localizedReason_reply_(
            _DEVICE_OWNER_AUTHENTICATION, clean_reason(reason), reply
        )
        answered = await asyncio.to_thread(done.wait, _WAIT_SECONDS)
        if not answered:
            context.invalidate()
            raise LayerError(COMMIT_DENIED, "not approved: nobody answered in time")
        if not outcome["success"]:
            raise LayerError(COMMIT_DENIED, f"not approved: {outcome['error'] or 'cancelled'}")


def _touch_id() -> PresenceCheck:
    try:
        import objc
    except ImportError:
        return Unavailable(
            "PyObjC is not installed",
            "reinstall jiaoduan on macOS (`pipx reinstall jiaoduan` or `uv sync`); "
            "PyObjC ships with it there",
        )
    names: dict[str, Any] = {}
    objc.loadBundle("LocalAuthentication", names, bundle_path=_LA_FRAMEWORK)
    objc.registerMetaDataForSelector(
        b"LAContext", b"canEvaluatePolicy:error:", {"arguments": {3: {"type_modifier": b"o"}}}
    )
    objc.registerMetaDataForSelector(
        b"LAContext",
        b"evaluatePolicy:localizedReason:reply:",
        {"arguments": {4: {"callable": {
            "retval": {"type": b"v"},
            "arguments": {0: {"type": b"^v"}, 1: {"type": b"Z"}, 2: {"type": b"@"}},
        }}}},
    )
    return TouchIDPresence(names["LAContext"])


def default_presence(
    environ: dict[str, str] | None = None, platform: str | None = None
) -> PresenceCheck:
    """The check this daemon uses: Touch ID on macOS unless told otherwise."""
    env = os.environ if environ is None else environ
    choice = env.get(APPROVE_ENV, "").strip().lower()
    if choice == NONE:
        return TrustOperatorRole()
    if choice not in ("", TOUCH_ID):
        return Unavailable(
            f"{APPROVE_ENV}={choice!r} is not a known check",
            f"set {APPROVE_ENV} to {TOUCH_ID} (macOS) or {NONE}",
        )
    if (platform or sys.platform) == "darwin":
        return _touch_id()
    return Unavailable(
        "this platform has no authentication sheet yet",
        f"set {APPROVE_ENV}={NONE} to let any operator connection approve "
        "(an agent with a shell can then approve its own gates)",
    )
