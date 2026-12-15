"""The web backend: drives a dedicated Chrome over CDP, using only trusted input events."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.resources
import json
import logging
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jiaoduan.backends.web import keys as keymap
from jiaoduan.backends.web.cdp import CdpDisconnected, CdpError, CdpTimeout, Connection, Session
from jiaoduan.backends.web.launch import (
    ChromeNotFound,
    ChromeProcess,
    default_profile,
    launch_chrome,
)
from jiaoduan.backends.web.netgate import NetGate
from jiaoduan.backends.web.settle import SettleTracker
from jiaoduan.backends.web.tree import (
    WebHandle,
    convert,
    dom_facts,
    mark_clickable,
)
from jiaoduan.core import paths
from jiaoduan.core.errors import (
    BACKEND_UNAVAILABLE,
    DIALOG_OPEN,
    INVALID_ARGS,
    NO_SURFACE,
    NOT_ACTIONABLE,
    NOT_SUPPORTED,
    STALE_REF,
    LayerError,
)
from jiaoduan.core.gate import Policy
from jiaoduan.core.model import (
    Action,
    ActionKind,
    CommitFacts,
    Delivery,
    DialogInfo,
    DownloadRecord,
    Handle,
    KeyContext,
    Mark,
    RawNode,
    Role,
    Settle,
    Surface,
    SurfaceId,
)

if TYPE_CHECKING:
    from jiaoduan.forms.schema import FormSupport

log = logging.getLogger(__name__)

JsonObject = dict[str, Any]

WORLD = "jiaoduan"
BINDING = "jiaoduanEvent"
_INPUT_TIMEOUT = 5.0
_CHOOSER_WAIT = 3.0
_READ_ATTEMPTS = 4
_READ_RETRY = 0.1
_STABLE_ATTEMPTS = 12
_STABLE_WAIT = 0.03
_OPEN_BUDGET = 15.0
_SCROLL_FRACTION = 0.8
_PREVIEW_TIMEOUT = 5.0
_GONE_MESSAGES = ("no node", "could not find node", "does not belong", "cannot find context")

OBSERVER_JS = f"""(() => {{
  if (window.__jiaoduanObserver) return;
  window.__jiaoduanObserver = true;
  let last = 0;
  new MutationObserver(() => {{
    const now = Date.now();
    if (now - last > 40) {{
      last = now;
      if (typeof {BINDING} === 'function') {BINDING}('m');
    }}
  }}).observe(document, {{subtree: true, childList: true, attributes: true, characterData: true}});
}})();"""

# method=get alone does not make a search: Greenhouse's application form is a GET form whose
# script posts the answers itself. A GET form that asks for personal data is treated as a commit.
SEARCH_FORM_JS = r"""(form) => {
  if (form.getAttribute('role') === 'search') return true;
  if ((form.getAttribute('method') || '').toLowerCase() !== 'get') return false;
  const personal = /\b(name|email|tel|street-address|postal-code|bday|username|cc-number)\b/i;
  return ![...form.elements].some((field) => field.tagName === 'TEXTAREA'
    || ['file', 'password', 'email', 'tel'].includes((field.type || '').toLowerCase())
    || personal.test(field.getAttribute('autocomplete') || ''));
}"""

GUARD_JS = f"""(() => {{
  if (window.__jiaoduanGuard) return;
  const guard = {{armedUntil: 0}};
  window.__jiaoduanGuard = guard;
  window.addEventListener('submit', (event) => {{
    if (Date.now() < guard.armedUntil) return;
    const form = event.target;
    if (form.getAttribute && ({SEARCH_FORM_JS})(form)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (typeof {BINDING} === 'function') {BINDING}('submit-blocked');
  }}, true);
}})();"""

COMMIT_FACTS_JS = f"""function () {{
  const el = this.nodeType === 1 ? this : this.parentElement;
  if (!el) return {{submit: false, search: false}};
  const button = el.closest('button, input[type=submit], input[type=image]');
  const form = (button && button.form) || el.closest('form');
  const submit = !!(button && form && (button.type === 'submit' || button.type === 'image'));
  const search = !!form && ({SEARCH_FORM_JS})(form);
  return {{submit, search}};
}}"""

KEY_CONTEXT_JS = """function () {
  let el = document.activeElement;
  while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement;
  if (!el || el === document.body) return {submit: false, detail: 'nothing focused'};
  const tag = el.tagName;
  const type = (el.getAttribute('type') || 'text').toLowerCase();
  const expanded = el.getAttribute('aria-expanded') === 'true';
  const single = tag === 'INPUT'
    && !['button', 'checkbox', 'radio', 'file', 'reset', 'submit', 'image'].includes(type);
  const form = el.form || el.closest('form');
  return {
    submit: !!form && single && !expanded,
    detail: 'focus is in a single-line field of a form and no popup is open',
  };
}"""

# DOM.getNodeForLocation answers in document coordinates once a page has scrolled (Chrome 157),
# so the hit test runs in the target's own document. The point arrives in the coordinates of the
# session's viewport; same-process iframes in between are subtracted on the way down.
HIT_JS = """function (x, y) {
  const doc = this.ownerDocument;
  const chain = [];
  try {
    for (let w = doc.defaultView; w && w.frameElement; w = w.parent) chain.unshift(w.frameElement);
  } catch (error) {
    // A cross-origin parent ends the chain; its frame has its own session and coordinates.
  }
  for (const frame of chain) {
    const box = frame.getBoundingClientRect();
    const style = frame.ownerDocument.defaultView.getComputedStyle(frame);
    x -= box.left + frame.clientLeft + parseFloat(style.paddingLeft);
    y -= box.top + frame.clientTop + parseFloat(style.paddingTop);
  }
  let hit = doc.elementFromPoint(x, y);
  while (hit && hit.shadowRoot) {
    const inner = hit.shadowRoot.elementFromPoint(x, y);
    if (!inner || inner === hit) break;
    hit = inner;
  }
  if (!hit) return {ok: false, name: 'nothing'};
  const within = (node, ancestor) => {
    for (let w = node; w; w = w.parentNode || w.host || null) if (w === ancestor) return true;
    return false;
  };
  const page = hit === doc.body || hit === doc.documentElement;
  const ok = within(hit, this) || (!page && within(this, hit)) || hit.control === this
    || (this.labels ? [...this.labels].includes(hit) : false);
  return {ok, name: hit.nodeName};
}"""

CENTER_JS = """function () {
  const el = this.nodeType === 1 ? this : this.parentElement;
  if (el) el.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
  return !!el;
}"""

LABEL_OF_JS = """function () { return (this.labels && this.labels[0]) || null; }"""

IS_FILE_INPUT_JS = """function () {
  return this.tagName === 'INPUT' && (this.type || '').toLowerCase() === 'file';
}"""

SELECT_ALL_JS = """function () {
  this.focus();
  if (this.select) { this.select(); return true; }
  const selection = this.ownerDocument.getSelection();
  const range = this.ownerDocument.createRange();
  range.selectNodeContents(this);
  selection.removeAllRanges();
  selection.addRange(range);
  return true;
}"""

CARET_END_JS = """function () {
  this.focus();
  if (this.setSelectionRange && typeof this.value === 'string') {
    this.setSelectionRange(this.value.length, this.value.length);
    return true;
  }
  const selection = this.ownerDocument.getSelection();
  selection.selectAllChildren(this);
  selection.collapseToEnd();
  return true;
}"""

SCROLL_JS = """function (dx, dy) {
  // A replaced element has no ancestors left, and the walk below would scroll the page.
  if (!this.isConnected) return {gone: true};
  let el = this.nodeType === 1 ? this : this.parentElement;
  // Overflowing content alone is not a scroller: a row whose long text spills out would
  // swallow the scroll. The axis being scrolled must allow scrolling too.
  const scrolls = (overflow) => /(auto|scroll|overlay)/.test(overflow);
  const tall = (e) => {
    const style = getComputedStyle(e);
    return (dy !== 0 && scrolls(style.overflowY) && e.scrollHeight > e.clientHeight + 1)
      || (dx !== 0 && scrolls(style.overflowX) && e.scrollWidth > e.clientWidth + 1);
  };
  while (el && el !== document.documentElement && !tall(el)) el = el.parentElement;
  const target = el || document.scrollingElement || document.documentElement;
  const box = target === document.scrollingElement || target === document.documentElement
    ? {w: innerWidth, h: innerHeight}
    : {w: target.clientWidth, h: target.clientHeight};
  target.scrollBy(dx * box.w, dy * box.h);
  const maxY = Math.max(0, target.scrollHeight - box.h);
  const pct = maxY > 0 ? Math.min(100, Math.round((target.scrollTop / maxY) * 100)) : 100;
  return {pct, atBottom: target.scrollTop + box.h >= target.scrollHeight - 2};
}"""


@dataclass
class Page:
    surface: SurfaceId
    target_id: str
    session: Session
    tracker: SettleTracker = field(default_factory=SettleTracker)
    frames: dict[str, Session] = field(default_factory=dict)
    title: str = ""
    url: str = "about:blank"
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    guard_script: str | None = None
    armed_contexts: dict[str, set[int]] = field(default_factory=dict)
    reserved: bool = False
    load_seen: asyncio.Event = field(default_factory=asyncio.Event)
    chooser: JsonObject | None = None
    chooser_event: asyncio.Event = field(default_factory=asyncio.Event)
    context_id: str | None = None
    opener_target_id: str | None = None
    cached_generation: int = -1
    cached_tree: list[RawNode] | None = None
    netgate: NetGate | None = None
    dialog_event: asyncio.Event = field(default_factory=asyncio.Event)

    def invalidate(self) -> None:
        self.cached_tree = None
        self.cached_generation = -1

    def session_for(self, session_id: str) -> Session:
        if session_id == self.session.session_id:
            return self.session
        for session in self.frames.values():
            if session.session_id == session_id:
                return session
        raise LayerError(STALE_REF, "the frame holding that element is gone",
                         hint="call observe")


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
    name = "web"

    def __init__(self, options: WebOptions | None = None) -> None:
        self._options = options or default_options()
        self._chrome: ChromeProcess | None = None
        self._conn: Connection | None = None
        self._pages: dict[SurfaceId, Page] = {}
        self._by_target: dict[str, Page] = {}
        self._contexts: dict[str, str] = {}
        self._next_surface = 1
        self._next_context = 1
        self._tasks: set[asyncio.Task[Any]] = set()
        self._open_lock = asyncio.Lock()
        self._forms: FormSupport | None = None
        self._downloads_dir = self._options.downloads_dir or paths.downloads_dir()

    @property
    def _connection(self) -> Connection:
        if self._conn is None:
            raise LayerError(BACKEND_UNAVAILABLE, "the browser is not running")
        return self._conn

    async def start(self) -> None:
        """Idempotent: a second Chrome on the same profile would hand off to the first and exit."""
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
        conn.on("Target.attachedToTarget", self._on_attached)
        conn.on("Target.detachedFromTarget", self._on_detached)
        conn.on("Target.targetInfoChanged", self._on_target_changed)
        conn.on("Browser.downloadWillBegin", self._on_download_begin)
        conn.on("Browser.downloadProgress", self._on_download_progress)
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

    async def stop(self) -> None:
        if self._conn is None or self._chrome is None:
            return
        for ctx_id in tuple(self._contexts.values()):
            with contextlib.suppress(CdpError, CdpTimeout, CdpDisconnected):
                await self._conn.send("Target.disposeBrowserContext", {"browserContextId": ctx_id})
        self._contexts.clear()
        try:
            await self._conn.send("Browser.close", timeout=3)
        except (CdpTimeout, CdpDisconnected) as exc:
            log.info("browser did not take Browser.close: %s", exc)
        await self._chrome.stop()
        await self._conn.close()
        self._conn = None

    # Target bookkeeping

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
        if info["type"] != "page":
            return
        session = self._connection.session(params["sessionId"])
        surface = SurfaceId(f"web:{self._next_surface}")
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
        self._pages[surface] = page
        self._by_target[info["targetId"]] = page
        if opener_id and opener_id in self._by_target:
            self._by_target[opener_id].tracker.on_opened_surface(self._describe(page))
        self._spawn(self._setup(page))

    def _on_download_begin(self, params: JsonObject) -> None:
        guid = str(params.get("guid", ""))
        filename = str(params.get("suggestedFilename") or guid or "download")
        frame_id = str(params.get("frameId", ""))
        dest = str(self._downloads_dir / filename)
        target = next(
            (p for p in self._pages.values() if p.tracker.main_frame_id == frame_id),
            None,
        )
        if target is None and self._pages:
            target = next(reversed(self._pages.values()))
        if target is not None:
            target.tracker.on_download_begin(guid, filename, dest)

    def _on_download_progress(self, params: JsonObject) -> None:
        guid = str(params.get("guid", ""))
        received = int(params.get("receivedBytes", 0))
        total = int(params.get("totalBytes", 0))
        state = str(params.get("state", "inProgress"))
        for page in self._pages.values():
            page.tracker.on_download_progress(guid, received, total, state)

    def _on_detached(self, params: JsonObject) -> None:
        target = params.get("targetId")
        page = self._by_target.pop(target, None) if target else None
        if page is not None:
            self._pages.pop(page.surface, None)

    def _on_target_changed(self, params: JsonObject) -> None:
        info = params["targetInfo"]
        page = self._by_target.get(info["targetId"])
        if page is not None:
            page.title = info["title"]
            page.url = info["url"]

    async def _setup(self, page: Page) -> None:
        await self._subscribe(page, page.session)
        await self._enable(page, page.session)
        if self._options.net_gate:
            page.netgate = NetGate(
                page.session,
                lambda: page.url,
                self._options.commit_policy,
                on_block=lambda b: page.tracker.note(
                    f"network gate blocked {b.method}: {b.reason}"
                ),
            )
            await page.netgate.enable()
        frames = await page.session.send("Page.getFrameTree")
        page.tracker.main_frame_id = frames["frameTree"]["frame"]["id"]
        page.ready.set()

    async def _enable(self, page: Page, session: Session) -> None:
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

    def _subscribe(self, page: Page, session: Session) -> Awaitable[None]:
        tracker = page.tracker
        session.on("Network.requestWillBeSent", tracker.on_request)
        session.on("Network.responseReceived", lambda p: self._on_response(page, session, p))
        session.on("Network.loadingFinished", tracker.on_finished)
        session.on("Network.loadingFailed", tracker.on_failed)
        session.on("Runtime.exceptionThrown", lambda p: self._on_exception(page, p))
        session.on("Runtime.consoleAPICalled", lambda p: self._on_console(page, p))
        session.on("Log.entryAdded", lambda p: self._on_log(page, p))
        session.on("Page.frameNavigated", tracker.on_navigated)
        session.on("Page.frameStartedLoading", lambda p: tracker.on_frame_loading(p, True))
        session.on("Page.frameStoppedLoading", lambda p: tracker.on_frame_loading(p, False))
        session.on("Page.loadEventFired", lambda _: page.load_seen.set())
        session.on("Page.javascriptDialogOpening", lambda p: self._on_dialog(page, session, p))
        session.on("Page.fileChooserOpened", lambda p: self._on_chooser(page, p))
        session.on("Runtime.bindingCalled", lambda p: self._on_binding(page, p))
        session.on(
            "Runtime.executionContextCreated", lambda p: self._on_context(page, session, p)
        )
        session.on(
            "Target.attachedToTarget", lambda p: self._on_frame_attached(page, session, p)
        )
        session.on("Target.detachedFromTarget", lambda p: self._on_frame_detached(page, p))
        return _done()

    def _on_response(self, page: Page, session: Session, params: JsonObject) -> None:
        page.tracker.on_response(params)
        status = int(params.get("response", {}).get("status", 0))
        rtype = str(params.get("type", ""))
        if status >= 400 and rtype in {"XHR", "Fetch"}:
            request_id = str(params.get("requestId", ""))
            if request_id:
                self._spawn(self._capture_error_body(page, session, request_id))

    async def _capture_error_body(
        self, page: Page, session: Session, request_id: str
    ) -> None:
        await asyncio.sleep(0.05)
        try:
            res = await session.send("Network.getResponseBody", {"requestId": request_id})
        except (CdpError, CdpTimeout, CdpDisconnected):
            return
        body = str(res.get("body", ""))
        if body and not res.get("base64Encoded"):
            page.tracker.record_error_body(request_id, body)

    def _on_exception(self, page: Page, params: JsonObject) -> None:
        details = params.get("exceptionDetails", {})
        exc = details.get("exception", {})
        msg = exc.get("description") or details.get("text") or "uncaught exception"
        page.tracker.on_error(f"js: {msg}")

    def _on_console(self, page: Page, params: JsonObject) -> None:
        if params.get("type") != "error":
            return
        args = params.get("args", [])
        parts = [str(a.get("value") or a.get("description") or "") for a in args[:3]]
        text = " ".join(p for p in parts if p)
        if text:
            page.tracker.on_error(f"console.error: {text}")

    def _on_log(self, page: Page, params: JsonObject) -> None:
        entry = params.get("entry", {})
        if entry.get("level") == "error":
            text = str(entry.get("text") or "")
            if text:
                page.tracker.on_error(f"log: {text}")

    def _on_binding(self, page: Page, params: JsonObject) -> None:
        if params.get("name") != BINDING:
            return
        if params.get("payload") == "submit-blocked":
            page.tracker.note("the page tried to submit a form and the commit guard stopped it")
        else:
            page.tracker.touch(dom_changed=True)

    def _on_context(self, page: Page, session: Session, params: JsonObject) -> None:
        context = params["context"]
        if context.get("name") == WORLD:
            contexts = page.armed_contexts.setdefault(session.session_id, set())
            contexts.add(int(context["id"]))

    def _on_dialog(self, page: Page, session: Session, params: JsonObject) -> None:
        kind = str(params.get("type", "dialog"))
        message = str(params.get("message", ""))[:300]
        prompt = str(params.get("defaultPrompt", ""))[:120]
        page.tracker.set_dialog(DialogInfo(kind=kind, message=message, default_prompt=prompt))
        page.dialog_event.set()

    def _on_chooser(self, page: Page, params: JsonObject) -> None:
        page.chooser = params
        page.chooser_event.set()

    def _on_frame_attached(self, page: Page, parent: Session, params: JsonObject) -> None:
        info = params["targetInfo"]
        if info["type"] != "iframe":
            return
        child = self._connection.session(params["sessionId"])
        page.frames[info["targetId"]] = child
        self._spawn(self._setup_frame(page, child))

    async def _setup_frame(self, page: Page, session: Session) -> None:
        await self._subscribe(page, session)
        await self._enable(page, session)

    def _on_frame_detached(self, page: Page, params: JsonObject) -> None:
        target = params.get("targetId")
        if target:
            page.frames.pop(target, None)

    # Surfaces

    def _page(self, surface: SurfaceId) -> Page:
        page = self._pages.get(surface)
        if page is None:
            raise LayerError(NO_SURFACE, f"{surface} is not open", hint="call surfaces()")
        return page

    async def surfaces(self) -> list[Surface]:
        return [
            self._describe(p) for p in self._pages.values()
            if not p.url.startswith(("chrome://", "devtools://", "chrome-extension://"))
        ]

    def _describe(self, page: Page) -> Surface:
        return Surface(page.surface, "web", page.title, page.url)

    async def describe(self, surface: SurfaceId) -> Surface:
        return self._describe(self._page(surface))

    async def open_context(
        self, target: str, *, guard: bool = True, context: str | None = None
    ) -> Surface:
        return await self.open(target, guard=guard, context=context)

    async def open(
        self, target: str, *, guard: bool = True, context: str | None = None
    ) -> Surface:
        url = _as_url(target)
        context_id = await self._resolve_context(context)
        async with self._open_lock:
            blank = None if context_id is not None else await self._blank_page()
            page = blank or await self._new_window(context_id=context_id)
            page.reserved = True
        await page.ready.wait()
        if guard:
            await self._install_guard(page)
        await self._navigate(page, url)
        return self._describe(page)

    async def _resolve_context(self, context: str | None) -> str | None:
        if not context or context == "default":
            return None
        if context == "isolated":
            name = f"isolated-{self._next_context}"
            self._next_context += 1
            created = await self._connection.send("Target.createBrowserContext", {})
            ctx_id = str(created["browserContextId"])
            self._contexts[name] = ctx_id
            return ctx_id
        if context not in self._contexts:
            created = await self._connection.send("Target.createBrowserContext", {})
            self._contexts[context] = str(created["browserContextId"])
        return self._contexts[context]

    async def navigate(self, surface: SurfaceId, target: str) -> None:
        await self._navigate(self._page(surface), _as_url(target))

    async def history(self, surface: SurfaceId, action: str) -> str:
        page = self._page(surface)
        self._guard_no_dialog(page)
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
                    NOT_ACTIONABLE, f"no {action} history entry on {surface}",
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
        self, surface: SurfaceId, accept: bool, prompt_text: str | None = None
    ) -> DialogInfo:
        page = self._page(surface)
        dialog = page.tracker.pending_dialog
        if dialog is None:
            raise LayerError(NOT_ACTIONABLE, f"no JS dialog is open on {surface}")
        params: JsonObject = {"accept": accept}
        if prompt_text is not None:
            params["promptText"] = prompt_text
        await page.session.send("Page.handleJavaScriptDialog", params)
        page.tracker.clear_dialog()
        page.dialog_event.clear()
        page.invalidate()
        return dialog

    def downloads(self, surface: SurfaceId | None = None) -> tuple[DownloadRecord, ...]:
        if surface is not None:
            return self._page(surface).tracker.all_downloads()
        out: list[DownloadRecord] = []
        for page in self._pages.values():
            out.extend(page.tracker.all_downloads())
        return tuple(out)

    def pending_dialog(self, surface: SurfaceId) -> DialogInfo | None:
        return self._page(surface).tracker.pending_dialog

    def _guard_no_dialog(self, page: Page) -> None:
        dlg = page.tracker.pending_dialog
        if dlg is not None:
            raise LayerError(
                DIALOG_OPEN,
                f"a {dlg.kind} dialog is blocking {page.surface}: {dlg.message!r}",
                hint="call dialog(accept=true|false, text=...) before continuing",
            )

    def form_support(self) -> FormSupport:
        from jiaoduan.backends.web.forms import WebForms

        if self._forms is None:
            self._forms = WebForms(self)
        return self._forms

    async def _blank_page(self) -> Page | None:
        return next(
            (
                p for p in self._pages.values()
                if p.url == "about:blank" and not p.reserved and p.context_id is None
            ),
            None,
        )

    async def _new_window(self, *, context_id: str | None = None) -> Page:
        params: JsonObject = {"url": "about:blank", "newWindow": True, "background": True}
        if context_id is not None:
            params["browserContextId"] = context_id
        created = await self._connection.send("Target.createTarget", params)
        for _ in range(200):
            page = self._by_target.get(created["targetId"])
            if page is not None:
                return page
            await asyncio.sleep(0.01)
        raise LayerError(BACKEND_UNAVAILABLE, "the new window did not attach")

    async def _install_guard(self, page: Page) -> None:
        if not self._options.page_guard:
            return
        added = await page.session.send(
            "Page.addScriptToEvaluateOnNewDocument",
            {"source": GUARD_JS, "worldName": WORLD, "runImmediately": True},
        )
        page.guard_script = added["identifier"]

    async def _navigate(self, page: Page, url: str) -> None:
        self._guard_no_dialog(page)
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

    async def close_surface(self, surface: SurfaceId) -> None:
        page = self._page(surface)
        ctx_id = page.context_id
        await self._connection.send("Target.closeTarget", {"targetId": page.target_id})
        still_used = any(
            p.context_id == ctx_id for p in self._pages.values() if p is not page
        )
        if ctx_id and not still_used:
            for name, cid in list(self._contexts.items()):
                if cid == ctx_id:
                    self._contexts.pop(name, None)
            with contextlib.suppress(CdpError, CdpTimeout, CdpDisconnected):
                await self._connection.send(
                    "Target.disposeBrowserContext", {"browserContextId": ctx_id}
                )

    # Reading

    async def read_tree(self, surface: SurfaceId) -> list[RawNode]:
        page = self._page(surface)
        await page.ready.wait()
        self._guard_no_dialog(page)
        if (
            page.cached_tree is not None
            and page.cached_generation == page.tracker.dom_generation
        ):
            return page.cached_tree
        for attempt in range(_READ_ATTEMPTS):
            try:
                tree = [await self._read_page(page)]
                page.cached_tree = tree
                page.cached_generation = page.tracker.dom_generation
                return tree
            except CdpError as exc:  # the document was swapped under the read
                log.debug("tree read attempt %d failed: %s", attempt, exc)
                await asyncio.sleep(_READ_RETRY)
        tree = [await self._read_page(page)]
        page.cached_tree = tree
        page.cached_generation = page.tracker.dom_generation
        return tree

    async def _read_page(self, page: Page) -> RawNode:
        tree = await page.session.send("Page.getFrameTree")
        root = await self._read_frame(page, page.session, tree["frameTree"], is_oopif=False)
        if root is None:
            return RawNode(None, Role.DOCUMENT, "RootWebArea", page.title)
        # A frame tree only lists frames in its own process; out-of-process ones are targets.
        for frame_id, child in tuple(page.frames.items()):
            await self._attach_out_of_process(page, frame_id, child, root)
        return root

    async def _attach_out_of_process(
        self, page: Page, frame_id: str, child: Session, root: RawNode
    ) -> None:
        try:
            parent, owner = await self._owner_of(page, frame_id, child)
            tree = await child.send("Page.getFrameTree")
            subtree = await self._read_frame(page, child, tree["frameTree"], is_oopif=True)
        except CdpError as exc:
            log.debug("skipping out-of-process frame %s: %s", frame_id, exc)
            return
        if subtree is None:
            return
        host = _find_handle(root, WebHandle(parent.session_id, owner))
        if host is not None:
            host.children.append(subtree)
            return
        # The iframe element is not in the tree. If it is not rendered either (a hidden step,
        # a closed tab), neither is its content; otherwise keep the content reachable.
        try:
            await self._box(parent, owner)
        except LayerError:
            return
        root.children.append(subtree)

    async def _owner_of(
        self, page: Page, frame_id: str, child: Session
    ) -> tuple[Session, int]:
        candidates = [page.session, *(s for s in page.frames.values() if s is not child)]
        last: CdpError | None = None
        for session in candidates:
            try:
                owner = await session.send("DOM.getFrameOwner", {"frameId": frame_id})
            except CdpError as exc:
                last = exc
                continue
            return session, int(owner["backendNodeId"])
        raise last or CdpError("DOM.getFrameOwner", 0, "no session owns the frame")

    async def _read_frame(
        self, page: Page, session: Session, frame_node: JsonObject, is_oopif: bool
    ) -> RawNode | None:
        frame_id = frame_node["frame"]["id"]
        params: JsonObject = {} if is_oopif else {"frameId": frame_id}
        tree = await session.send("Accessibility.getFullAXTree", params)
        snapshot = await session.send(
            "DOMSnapshot.captureSnapshot", {"computedStyles": ["cursor"], "includeDOMRects": False}
        )
        facts = dom_facts(snapshot)
        root = convert(tree["nodes"], session.session_id, facts)
        if root is None:
            return None
        mark_clickable(root, session.session_id, facts)
        for child in frame_node.get("childFrames", []):
            await self._attach_child(page, session, child, root)
        return root

    async def _attach_child(
        self, page: Page, session: Session, child: JsonObject, parent_root: RawNode
    ) -> None:
        frame_id = child["frame"]["id"]
        try:
            owner = await session.send("DOM.getFrameOwner", {"frameId": frame_id})
            subtree = await self._read_frame(page, session, child, is_oopif=False)
        except CdpError as exc:
            log.debug("skipping frame %s: %s", frame_id, exc)
            return
        if subtree is None:
            return
        host = _find_handle(parent_root, WebHandle(session.session_id, owner["backendNodeId"]))
        (host or parent_root).children.append(subtree)

    # Commit facts

    async def _call_on(
        self,
        session: Session,
        backend_id: int,
        function: str,
        args: list[JsonObject] | None = None,
        by_value: bool = True,
    ) -> JsonObject:
        resolved = await session.send("DOM.resolveNode", {"backendNodeId": backend_id})
        object_id = resolved["object"]["objectId"]
        try:
            return await session.send("Runtime.callFunctionOn", {
                "functionDeclaration": function,
                "objectId": object_id,
                "arguments": args or [],
                "returnByValue": by_value,
            })
        finally:
            if by_value:
                await session.send("Runtime.releaseObject", {"objectId": object_id})

    async def commit_facts(self, surface: SurfaceId, handle: Handle) -> CommitFacts:
        page = self._page(surface)
        web = _web(handle)
        session = page.session_for(web.session_id)
        result = await self._call_on(session, web.backend_id, COMMIT_FACTS_JS)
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
        self._guard_no_dialog(page)
        source = (
            importlib.resources.files("jiaoduan.reading.extract")
            .joinpath("inpage.js")
            .read_text("utf-8")
        )
        expr = f"({source})({json.dumps({'full': full})})"
        params: JsonObject = {"expression": expr, "returnByValue": True}
        if page.tracker.main_frame_id:
            world = await page.session.send(
                "Page.createIsolatedWorld",
                {"frameId": page.tracker.main_frame_id, "worldName": WORLD},
            )
            params["contextId"] = int(world["executionContextId"])
        res = await page.session.send("Runtime.evaluate", params)
        value = res.get("result", {}).get("value")
        if not isinstance(value, dict):
            raise LayerError(NOT_ACTIONABLE, "could not extract structured content from page")
        return value

    # Input

    async def perform(self, surface: SurfaceId, handle: Handle, action: Action) -> Delivery:
        page = self._page(surface)
        web = _web(handle)
        if action.kind is not ActionKind.DIALOG:
            self._guard_no_dialog(page)
        page.invalidate()
        try:
            return await self._perform(page, web, action)
        except CdpTimeout as exc:
            raise LayerError(
                NOT_ACTIONABLE, f"the page did not answer: {exc}", delivery=Delivery.UNCERTAIN,
                hint="read the UI before doing anything else",
            ) from exc
        except CdpError as exc:
            detail = exc.detail.lower()
            if any(word in detail for word in _GONE_MESSAGES):
                raise LayerError(
                    STALE_REF, f"the element no longer exists: {exc.detail}",
                    hint="call observe and use a ref from it",
                ) from exc
            raise LayerError(NOT_ACTIONABLE, f"the page refused: {exc.detail}") from exc

    async def _perform(self, page: Page, web: WebHandle, action: Action) -> Delivery:
        kind = action.kind
        handlers: dict[ActionKind, Callable[[], Awaitable[Delivery]]] = {
            ActionKind.PRESS: lambda: self._click(page, web, 1, "left"),
            ActionKind.DOUBLE: lambda: self._click(page, web, 2, "left"),
            ActionKind.RIGHT: lambda: self._click(page, web, 1, "right"),
            ActionKind.HOVER: lambda: self._hover(page, web),
            ActionKind.FOCUS: lambda: self._focus(page, web),
            ActionKind.SET: lambda: self._set_text(page, web, action.text or ""),
            ActionKind.APPEND: lambda: self._append_text(page, web, action.text or ""),
            ActionKind.SCROLL: lambda: self._scroll(page, web, action.direction),
            ActionKind.SCROLL_TO: lambda: self._scroll_to(page, web),
            ActionKind.DRAG: lambda: self._drag(page, web, action),
            ActionKind.UPLOAD: lambda: self._upload(page, web, action.paths),
        }
        handler = handlers.get(kind)
        if handler is None:
            raise LayerError(NOT_SUPPORTED, f"{kind.value} is handled by a widget driver")
        return await handler()

    async def _frame_offset(self, page: Page, session: Session) -> tuple[float, float]:
        """Where an out-of-process frame sits in the page; input always goes to the page."""
        if session is page.session:
            return (0.0, 0.0)
        target_id = next(t for t, s in page.frames.items() if s is session)
        owner = await page.session.send("DOM.getFrameOwner", {"frameId": target_id})
        quads = await page.session.send(
            "DOM.getContentQuads", {"backendNodeId": owner["backendNodeId"]}
        )
        quad = quads["quads"][0]
        return (float(quad[0]), float(quad[1]))

    async def _box(self, session: Session, backend_id: int) -> tuple[float, float, float, float]:
        try:
            result = await session.send("DOM.getContentQuads", {"backendNodeId": backend_id})
        except CdpError as exc:
            raise LayerError(NOT_ACTIONABLE, f"the element has no box: {exc.detail}") from exc
        for quad in result["quads"]:
            xs, ys = quad[0::2], quad[1::2]
            box = (min(xs), min(ys), max(xs), max(ys))
            if box[2] - box[0] >= 1 and box[3] - box[1] >= 1:
                return box
        raise LayerError(NOT_ACTIONABLE, "the element has no visible box")

    async def _pointer_target(self, session: Session, web: WebHandle) -> int:
        """Elements that are visually hidden, such as custom checkboxes, click through a label."""
        try:
            await self._box(session, web.backend_id)
        except LayerError:
            resolved = await self._call_on(
                session, web.backend_id, LABEL_OF_JS, by_value=False
            )
            label_object = resolved["result"].get("objectId")
            if label_object is None:
                raise
            described = await session.send("DOM.describeNode", {"objectId": label_object})
            await session.send("Runtime.releaseObject", {"objectId": label_object})
            return int(described["node"]["backendNodeId"])
        return web.backend_id

    async def _stable_point(self, session: Session, backend_id: int) -> tuple[float, float]:
        await session.send("DOM.scrollIntoViewIfNeeded", {"backendNodeId": backend_id})
        previous = None
        for _ in range(_STABLE_ATTEMPTS):
            box = await self._box(session, backend_id)
            if box == previous:
                return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
            previous = box
            await asyncio.sleep(_STABLE_WAIT)
        raise LayerError(NOT_ACTIONABLE, "the element kept moving", hint="retry after it settles")

    async def _covering(
        self, session: Session, backend_id: int, x: float, y: float
    ) -> str | None:
        """The name of whatever sits on top of the element at (x, y), or None when nothing does."""
        result = await self._call_on(session, backend_id, HIT_JS, [{"value": x}, {"value": y}])
        verdict = result["result"].get("value") or {}
        return None if verdict.get("ok") else str(verdict.get("name", "unknown"))

    async def _aim(self, page: Page, web: WebHandle) -> tuple[float, float]:
        session = page.session_for(web.session_id)
        backend = await self._pointer_target(session, web)
        x, y = await self._stable_point(session, backend)
        cover = await self._covering(session, backend, x, y)
        if cover is not None:
            # Sticky headers and footers cover elements near the viewport edge.
            await self._call_on(session, backend, CENTER_JS)
            x, y = await self._stable_point(session, backend)
            cover = await self._covering(session, backend, x, y)
        if cover is not None:
            raise LayerError(
                NOT_ACTIONABLE,
                f"something else is on top of the element: {cover}",
                hint="close the overlay or scroll, then retry",
            )
        offset_x, offset_y = await self._frame_offset(page, session)
        return x + offset_x, y + offset_y

    async def _send_may_open_dialog(
        self, page: Page, method: str, params: JsonObject
    ) -> None:
        """Send an input event that may trigger a synchronous JS alert/confirm/prompt."""
        send_task = asyncio.create_task(
            page.session.send(method, params, timeout=_INPUT_TIMEOUT)
        )
        dlg_task = asyncio.create_task(page.dialog_event.wait())
        done, pending = await asyncio.wait(
            {send_task, dlg_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            if task is dlg_task:
                task.cancel()
            else:
                self._tasks.add(task)
                task.add_done_callback(self._finish_deferred_input)
        if send_task in done:
            await send_task

    def _finish_deferred_input(self, task: asyncio.Task[object]) -> None:
        self._tasks.discard(task)
        if not task.cancelled():
            task.exception()

    async def _click(self, page: Page, web: WebHandle, count: int, button: str) -> Delivery:
        x, y = await self._aim(page, web)
        send = page.session.send
        pointer = {"x": x, "y": y}
        page.dialog_event.clear()
        await send("Input.dispatchMouseEvent", {"type": "mouseMoved", **pointer},
                   timeout=_INPUT_TIMEOUT)
        for click in range(1, count + 1):
            for phase in ("mousePressed", "mouseReleased"):
                await self._send_may_open_dialog(
                    page,
                    "Input.dispatchMouseEvent",
                    {"type": phase, **pointer, "button": button, "clickCount": click},
                )
                if page.dialog_event.is_set():
                    return Delivery.DELIVERED
        return Delivery.DELIVERED

    async def _hover(self, page: Page, web: WebHandle) -> Delivery:
        x, y = await self._aim(page, web)
        await page.session.send(
            "Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y},
            timeout=_INPUT_TIMEOUT,
        )
        return Delivery.DELIVERED

    async def _focus(self, page: Page, web: WebHandle) -> Delivery:
        session = page.session_for(web.session_id)
        await session.send("DOM.focus", {"backendNodeId": web.backend_id})
        return Delivery.DELIVERED

    async def _set_text(self, page: Page, web: WebHandle, text: str) -> Delivery:
        session = page.session_for(web.session_id)
        await self._call_on(session, web.backend_id, SELECT_ALL_JS)
        if text:
            await session.send("Input.insertText", {"text": text}, timeout=_INPUT_TIMEOUT)
        else:
            await self._press_stroke(page, session, keymap.parse_chord("Backspace"))
        return Delivery.DELIVERED

    async def _append_text(self, page: Page, web: WebHandle, text: str) -> Delivery:
        session = page.session_for(web.session_id)
        await self._call_on(session, web.backend_id, CARET_END_JS)
        await session.send("Input.insertText", {"text": text}, timeout=_INPUT_TIMEOUT)
        return Delivery.DELIVERED

    async def _scroll(self, page: Page, web: WebHandle, direction: str) -> Delivery:
        session = page.session_for(web.session_id)
        vectors = {
            "up": (0, -_SCROLL_FRACTION), "down": (0, _SCROLL_FRACTION),
            "left": (-_SCROLL_FRACTION, 0), "right": (_SCROLL_FRACTION, 0),
        }
        dx, dy = vectors[direction]
        res = await self._call_on(
            session, web.backend_id, SCROLL_JS, [{"value": dx}, {"value": dy}]
        )
        info = res.get("result", {}).get("value")
        if isinstance(info, dict) and info.get("gone"):
            raise LayerError(
                STALE_REF, "the element left the page before it could be scrolled",
                hint="call observe and use a ref from it",
            )
        if isinstance(info, dict):
            pct = info.get("pct", 0)
            edge = " | at bottom" if info.get("atBottom") else ""
            page.tracker.note(f"scrolled {direction} ({pct}%{edge})")
        return Delivery.DELIVERED

    async def _scroll_to(self, page: Page, web: WebHandle) -> Delivery:
        session = page.session_for(web.session_id)
        await self._call_on(session, web.backend_id, CENTER_JS)
        return Delivery.DELIVERED

    async def _drag(self, page: Page, web: WebHandle, action: Action) -> Delivery:
        sx, sy = await self._aim(page, web)
        if action.target_handle is not None:
            target = _web(action.target_handle)
            tx, ty = await self._aim(page, target)
        elif action.offset is not None:
            tx, ty = sx + action.offset[0], sy + action.offset[1]
        else:
            raise LayerError(INVALID_ARGS, "drag needs a target ref or dx,dy offset")
        send = page.session.send
        await send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": sx, "y": sy},
                   timeout=_INPUT_TIMEOUT)
        await send("Input.dispatchMouseEvent",
                   {"type": "mousePressed", "x": sx, "y": sy, "button": "left", "clickCount": 1},
                   timeout=_INPUT_TIMEOUT)
        steps = 8
        for step in range(1, steps + 1):
            frac = step / steps
            mx = sx + (tx - sx) * frac
            my = sy + (ty - sy) * frac
            await send("Input.dispatchMouseEvent",
                       {"type": "mouseMoved", "x": mx, "y": my, "button": "left"},
                       timeout=_INPUT_TIMEOUT)
        await send("Input.dispatchMouseEvent",
                   {"type": "mouseReleased", "x": tx, "y": ty, "button": "left", "clickCount": 1},
                   timeout=_INPUT_TIMEOUT)
        return Delivery.DELIVERED

    async def _upload(self, page: Page, web: WebHandle, paths: tuple[str, ...]) -> Delivery:
        missing = [p for p in paths if not Path(p).is_file()]
        if missing:
            raise LayerError(INVALID_ARGS, f"no such file: {missing[0]}")
        session = page.session_for(web.session_id)
        files = [str(Path(p).resolve()) for p in paths]
        kind = await self._call_on(session, web.backend_id, IS_FILE_INPUT_JS)
        if kind["result"].get("value"):
            await session.send(
                "DOM.setFileInputFiles", {"files": files, "backendNodeId": web.backend_id}
            )
            return Delivery.DELIVERED
        # Real pages hide the file input behind a button; press it and fill the chooser it
        # opens. Choosers are intercepted, so no OS dialog ever appears.
        page.chooser = None
        page.chooser_event.clear()
        await self._click(page, web, 1, "left")
        try:
            await asyncio.wait_for(page.chooser_event.wait(), _CHOOSER_WAIT)
        except TimeoutError as exc:
            raise LayerError(
                NOT_ACTIONABLE, "pressing it opened no file chooser",
                delivery=Delivery.DELIVERED,
                hint="upload to the control that opens the file picker, or to the file input",
            ) from exc
        chooser: JsonObject = page.chooser or {}
        await session.send(
            "DOM.setFileInputFiles",
            {"files": files, "backendNodeId": int(chooser["backendNodeId"])},
        )
        return Delivery.DELIVERED

    async def key(self, surface: SurfaceId, keys: str) -> Delivery:
        page = self._page(surface)
        self._guard_no_dialog(page)
        page.invalidate()
        page.dialog_event.clear()
        for stroke in keymap.parse_keys(keys):
            await self._press_stroke(page, page.session, stroke)
            if page.dialog_event.is_set():
                return Delivery.DELIVERED
        return Delivery.DELIVERED

    async def _press_stroke(
        self, page: Page | None, session: Session, stroke: keymap.KeyStroke
    ) -> None:
        base: JsonObject = {
            "key": stroke.key, "code": stroke.code,
            "windowsVirtualKeyCode": stroke.virtual, "nativeVirtualKeyCode": stroke.virtual,
            "modifiers": stroke.modifiers,
        }
        down: JsonObject = {**base, "type": "keyDown" if stroke.text else "rawKeyDown"}
        if stroke.text:
            down["text"] = stroke.text
            down["unmodifiedText"] = stroke.text
        if stroke.commands:
            down["commands"] = list(stroke.commands)
        if page is not None and session is page.session:
            await self._send_may_open_dialog(page, "Input.dispatchKeyEvent", down)
            if page.dialog_event.is_set():
                return
            await self._send_may_open_dialog(
                page, "Input.dispatchKeyEvent", {**base, "type": "keyUp"}
            )
            return
        await session.send("Input.dispatchKeyEvent", down, timeout=_INPUT_TIMEOUT)
        await session.send(
            "Input.dispatchKeyEvent", {**base, "type": "keyUp"}, timeout=_INPUT_TIMEOUT
        )

    # Used by operator views

    async def preview(self, surface: SurfaceId, width: int) -> str:
        """The visible part of a tab as a base64 JPEG at most ``width`` pixels wide."""
        page = self._page(surface)
        metrics = await page.session.send("Page.getLayoutMetrics", timeout=_PREVIEW_TIMEOUT)
        view = metrics["cssVisualViewport"]
        scale = min(1.0, width / max(1.0, float(view["clientWidth"])))
        shot = await page.session.send("Page.captureScreenshot", {
            "format": "jpeg", "quality": 70, "fromSurface": True,
            "clip": {
                "x": view["pageX"], "y": view["pageY"], "width": view["clientWidth"],
                "height": view["clientHeight"], "scale": scale,
            },
        }, timeout=_PREVIEW_TIMEOUT)
        return str(shot["data"])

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
        web = _web(handle)
        session = page.session_for(web.session_id)
        encoded = [{"value": a} for a in (args or [])]
        try:
            result = await self._call_on(session, web.backend_id, function, encoded)
        except CdpError as exc:
            if any(word in exc.detail.lower() for word in _GONE_MESSAGES):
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
        web = _web(handle)
        session = page.session_for(web.session_id)
        for character in text:
            if character.isascii() and character.isprintable():
                stroke = keymap.parse_chord(character if character != " " else "space")
                await self._press_stroke(None, session, stroke)
            else:
                await session.send("Input.insertText", {"text": character})

    async def insert_text(self, surface: SurfaceId, handle: Handle, text: str) -> None:
        page = self._page(surface)
        if hasattr(page, "invalidate"):
            page.invalidate()
        web = _web(handle)
        session = page.session_for(web.session_id)
        await session.send("Input.insertText", {"text": text}, timeout=_INPUT_TIMEOUT)

    async def document_of(self, surface: SurfaceId, handle: Handle) -> WebHandle:
        """The document an element belongs to, which outlives the element itself."""
        web = _web(handle)
        session = self._page(surface).session_for(web.session_id)
        document = await session.send("DOM.getDocument", {"depth": 0})
        return WebHandle(web.session_id, int(document["root"]["backendNodeId"]))

    async def file_inputs(self, surface: SurfaceId) -> list[WebHandle]:
        """Every file input, hidden ones included: they rarely appear in the accessibility tree."""
        page = self._page(surface)
        found: list[WebHandle] = []
        for session in (page.session, *page.frames.values()):
            document = await session.send("DOM.getDocument", {"depth": -1, "pierce": True})
            stack = [document["root"]]
            while stack:
                node = stack.pop()
                attributes = node.get("attributes", [])
                pairs = dict(zip(attributes[0::2], attributes[1::2], strict=True))
                if node.get("nodeName") == "INPUT" and pairs.get("type", "").lower() == "file":
                    found.append(WebHandle(session.session_id, int(node["backendNodeId"])))
                stack.extend(reversed(node.get("children", [])))
                stack.extend(node.get("shadowRoots", []))
                if "contentDocument" in node:
                    stack.append(node["contentDocument"])
        return found


def _as_url(target: str) -> str:
    return target if "://" in target or target.startswith(("about:", "data:")) else (
        f"https://{target}"
    )


def _web(handle: Handle) -> WebHandle:
    if not isinstance(handle, WebHandle):
        raise LayerError(INVALID_ARGS, "that element does not belong to the web backend")
    return handle


def _find_handle(root: RawNode, handle: WebHandle) -> RawNode | None:
    stack = [root]
    while stack:
        node = stack.pop()
        if node.handle == handle:
            return node
        stack.extend(node.children)
    return None


async def _done() -> None:
    return None


async def _ignore(work: Awaitable[JsonObject]) -> None:
    await work
