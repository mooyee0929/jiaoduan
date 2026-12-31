"""Looking without acting: a surface's elements, its text, a fetched page, a waited-for state."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from jiaoduan.core import prune, render
from jiaoduan.core.errors import (
    INVALID_ARGS,
    NO_ACCESSIBLE_TREE,
    NOT_ACTIONABLE,
    NOT_SUPPORTED,
    LayerError,
)
from jiaoduan.core.expect import Scene, check
from jiaoduan.core.model import Action, ActionKind, BrowserBackend, Settle
from jiaoduan.core.rules import where_of
from jiaoduan.reading.direct.read import read as direct_read_url
from jiaoduan.reading.extract.render import format_extraction
from jiaoduan.reading.pdf.run import convert_pdf

if TYPE_CHECKING:
    from jiaoduan.engine.facade import Engine

WAIT_POLL = 0.2
MAX_WAIT = 60.0


async def observe(
    engine: Engine,
    agent: str,
    surface: str | None,
    root: str | None,
    mode: str,
    query: str | None,
    role: str | None,
    max_nodes: int,
    scroll: bool,
    scroll_pages: int,
) -> str:
    chosen = engine.surfaces.choose(agent, surface)
    backend = engine.backend_for(chosen)
    async with engine.surfaces.lock(chosen):
        nodes, _ = await engine.read_surface(agent, chosen)
        info = await backend.describe(chosen)
        if query and scroll:
            lines, total = prune.search_text(nodes, query, role)
            for _ in range(max(0, scroll_pages)):
                if total > 0:
                    break
                scroll_target = next((n for n in nodes if n.handle is not None), None)
                if scroll_target is None or scroll_target.handle is None:
                    break
                await backend.perform(
                    chosen, scroll_target.handle, Action(ActionKind.SCROLL, direction="down")
                )
                nodes, _ = await engine.read_surface(agent, chosen)
                lines, total = prune.search_text(nodes, query, role)
        human = await engine.human_check(chosen)
    if not nodes:
        raise LayerError(
            NO_ACCESSIBLE_TREE, f"{chosen} exposes no accessible elements",
            hint=human.line() if human
            else "canvas-drawn or empty UI cannot be driven through this layer",
        )
    header = f'{chosen} {render.quote(info.title, 80)} {info.location[:160]}'
    note = f"\n{human.line()}" if human else ""
    if query:
        lines, total = prune.search_text(nodes, query, role)
        limit = prune.SEARCH_LIMIT
        shown = f"{limit} of {total} matches" if total > limit else f"{total} matches"
        found = engine.mask("\n".join([f"{header} | {shown}{note}", *lines]))
        return engine.received(agent, info, found)
    scoped = prune.subtree(nodes, engine.state(agent).refs.lookup(root).ref) if root else nodes
    try:
        wanted = prune.Mode(mode)
    except ValueError as exc:
        raise LayerError(INVALID_ARGS, f"unknown mode {mode!r}") from exc
    shown_nodes, used, cut = prune.select(scoped, wanted, max_nodes)
    refs = sum(1 for n in scoped if n.ref)
    summary = f"{header} | {len(scoped)} elements, {refs} refs, {used.value}"
    if cut:
        summary += f" | INCOMPLETE: first {max_nodes}, narrow with root= or query="
    return engine.received(
        agent, info, engine.mask(f"{summary}{note}\n{render.nodes_text(shown_nodes)}")
    )


async def read(
    engine: Engine, agent: str, ref: str | None, surface: str | None, max_chars: int, mode: str
) -> str:
    if ref is not None:
        chosen = engine.state(agent).refs.lookup(ref).surface
        engine.claims.acquire(agent, chosen)
    else:
        chosen = engine.surfaces.choose(agent, surface)
    if mode != "text":
        if ref is not None:
            raise LayerError(INVALID_ARGS, "structured read modes apply to the whole surface")
        backend = engine.backend_for(chosen)
        if not isinstance(backend, BrowserBackend):
            raise LayerError(NOT_SUPPORTED, f"{chosen} only supports mode='text'")
        async with engine.surfaces.lock(chosen):
            raw = await backend.extract_raw(chosen)
            info = await backend.describe(chosen)
        extracted = format_extraction(raw, mode, max_chars=max_chars, via="chrome")
        return engine.received(agent, info, engine.mask(extracted))
    async with engine.surfaces.lock(chosen):
        nodes, _ = await engine.read_surface(agent, chosen)
        info = await engine.backend_for(chosen).describe(chosen)
    if ref is not None:
        nodes = prune.subtree(nodes, engine.state(agent).refs.lookup(ref).ref)
    return engine.received(agent, info, engine.mask(prune.text_of(nodes, max_chars)))


async def fetch(
    engine: Engine, agent: str, url: str, *, mode: str, fast: bool, max_chars: int
) -> str:
    if fast:
        direct = await asyncio.to_thread(direct_read_url, url)
        if direct.pdf is not None:
            import tempfile

            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tmp:
                tmp.write(direct.pdf)
                tmp.flush()
                raw_pdf = await convert_pdf(Path(tmp.name))
            raw_pdf["url"] = direct.url
            return _fetched(engine, agent, direct.url, engine.mask(
                format_extraction(raw_pdf, mode, max_chars=max_chars, via="pdf")
            ))
        if direct.raw is not None:
            return _fetched(engine, agent, direct.url, engine.mask(
                format_extraction(direct.raw, mode, max_chars=max_chars, via="http")
            ))
        if direct.error and not direct.needs_browser:
            raise LayerError(NOT_ACTIONABLE, f"could not fetch {url}: {direct.error}")
    backend = await engine.surfaces.ensure_started("web")
    if not isinstance(backend, BrowserBackend):
        raise LayerError(NOT_SUPPORTED, "fetch fallback requires web backend")
    surface = await backend.open(url)
    engine.claims.acquire(agent, surface.id)
    engine.state(agent).current = surface.id
    async with engine.surfaces.lock(surface.id):
        raw = await backend.extract_raw(surface.id)
        info = await backend.describe(surface.id)
    return _fetched(engine, agent, info.location, engine.mask(
        format_extraction(raw, mode, max_chars=max_chars, via="chrome")
    ))


def _fetched(engine: Engine, agent: str, url: str, text: str) -> str:
    engine.provenance.saw(agent, where_of("web", url), text)
    return text


async def wait_result(
    engine: Engine,
    agent: str,
    expect: Mapping[str, object],
    surface: str | None,
    timeout: float,
) -> tuple[bool, str]:
    chosen = engine.surfaces.choose(agent, surface)
    backend = engine.backend_for(chosen)
    limit = min(max(timeout, 0.0), MAX_WAIT)
    started = time.monotonic()
    if "stable_ms" in expect and len(expect) == 1:
        quiet_ms = int(str(expect["stable_ms"]))
        if isinstance(backend, BrowserBackend):
            ok = await backend.wait_stable(chosen, quiet_ms, limit)
            ms = int((time.monotonic() - started) * 1000)
            outcome = "met" if ok else "NOT met"
            detail = f"quiet for {quiet_ms}ms" if ok else "page still changing"
            return ok, f"wait stable_ms: {outcome} after {ms}ms ({detail})"
    settle = Settle(True, 0)
    while True:
        async with engine.surfaces.lock(chosen):
            if isinstance(backend, BrowserBackend):
                settle = Settle(True, 0, downloads=backend.downloads(chosen))
            nodes, _ = await engine.read_surface(agent, chosen)
            info = await backend.describe(chosen)
            human = await engine.human_check(chosen) if "human_check" in expect else None
        result = check(Scene(nodes, info.location, settle, None, human), expect)
        elapsed = time.monotonic() - started
        if result.ok or elapsed >= limit:
            outcome = "met" if result.ok else "NOT met"
            ms = int(elapsed * 1000)
            return result.ok, engine.received(agent, info, engine.mask(
                f"wait {result.kind}: {outcome} after {ms}ms ({result.detail})"
            ))
        await asyncio.sleep(WAIT_POLL)
