"""The web backend: drives a dedicated Chrome over CDP, using only trusted input events."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jiaoduan.backends.web import attach, reading
from jiaoduan.backends.web import keys as keymap
from jiaoduan.backends.web.acting import INPUT_TIMEOUT, Actor
from jiaoduan.backends.web.cdp import CdpDisconnected, CdpError, CdpTimeout, Connection
from jiaoduan.backends.web.launch import (
    ChromeNotFound,
    ChromeProcess,
    default_profile,
    launch_chrome,
    profile_owner,
)
from jiaoduan.backends.web.page import (
    JsonObject,
    Page,
    as_web,
    call_function_on,
    describe,
    guard_no_dialog,
    is_gone,
)
from jiaoduan.backends.web.scripts import COMMIT_FACTS_JS, KEY_CONTEXT_JS
from jiaoduan.backends.web.tabs import Tabs
from jiaoduan.backends.web.targets import Targets
from jiaoduan.backends.web.tree import WebHandle
from jiaoduan.backends.web.window import activate_app
from jiaoduan.core import paths
from jiaoduan.core.errors import (
    BACKEND_UNAVAILABLE,
    INVALID_ARGS,
    NO_SURFACE,
    NOT_ACTIONABLE,
    NOT_SUPPORTED,
    STALE_REF,
    LayerError,
)
from jiaoduan.core.gate import Policy
from jiaoduan.core.humancheck import HumanCheck
from jiaoduan.core.model import (
    Action,
    ActionKind,
    CommitFacts,
    Delivery,
    DialogInfo,
    DownloadRecord,
    Frame,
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


@dataclass(frozen=True)
class WebOptions:
    profile: Path
    headless: bool = True
    mock_keychain: bool = False
    extra_args: tuple[str, ...] = ()
    # The in-page submit guard also stops a person's own clicks (signing in, creating an
    # account). Under the ``allow`` commit policy nothing is gated, so the guard stays out.
    page_guard: bool = True
    net_gate: bool = False
    commit_policy: Policy = Policy.ASK
    downloads_dir: Path | None = None
    # The profile directory of a person's own running Chrome, to work in tabs of that browser
    # instead of launching one.
    attach: Path | None = None


def default_options() -> WebOptions:
    return WebOptions(profile=default_profile())


def _frontmost_bundle() -> str | None:
    """The app a person is using, so a window opening does not take it from them."""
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


class WebBackend:
    def __init__(self, options: WebOptions | None = None) -> None:
        self._options = options or default_options()
        self.name = "web" if self._options.attach is None else "chrome"
        self._attach_lock = asyncio.Lock()
        self._chrome: ChromeProcess | None = None
        self._conn: Connection | None = None
        self._forms: FormSupport | None = None
        self._downloads_dir = self._options.downloads_dir or paths.downloads_dir()
        self._targets = Targets(
            lambda: self._connection,
            self._downloads_dir,
            net_gate=self._options.net_gate,
            commit_policy=self._options.commit_policy,
            prefix=self.name,
            own_only=self._options.attach is not None,
        )
        self._tabs = Tabs(
            lambda: self._connection, self._targets, page_guard=self._options.page_guard
        )
        self._actor = Actor()

    @property
    def _connection(self) -> Connection:
        if self._conn is None:
            raise LayerError(BACKEND_UNAVAILABLE, "the browser is not running")
        return self._conn

    async def start(self) -> None:
        """Idempotent: a second Chrome on the same profile would hand off to the first and exit."""
        if self._options.attach is not None:
            await self._attach(self._options.attach)
            return
        if self._conn is not None:
            return
        front = None if self._options.headless else _frontmost_bundle()
        extra = list(self._options.extra_args)
        if self._options.mock_keychain and not self._options.headless:
            extra.append("--use-mock-keychain")
        try:
            self._chrome = await launch_chrome(
                self._options.profile, headless=self._options.headless, extra_args=tuple(extra)
            )
        except ChromeNotFound as exc:
            raise LayerError(BACKEND_UNAVAILABLE, str(exc)) from exc
        conn = Connection(self._chrome.transport)
        self._conn = conn
        conn.start()
        self._targets.listen(conn)
        await conn.send("Target.setDiscoverTargets", {"discover": True})
        await conn.send(
            "Target.setAutoAttach",
            {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True},
        )
        self._downloads_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            await conn.send(
                "Browser.setDownloadBehavior",
                {
                    "behavior": "allow",
                    "downloadPath": str(self._downloads_dir),
                    "eventsEnabled": True,
                },
            )
        except CdpError as exc:
            log.debug("Browser.setDownloadBehavior unavailable: %s", exc)
        if front is not None:
            await asyncio.sleep(0.5)
            subprocess.run(["open", "-b", front], check=False)

    async def _attach(self, directory: Path) -> None:
        """Connect to the person's Chrome, or again after they quit it. It is theirs: its
        download settings stay as they are, and stopping only disconnects."""
        async with self._attach_lock:
            if self._conn is not None:
                if not self._conn.closed:
                    return
                self._targets.forget_all()
                self._conn = None
            conn = Connection(await attach.connect(directory))
            conn.start()
            self._conn = conn
            self._targets.listen(conn)
            # Tells us of new tabs, so the ones our tabs open are found, and of title changes.
            await conn.send(
                "Target.setDiscoverTargets", {"discover": True, "filter": [{"type": "page"}]}
            )

    async def stop(self) -> None:
        if self._conn is None:
            return
        await self._tabs.dispose_contexts(self._conn)
        if self._chrome is None:
            await self._conn.close()
            self._conn = None
            self._targets.forget_all()
            return
        try:
            await self._conn.send("Browser.close", timeout=3)
        except (CdpTimeout, CdpDisconnected) as exc:
            log.info("browser did not take Browser.close: %s", exc)
        await self._chrome.stop()
        await self._conn.close()
        self._conn = None

    # Surfaces

    def _page(self, surface: SurfaceId) -> Page:
        page = self._targets.pages.get(surface)
        if page is None:
            raise LayerError(NO_SURFACE, f"{surface} is not open", hint="call surfaces()")
        return page

    async def surfaces(self) -> list[Surface]:
        return [
            describe(p) for p in self._targets.pages.values()
            if not p.url.startswith(("chrome://", "devtools://", "chrome-extension://"))
        ]

    async def describe(self, surface: SurfaceId) -> Surface:
        return describe(self._page(surface))

    async def open_context(
        self, target: str, *, guard: bool = True, context: str | None = None
    ) -> Surface:
        return await self.open(target, guard=guard, context=context)

    async def open(
        self, target: str, *, guard: bool = True, context: str | None = None
    ) -> Surface:
        url = self._allowed(_as_url(target))
        if self._options.attach is not None:
            await self._attach(self._options.attach)
        page = await self._tabs.open(url, guard=guard, context=context)
        return describe(page)

    async def navigate(self, surface: SurfaceId, target: str) -> None:
        await self._tabs.navigate(self._page(surface), self._allowed(_as_url(target)))

    def _allowed(self, url: str) -> str:
        """In a person's Chrome only web pages: its settings, passwords and files are theirs."""
        if self._options.attach is not None and not url.lower().startswith(("http://", "https://")):
            raise LayerError(INVALID_ARGS, f"only http and https pages open in {self.name}: {url}")
        return url

    async def history(self, surface: SurfaceId, action: str) -> str:
        return await self._tabs.history(self._page(surface), action)

    async def respond_dialog(
        self, surface: SurfaceId, accept: bool, prompt_text: str | None = None
    ) -> DialogInfo:
        return await self._tabs.respond_dialog(self._page(surface), accept, prompt_text)

    def downloads(self, surface: SurfaceId | None = None) -> tuple[DownloadRecord, ...]:
        if surface is not None:
            return self._page(surface).tracker.all_downloads()
        out: list[DownloadRecord] = []
        for page in self._targets.pages.values():
            out.extend(page.tracker.all_downloads())
        return tuple(out)

    def pending_dialog(self, surface: SurfaceId) -> DialogInfo | None:
        return self._page(surface).tracker.pending_dialog

    def form_support(self) -> FormSupport:
        from jiaoduan.backends.web.forms import WebForms

        if self._forms is None:
            self._forms = WebForms(self)
        return self._forms

    async def _install_guard(self, page: Page) -> None:
        await self._tabs.install_guard(page)

    async def close_surface(self, surface: SurfaceId) -> None:
        await self._tabs.close(self._page(surface))

    # Reading

    async def read_tree(self, surface: SurfaceId) -> list[RawNode]:
        page = self._page(surface)
        await page.ready.wait()
        guard_no_dialog(page)
        return await reading.read_tree(page)

    async def human_check(self, surface: SurfaceId) -> HumanCheck | None:
        return await reading.human_check(self._page(surface))

    async def show(self, surface: SurfaceId) -> None:
        """Bring the tab, and the Chrome it is in, in front of the person."""
        page = self._page(surface)
        if self._options.headless:
            raise LayerError(
                NOT_SUPPORTED, "this browser has no window",
                hint="`jiaoduan settings show-browser on`, from the next start",
            )
        await page.session.send("Page.bringToFront")
        attached = self._options.attach
        pid = profile_owner(attached or self._options.profile)
        if pid is None or not await asyncio.to_thread(activate_app, pid):
            raise LayerError(
                NOT_ACTIONABLE, f"{surface} is the front tab now, but its window did not come up"
            )

    # Commit facts

    async def commit_facts(self, surface: SurfaceId, handle: Handle) -> CommitFacts:
        page = self._page(surface)
        web = as_web(handle)
        session = page.session_for(web.session_id)
        result = await call_function_on(session, web.backend_id, COMMIT_FACTS_JS)
        value = result["result"].get("value") or {}
        return CommitFacts(bool(value.get("submit")), bool(value.get("search")))

    async def key_context(self, surface: SurfaceId, keys: str) -> KeyContext:
        strokes = keymap.parse_keys(keys)
        if not any(stroke.is_return for stroke in strokes):
            return KeyContext()
        page = self._page(surface)
        for session in (page.session, *page.frames.values()):
            evaluated = await session.send("Runtime.evaluate", {
                "expression": f"({KEY_CONTEXT_JS}).call(window)", "returnByValue": True,
            })
            value = evaluated["result"].get("value") or {}
            if value.get("submit"):
                return KeyContext(True, str(value.get("detail", "")))
        return KeyContext()

    async def arm_commit(self, surface: SurfaceId, milliseconds: int) -> None:
        page = self._page(surface)
        if page.netgate is not None:
            page.netgate.arm(milliseconds / 1000.0)
        expression = (
            f"window.__jiaoduanGuard && (window.__jiaoduanGuard.armedUntil"
            f" = Date.now() + {int(milliseconds)}); 1"
        )
        for session in (page.session, *page.frames.values()):
            for context in tuple(page.armed_contexts.get(session.session_id, ())):
                try:
                    await session.send(
                        "Runtime.evaluate", {"expression": expression, "contextId": context}
                    )
                except CdpError:
                    page.armed_contexts[session.session_id].discard(context)

    # Settling

    def begin(self, surface: SurfaceId) -> Mark:
        return self._page(surface).tracker.mark()

    async def settle(self, surface: SurfaceId, mark: Mark, budget: float) -> Settle:
        return await self._page(surface).tracker.wait(mark, budget)

    async def wait_stable(self, surface: SurfaceId, quiet_ms: int, timeout: float) -> bool:
        tracker = self._page(surface).tracker
        quiet_sec = max(0.05, quiet_ms / 1000.0)
        deadline = time.monotonic() + timeout
        while True:
            if tracker.quiet_for(quiet_sec):
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.05)

    async def extract_raw(self, surface: SurfaceId, full: bool = False) -> JsonObject:
        page = self._page(surface)
        await page.ready.wait()
        guard_no_dialog(page)
        return await reading.extract_raw(page, full)

    # Input

    async def perform(self, surface: SurfaceId, handle: Handle, action: Action) -> Delivery:
        page = self._page(surface)
        web = as_web(handle)
        if action.kind is not ActionKind.DIALOG:
            guard_no_dialog(page)
        page.invalidate()
        try:
            return await self._actor.perform(page, web, action)
        except CdpTimeout as exc:
            raise LayerError(
                NOT_ACTIONABLE, f"the page did not answer: {exc}", delivery=Delivery.UNCERTAIN,
                hint="read the UI before doing anything else",
            ) from exc
        except CdpError as exc:
            if is_gone(exc):
                raise LayerError(
                    STALE_REF, f"the element no longer exists: {exc.detail}",
                    hint="call observe and use a ref from it",
                ) from exc
            raise LayerError(NOT_ACTIONABLE, f"the page refused: {exc.detail}") from exc

    async def key(self, surface: SurfaceId, keys: str) -> Delivery:
        page = self._page(surface)
        guard_no_dialog(page)
        page.invalidate()
        page.dialog_event.clear()
        for stroke in keymap.parse_keys(keys):
            await self._actor.press_stroke(page, page.session, stroke)
            if page.dialog_event.is_set():
                return Delivery.DELIVERED
        return Delivery.DELIVERED

    # Used by operator views

    async def preview(self, surface: SurfaceId, width: int) -> str:
        """The visible part of a tab as a base64 JPEG at most ``width`` pixels wide."""
        return await reading.preview(self._page(surface), width)

    async def look(self, surface: SurfaceId, width: int) -> Picture:
        """What an agent sees with look: the visible part of the tab."""
        jpeg, client_width, client_height, scale = await reading.viewport_picture(
            self._page(surface), width
        )
        return Picture(jpeg, Frame(surface, 0, 0.0, 0.0, client_width, client_height, scale))

    @property
    def visible(self) -> bool:
        """Whether agents' Chrome windows are on screen, as opposed to headless."""
        return not self._options.headless

    # Used by widget drivers

    def page(self, surface: SurfaceId) -> Page:
        return self._page(surface)

    async def call_on(
        self, surface: SurfaceId, handle: Handle, function: str,
        args: list[object] | None = None,
    ) -> Any:
        """Run a function on an element and return its JSON result."""
        page = self._page(surface)
        if hasattr(page, "invalidate"):
            page.invalidate()
        web = as_web(handle)
        session = page.session_for(web.session_id)
        encoded = [{"value": a} for a in (args or [])]
        try:
            result = await call_function_on(session, web.backend_id, function, encoded)
        except CdpError as exc:
            if is_gone(exc):
                raise LayerError(
                    STALE_REF, f"the element no longer exists: {exc.detail}",
                    hint="call observe and use a ref from it",
                ) from exc
            raise
        if "exceptionDetails" in result:
            raise LayerError(
                NOT_ACTIONABLE,
                f"page script failed: {json.dumps(result['exceptionDetails'])[:200]}",
            )
        return result["result"].get("value")

    async def type_keys(self, surface: SurfaceId, handle: Handle, text: str) -> None:
        """Character-by-character key events, for fields that ignore inserted text."""
        page = self._page(surface)
        if hasattr(page, "invalidate"):
            page.invalidate()
        web = as_web(handle)
        session = page.session_for(web.session_id)
        for character in text:
            if character.isascii() and character.isprintable():
                stroke = keymap.parse_chord(character if character != " " else "space")
                await self._actor.press_stroke(None, session, stroke)
            else:
                await session.send("Input.insertText", {"text": character})

    async def insert_text(self, surface: SurfaceId, handle: Handle, text: str) -> None:
        page = self._page(surface)
        if hasattr(page, "invalidate"):
            page.invalidate()
        web = as_web(handle)
        session = page.session_for(web.session_id)
        await session.send("Input.insertText", {"text": text}, timeout=INPUT_TIMEOUT)

    async def document_of(self, surface: SurfaceId, handle: Handle) -> WebHandle:
        """The document an element belongs to, which outlives the element itself."""
        web = as_web(handle)
        session = self._page(surface).session_for(web.session_id)
        document = await session.send("DOM.getDocument", {"depth": 0})
        return WebHandle(web.session_id, int(document["root"]["backendNodeId"]))

    async def file_inputs(self, surface: SurfaceId) -> list[WebHandle]:
        """Every file input, hidden ones included: they rarely appear in the accessibility tree."""
        return await reading.file_inputs(self._page(surface))


def _as_url(target: str) -> str:
    return target if "://" in target or target.startswith(("about:", "data:")) else (
        f"https://{target}"
    )
