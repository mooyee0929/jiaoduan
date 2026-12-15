"""Opening, moving, and closing tabs, the browser contexts they live in, and their JS dialogs."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable

from jiaoduan.backends.web.cdp import CdpDisconnected, CdpError, CdpTimeout, Connection
from jiaoduan.backends.web.page import JsonObject, Page, guard_no_dialog
from jiaoduan.backends.web.scripts import GUARD_JS, WORLD
from jiaoduan.backends.web.targets import Targets
from jiaoduan.core.errors import INVALID_ARGS, NOT_ACTIONABLE, LayerError
from jiaoduan.core.model import Delivery, DialogInfo

log = logging.getLogger(__name__)

_OPEN_BUDGET = 15.0


class Tabs:
    def __init__(
        self, connection: Callable[[], Connection], targets: Targets, *, page_guard: bool
    ) -> None:
        self._connection = connection
        self._targets = targets
        self._page_guard = page_guard
        self._contexts: dict[str, str] = {}
        self._next_context = 1
        self._open_lock = asyncio.Lock()

    async def open(self, url: str, *, guard: bool, context: str | None) -> Page:
        context_id = await self._resolve_context(context)
        async with self._open_lock:
            blank = None if context_id is not None else await self._targets.blank_page()
            page = blank or await self._targets.new_window(context_id=context_id)
            page.reserved = True
        await page.ready.wait()
        if guard:
            await self.install_guard(page)
        await self.navigate(page, url)
        return page

    async def _resolve_context(self, context: str | None) -> str | None:
        if not context or context == "default":
            return None
        if context == "isolated":
            name = f"isolated-{self._next_context}"
            self._next_context += 1
            created = await self._connection().send("Target.createBrowserContext", {})
            ctx_id = str(created["browserContextId"])
            self._contexts[name] = ctx_id
            return ctx_id
        if context not in self._contexts:
            created = await self._connection().send("Target.createBrowserContext", {})
            self._contexts[context] = str(created["browserContextId"])
        return self._contexts[context]

    async def install_guard(self, page: Page) -> None:
        if not self._page_guard:
            return
        added = await page.session.send(
            "Page.addScriptToEvaluateOnNewDocument",
            {"source": GUARD_JS, "worldName": WORLD, "runImmediately": True},
        )
        page.guard_script = added["identifier"]

    async def navigate(self, page: Page, url: str) -> None:
        guard_no_dialog(page)
        page.invalidate()
        mark = page.tracker.mark()
        page.load_seen.clear()
        result = await page.session.send("Page.navigate", {"url": url})
        if "errorText" in result:
            raise LayerError(NOT_ACTIONABLE, f"could not load {url}: {result['errorText']}")
        try:
            await asyncio.wait_for(page.load_seen.wait(), _OPEN_BUDGET)
        except TimeoutError:
            log.info("load event not seen within budget for %s", url)
        await page.tracker.wait(mark, 2.0)

    async def history(self, page: Page, action: str) -> str:
        guard_no_dialog(page)
        page.invalidate()
        mark = page.tracker.mark()
        if action == "reload":
            page.load_seen.clear()
            await page.session.send("Page.reload", {})
        elif action in {"back", "forward"}:
            hist = await page.session.send("Page.getNavigationHistory", {})
            idx = int(hist["currentIndex"])
            entries = hist["entries"]
            target_idx = idx - 1 if action == "back" else idx + 1
            if target_idx < 0 or target_idx >= len(entries):
                raise LayerError(
                    NOT_ACTIONABLE, f"no {action} history entry on {page.surface}",
                    delivery=Delivery.NOT_DELIVERED,
                )
            page.load_seen.clear()
            await page.session.send(
                "Page.navigateToHistoryEntry", {"entryId": int(entries[target_idx]["id"])}
            )
        else:
            raise LayerError(INVALID_ARGS, f"unknown history action {action!r}")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(page.load_seen.wait(), _OPEN_BUDGET)
        await page.tracker.wait(mark, 2.0)
        return f"{action}: {page.url}"

    async def respond_dialog(
        self, page: Page, accept: bool, prompt_text: str | None
    ) -> DialogInfo:
        dialog = page.tracker.pending_dialog
        if dialog is None:
            raise LayerError(NOT_ACTIONABLE, f"no JS dialog is open on {page.surface}")
        params: JsonObject = {"accept": accept}
        if prompt_text is not None:
            params["promptText"] = prompt_text
        await page.session.send("Page.handleJavaScriptDialog", params)
        page.tracker.clear_dialog()
        page.dialog_event.clear()
        page.invalidate()
        return dialog

    async def close(self, page: Page) -> None:
        ctx_id = page.context_id
        await self._connection().send("Target.closeTarget", {"targetId": page.target_id})
        still_used = any(
            p.context_id == ctx_id for p in self._targets.pages.values() if p is not page
        )
        if ctx_id and not still_used:
            for name, cid in list(self._contexts.items()):
                if cid == ctx_id:
                    self._contexts.pop(name, None)
            with contextlib.suppress(CdpError, CdpTimeout, CdpDisconnected):
                await self._connection().send(
                    "Target.disposeBrowserContext", {"browserContextId": ctx_id}
                )

    async def dispose_contexts(self, conn: Connection) -> None:
        for ctx_id in tuple(self._contexts.values()):
            with contextlib.suppress(CdpError, CdpTimeout, CdpDisconnected):
                await conn.send("Target.disposeBrowserContext", {"browserContextId": ctx_id})
        self._contexts.clear()
