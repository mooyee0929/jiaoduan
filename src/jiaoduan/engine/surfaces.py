"""Which backend runs a surface, which surface each agent works on, and moving between them."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from jiaoduan.core import prune, render
from jiaoduan.core.claims import Claims
from jiaoduan.core.errors import (
    BACKEND_UNAVAILABLE,
    INVALID_ARGS,
    NO_SURFACE,
    NOT_SUPPORTED,
    LayerError,
)
from jiaoduan.core.model import Backend, BrowserBackend, Frame, Node, Settle, SurfaceId
from jiaoduan.core.refs import RefTable, SyncReport
from jiaoduan.forms.fill import FormIds

if TYPE_CHECKING:
    from jiaoduan.engine.facade import Engine

_URL_LIKE = re.compile(r"^[a-z][a-z0-9+.-]*:|^[\w-]+(\.[\w-]+)+(/|$)", re.IGNORECASE)


@dataclass
class AgentState:
    refs: RefTable = field(default_factory=RefTable)
    views: dict[SurfaceId, list[Node]] = field(default_factory=dict)
    forms: dict[SurfaceId, FormIds] = field(default_factory=dict)
    # Where each surface's last picture from look sat on screen; pointer input maps through it.
    frames: dict[SurfaceId, Frame] = field(default_factory=dict)
    current: SurfaceId | None = None


class Surfaces:
    """The backends, each agent's refs and current surface, and one lock per surface."""

    def __init__(self, backends: Mapping[str, Backend], claims: Claims) -> None:
        self._backends = dict(backends)
        self._claims = claims
        self._agents: dict[str, AgentState] = {}
        self._locks: dict[SurfaceId, asyncio.Lock] = {}
        self._started: set[str] = set()
        self._start_lock = asyncio.Lock()

    async def ensure_started(self, key: str) -> Backend:
        """Backends start on first use, so an unused browser is never launched."""
        backend = self._backends.get(key)
        if backend is None:
            raise LayerError(
                BACKEND_UNAVAILABLE, f"no {key} backend here",
                hint="the person turns it on with `jiaoduan settings own-chrome on`, for the "
                "next daemon start" if key == "chrome"
                else "the macOS backend needs the `mac` extra on macOS",
            )
        if key in self._started:  # do not wait here while another backend starts
            return backend
        async with self._start_lock:
            if key not in self._started:
                await backend.start()
                self._started.add(key)
        return backend

    async def stop(self) -> None:
        for key in tuple(self._started):
            await self._backends[key].stop()
        self._started.clear()

    def configured(self, key: str) -> Backend | None:
        return self._backends.get(key)

    def running(self) -> list[tuple[str, Backend]]:
        return [(key, self._backends[key]) for key in tuple(self._started)]

    def backend_for(self, surface: SurfaceId) -> Backend:
        kind = surface.split(":", 1)[0]
        backend = self._backends.get(kind)
        if backend is None:
            raise LayerError(BACKEND_UNAVAILABLE, f"no {kind} backend is running")
        return backend

    def state(self, agent: str) -> AgentState:
        return self._agents.setdefault(agent, AgentState())

    def lock(self, surface: SurfaceId) -> asyncio.Lock:
        return self._locks.setdefault(surface, asyncio.Lock())

    def choose(self, agent: str, surface: str | None) -> SurfaceId:
        if surface:
            chosen = SurfaceId(surface)
        else:
            state = self.state(agent)
            if state.current is None:
                raise LayerError(
                    NO_SURFACE, "no surface yet", hint="call open(target) or surfaces()"
                )
            chosen = state.current
        self._claims.acquire(agent, chosen)
        self.state(agent).current = chosen
        return chosen

    def claim_opened(self, agent: str, settle: Settle) -> None:
        for opened in settle.opened_surfaces:
            if self._claims.owner(opened.id) is None:
                self._claims.acquire(agent, opened.id)

    async def read(self, agent: str, surface: SurfaceId) -> tuple[list[Node], SyncReport]:
        backend = self.backend_for(surface)
        nodes = prune.flatten(await backend.read_tree(surface))
        state = self.state(agent)
        report = state.refs.sync(surface, nodes)
        state.views[surface] = nodes
        return nodes, report

    async def listing(self, agent: str) -> str:
        lines: list[str] = []
        for _, backend in self.running():
            for surface in await backend.surfaces():
                owner = self._claims.owner(surface.id)
                tag = "" if owner is None else (" (yours)" if owner == agent else f" ({owner})")
                title = render.quote(surface.title, 60)
                lines.append(f"{surface.id}{tag} {title} {surface.location[:120]}")
        return "\n".join(lines) or "no surfaces open"


async def open_target(
    engine: Engine, agent: str, target: str, kind: str | None, context: str | None
) -> str:
    backend = await engine.surfaces.ensure_started(kind or _backend_kind(target))
    if isinstance(backend, BrowserBackend) and context is not None:
        surface = await backend.open_context(target, context=context)
    else:
        surface = await backend.open(target)
    engine.claims.acquire(agent, surface.id)
    engine.state(agent).current = surface.id
    return await engine.observe(agent, surface.id)


async def nav(engine: Engine, agent: str, action: str, url: str | None, surface: str | None) -> str:
    chosen = engine.surfaces.choose(agent, surface)
    backend = engine.backend_for(chosen)
    async with engine.surfaces.lock(chosen):
        if action == "goto":
            if not url:
                raise LayerError(INVALID_ARGS, "nav goto needs url=")
            await backend.navigate(chosen, url)
        elif isinstance(backend, BrowserBackend):
            await backend.history(chosen, action)
        else:
            raise LayerError(NOT_SUPPORTED, f"{chosen} does not support nav {action}")
    return await engine.observe(agent, chosen)


async def dialog(
    engine: Engine, agent: str, accept: bool, text: str | None, surface: str | None
) -> str:
    chosen = engine.surfaces.choose(agent, surface)
    backend = engine.backend_for(chosen)
    if not isinstance(backend, BrowserBackend):
        raise LayerError(NOT_SUPPORTED, f"{chosen} has no JS dialogs")
    async with engine.surfaces.lock(chosen):
        dlg = await backend.respond_dialog(chosen, accept, text)
        info = await backend.describe(chosen)
    verdict = "accepted" if accept else "dismissed"
    answered = engine.mask(f"dialog {dlg.kind} {verdict}: {render.quote(dlg.message, 120)}")
    return engine.received(agent, info, answered)


def downloads(engine: Engine, agent: str, surface: str | None) -> str:
    chosen = engine.surfaces.choose(agent, surface)
    backend = engine.backend_for(chosen)
    if not isinstance(backend, BrowserBackend):
        return "no downloads"
    items = backend.downloads(chosen)
    if not items:
        return "no downloads"
    return "\n".join(
        f"{d.state} {render.quote(d.filename, 60)} {d.received_bytes}B -> {d.path}"
        for d in items
    )


async def release(engine: Engine, agent: str, surface: str | None, close: bool) -> str:
    chosen = engine.surfaces.choose(agent, surface)
    state = engine.state(agent)
    state.refs.forget_surface(chosen)
    state.views.pop(chosen, None)
    engine.provenance.released(agent, chosen)
    if state.current == chosen:
        state.current = None
    engine.claims.release(agent, chosen)
    if close:
        await engine.backend_for(chosen).close_surface(chosen)
        engine.claims.forget(chosen)
    return f"released {chosen}"


def _backend_kind(target: str) -> str:
    """URLs and bare domains open in the browser; app names and ``pid:N`` are native apps."""
    if target.startswith("pid:"):
        return "mac"
    return "web" if _URL_LIKE.match(target) else "mac"
