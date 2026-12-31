"""Chrome's page and iframe targets: which tab is which, and the events each one reports."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from jiaoduan.backends.web.cdp import CdpDisconnected, CdpError, CdpTimeout, Connection, Session
from jiaoduan.backends.web.netgate import NetGate
from jiaoduan.backends.web.page import JsonObject, Page, describe
from jiaoduan.backends.web.scripts import BINDING, OBSERVER_JS, WORLD
from jiaoduan.core.errors import BACKEND_UNAVAILABLE, LayerError
from jiaoduan.core.gate import Policy
from jiaoduan.core.model import DialogInfo, SurfaceId

log = logging.getLogger(__name__)


class Targets:
    """Turns attached targets into Pages and keeps each Page's tracker fed."""

    def __init__(
        self,
        connection: Callable[[], Connection],
        downloads_dir: Path,
        *,
        net_gate: bool,
        commit_policy: Policy,
        prefix: str = "web",
        own_only: bool = False,
    ) -> None:
        """``own_only``: the browser is a person's, so only tabs opened here become Pages."""
        self._connection = connection
        self._prefix = prefix
        self._own_only = own_only
        self._own: set[str] = set()
        self._downloads_dir = downloads_dir
        self._net_gate = net_gate
        self._commit_policy = commit_policy
        self.pages: dict[SurfaceId, Page] = {}
        self.by_target: dict[str, Page] = {}
        self._next_surface = 1
        self._tasks: set[asyncio.Task[Any]] = set()

    def listen(self, conn: Connection) -> None:
        conn.on("Target.attachedToTarget", self._on_attached)
        conn.on("Target.targetCreated", self._on_created)
        conn.on("Target.detachedFromTarget", self._on_detached)
        conn.on("Target.targetInfoChanged", self._on_target_changed)
        conn.on("Browser.downloadWillBegin", self._on_download_begin)
        conn.on("Browser.downloadProgress", self._on_download_progress)

    async def blank_page(self) -> Page | None:
        return next(
            (
                p for p in self.pages.values()
                if p.url == "about:blank" and not p.reserved and p.context_id is None
            ),
            None,
        )

    async def new_window(self, *, context_id: str | None = None) -> Page:
        params: JsonObject = {"url": "about:blank", "newWindow": True, "background": True}
        if context_id is not None:
            params["browserContextId"] = context_id
        created = await self._connection().send("Target.createTarget", params)
        if self._own_only:
            await self._attach_own(str(created["targetId"]))
        for _ in range(200):
            page = self.by_target.get(created["targetId"])
            if page is not None:
                return page
            await asyncio.sleep(0.01)
        raise LayerError(BACKEND_UNAVAILABLE, "the new window did not attach")

    def forget_all(self) -> None:
        """The connection is gone, and every session with it."""
        self.pages.clear()
        self.by_target.clear()
        self._own.clear()

    async def _attach_own(self, target_id: str) -> None:
        if target_id not in self._own:
            self._own.add(target_id)
            await self._connection().send(
                "Target.attachToTarget", {"targetId": target_id, "flatten": True}
            )

    def _on_created(self, params: JsonObject) -> None:
        """A tab one of our tabs opened is ours too; the person's own tabs never are."""
        info = params["targetInfo"]
        if self._own_only and info["type"] == "page" and info.get("openerId") in self.by_target:
            self._spawn(self._attach_own(str(info["targetId"])))

    def _spawn(self, work: Awaitable[None]) -> None:
        async def runner() -> None:
            try:
                await work
            except (CdpError, CdpTimeout, CdpDisconnected) as exc:
                log.info("page setup interrupted: %s", exc)

        task = asyncio.create_task(runner())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _on_attached(self, params: JsonObject) -> None:
        info = params["targetInfo"]
        if info["type"] != "page" or (self._own_only and info["targetId"] not in self._own):
            return
        session = self._connection().session(params["sessionId"])
        surface = SurfaceId(f"{self._prefix}:{self._next_surface}")
        self._next_surface += 1
        opener_id = info.get("openerId")
        page = Page(
            surface,
            info["targetId"],
            session,
            title=info["title"],
            url=info["url"],
            context_id=info.get("browserContextId"),
            opener_target_id=str(opener_id) if opener_id else None,
        )
        self.pages[surface] = page
        self.by_target[info["targetId"]] = page
        if opener_id and opener_id in self.by_target:
            self.by_target[opener_id].tracker.on_opened_surface(describe(page))
        self._spawn(self._setup(page))

    def _on_download_begin(self, params: JsonObject) -> None:
        guid = str(params.get("guid", ""))
        filename = str(params.get("suggestedFilename") or guid or "download")
        frame_id = str(params.get("frameId", ""))
        dest = str(self._downloads_dir / filename)
        target = next(
            (p for p in self.pages.values() if p.tracker.main_frame_id == frame_id),
            None,
        )
        if target is None and self.pages:
            target = next(reversed(self.pages.values()))
        if target is not None:
            target.tracker.on_download_begin(guid, filename, dest)

    def _on_download_progress(self, params: JsonObject) -> None:
        guid = str(params.get("guid", ""))
        received = int(params.get("receivedBytes", 0))
        total = int(params.get("totalBytes", 0))
        state = str(params.get("state", "inProgress"))
        for page in self.pages.values():
            page.tracker.on_download_progress(guid, received, total, state)

    def _on_detached(self, params: JsonObject) -> None:
        target = params.get("targetId")
        page = self.by_target.pop(target, None) if target else None
        if page is not None:
            self.pages.pop(page.surface, None)

    def _on_target_changed(self, params: JsonObject) -> None:
        info = params["targetInfo"]
        page = self.by_target.get(info["targetId"])
        if page is not None:
            page.title = info["title"]
            page.url = info["url"]

    async def _setup(self, page: Page) -> None:
        self._subscribe(page, page.session)
        await _enable(page.session)
        if self._net_gate:
            page.netgate = NetGate(
                page.session,
                lambda: page.url,
                self._commit_policy,
                on_block=lambda b: page.tracker.note(
                    f"network gate blocked {b.method}: {b.reason}"
                ),
            )
            await page.netgate.enable()
        frames = await page.session.send("Page.getFrameTree")
        page.tracker.main_frame_id = frames["frameTree"]["frame"]["id"]
        page.ready.set()

    def _subscribe(self, page: Page, session: Session) -> None:
        tracker = page.tracker
        session.on("Network.requestWillBeSent", tracker.on_request)
        session.on("Network.responseReceived", lambda p: self._on_response(page, session, p))
        session.on("Network.loadingFinished", tracker.on_finished)
        session.on("Network.loadingFailed", tracker.on_failed)
        session.on("Runtime.exceptionThrown", lambda p: _on_exception(page, p))
        session.on("Runtime.consoleAPICalled", lambda p: _on_console(page, p))
        session.on("Log.entryAdded", lambda p: _on_log(page, p))
        session.on("Page.frameNavigated", tracker.on_navigated)
        session.on("Page.frameStartedLoading", lambda p: tracker.on_frame_loading(p, True))
        session.on("Page.frameStoppedLoading", lambda p: tracker.on_frame_loading(p, False))
        session.on("Page.loadEventFired", lambda _: page.load_seen.set())
        session.on("Page.javascriptDialogOpening", lambda p: _on_dialog(page, p))
        session.on("Page.fileChooserOpened", lambda p: _on_chooser(page, p))
        session.on("Runtime.bindingCalled", lambda p: _on_binding(page, p))
        session.on("Runtime.executionContextCreated", lambda p: _on_context(page, session, p))
        session.on("Target.attachedToTarget", lambda p: self._on_frame_attached(page, p))
        session.on("Target.detachedFromTarget", lambda p: _on_frame_detached(page, p))

    def _on_response(self, page: Page, session: Session, params: JsonObject) -> None:
        page.tracker.on_response(params)
        status = int(params.get("response", {}).get("status", 0))
        rtype = str(params.get("type", ""))
        if status >= 400 and rtype in {"XHR", "Fetch"}:
            request_id = str(params.get("requestId", ""))
            if request_id:
                self._spawn(_capture_error_body(page, session, request_id))

    def _on_frame_attached(self, page: Page, params: JsonObject) -> None:
        info = params["targetInfo"]
        if info["type"] != "iframe":
            return
        child = self._connection().session(params["sessionId"])
        page.frames[info["targetId"]] = child
        self._spawn(self._setup_frame(page, child))

    async def _setup_frame(self, page: Page, session: Session) -> None:
        self._subscribe(page, session)
        await _enable(session)


async def _enable(session: Session) -> None:
    for domain in ("Page", "Runtime", "DOM", "Accessibility", "Network", "Log"):
        await session.send(f"{domain}.enable")
    await session.send("Page.setLifecycleEventsEnabled", {"enabled": True})
    await session.send("Emulation.setFocusEmulationEnabled", {"enabled": True})
    await session.send("Runtime.addBinding", {"name": BINDING, "executionContextName": WORLD})
    await session.send(
        "Page.addScriptToEvaluateOnNewDocument",
        {"source": OBSERVER_JS, "worldName": WORLD, "runImmediately": True},
    )
    await session.send("Page.setInterceptFileChooserDialog", {"enabled": True})
    await session.send(
        "Target.setAutoAttach",
        {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True},
    )


async def _capture_error_body(page: Page, session: Session, request_id: str) -> None:
    await asyncio.sleep(0.05)
    try:
        res = await session.send("Network.getResponseBody", {"requestId": request_id})
    except (CdpError, CdpTimeout, CdpDisconnected):
        return
    body = str(res.get("body", ""))
    if body and not res.get("base64Encoded"):
        page.tracker.record_error_body(request_id, body)


def _on_exception(page: Page, params: JsonObject) -> None:
    details = params.get("exceptionDetails", {})
    exc = details.get("exception", {})
    msg = exc.get("description") or details.get("text") or "uncaught exception"
    page.tracker.on_error(f"js: {msg}")


def _on_console(page: Page, params: JsonObject) -> None:
    if params.get("type") != "error":
        return
    args = params.get("args", [])
    parts = [str(a.get("value") or a.get("description") or "") for a in args[:3]]
    text = " ".join(p for p in parts if p)
    if text:
        page.tracker.on_error(f"console.error: {text}")


def _on_log(page: Page, params: JsonObject) -> None:
    entry = params.get("entry", {})
    if entry.get("level") == "error":
        text = str(entry.get("text") or "")
        if text:
            page.tracker.on_error(f"log: {text}")


def _on_binding(page: Page, params: JsonObject) -> None:
    if params.get("name") != BINDING:
        return
    if params.get("payload") == "submit-blocked":
        page.tracker.note("the page tried to submit a form and the commit guard stopped it")
    else:
        page.tracker.touch(dom_changed=True)


def _on_context(page: Page, session: Session, params: JsonObject) -> None:
    context = params["context"]
    if context.get("name") == WORLD:
        contexts = page.armed_contexts.setdefault(session.session_id, set())
        contexts.add(int(context["id"]))


def _on_dialog(page: Page, params: JsonObject) -> None:
    kind = str(params.get("type", "dialog"))
    message = str(params.get("message", ""))[:300]
    prompt = str(params.get("defaultPrompt", ""))[:120]
    page.tracker.set_dialog(DialogInfo(kind=kind, message=message, default_prompt=prompt))
    page.dialog_event.set()


def _on_chooser(page: Page, params: JsonObject) -> None:
    page.chooser = params
    page.chooser_event.set()


def _on_frame_detached(page: Page, params: JsonObject) -> None:
    target = params.get("targetId")
    if target:
        page.frames.pop(target, None)
