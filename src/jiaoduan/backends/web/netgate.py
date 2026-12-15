"""Network-level write gate using CDP Fetch interception.

Sits below the page so even non-form clicks (e.g. a <div> calling fetch('POST', ...)) cannot
exfiltrate or mutate state across origins or unapproved endpoints when network gating is enabled.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from jiaoduan.backends.web.cdp import CdpDisconnected, CdpError, CdpTimeout, Session
from jiaoduan.core.gate import Policy
from jiaoduan.secrets.resolve import origin_of

log = logging.getLogger(__name__)

JsonObject = dict[str, Any]
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
NET_GATE_ENV = "JIAODUAN_NET_GATE"


@dataclass(frozen=True)
class BlockedWrite:
    method: str
    url: str
    reason: str


class NetGate:
    """Per-page Fetch interceptor enforcing origin + armed-window policy on mutating requests."""

    def __init__(
        self,
        session: Session,
        page_url: Callable[[], str],
        policy: Policy,
        on_block: Callable[[BlockedWrite], None] | None = None,
    ) -> None:
        self._session = session
        self._page_url = page_url
        self._policy = policy
        self._on_block = on_block
        self._armed_until: float = 0.0
        self._enabled = False
        self._tasks: set[asyncio.Task[None]] = set()
        self.blocked: list[BlockedWrite] = []

    def arm(self, seconds: float) -> None:
        self._armed_until = max(self._armed_until, time.monotonic() + seconds)

    async def enable(self) -> None:
        if self._enabled:
            return
        self._enabled = True
        self._session.on("Fetch.requestPaused", self._on_paused)
        await self._session.send(
            "Fetch.enable",
            {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]},
        )

    def _on_paused(self, event: JsonObject) -> None:
        task = asyncio.create_task(self._handle(event))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _decide(self, method: str, url: str) -> tuple[bool, str]:
        if method in SAFE_METHODS:
            return True, ""
        if self._policy is Policy.ALLOW:
            return True, ""
        if self._policy is Policy.DENY:
            return False, "writes are denied by commit policy"
        page_origin = origin_of(self._page_url())
        req_origin = origin_of(url)
        if page_origin and req_origin and req_origin != page_origin:
            return False, f"cross-origin write blocked ({req_origin} != {page_origin})"
        if time.monotonic() <= self._armed_until:
            return True, ""
        return False, "unarmed write request blocked by network gate"

    async def _handle(self, event: JsonObject) -> None:
        request_id = str(event["requestId"])
        req = event.get("request", {})
        method = str(req.get("method", "GET")).upper()
        url = str(req.get("url", ""))
        allowed, reason = self._decide(method, url)
        if not allowed:
            record = BlockedWrite(method, url, reason)
            self.blocked.append(record)
            if self._on_block is not None:
                self._on_block(record)
        command = "Fetch.continueRequest" if allowed else "Fetch.failRequest"
        params: JsonObject = (
            {"requestId": request_id}
            if allowed
            else {"requestId": request_id, "errorReason": "BlockedByClient"}
        )
        try:
            await self._session.send(command, params)
        except (CdpError, CdpTimeout, CdpDisconnected) as exc:
            log.debug("Fetch %s failed for %s: %s", command, url, exc)
