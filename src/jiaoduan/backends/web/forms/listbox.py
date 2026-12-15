"""Popup option lists: waiting for options, scrolling virtual lists, the listbox driver."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import ClassVar

from jiaoduan.backends.web.forms.common import _call
from jiaoduan.core.errors import STALE_REF, LayerError
from jiaoduan.core.model import Action, ActionKind, Evidence, Handle, Node, Role, State
from jiaoduan.forms.schema import (
    DriverContext,
    Field,
    FieldKind,
    Probe,
    WriteOutcome,
    WriteStatus,
    match_option,
    normal,
    same_value,
)

_OPTION_WAIT = 3.0
_OPTION_POLL = 0.1
_SCROLL_PAGES = 25
_SCROLL_RETRIES = 3

POPUP_READ_JS = """function () {
  return (this.innerText || this.value || '').replace(/\\s+/g, ' ').trim();
}"""


def _visible_options(nodes: Sequence[Node]) -> list[Node]:
    return [
        n for n in nodes
        if n.role in {Role.OPTION, Role.MENUITEM} and n.name and n.handle is not None
        and State.DISABLED not in n.states
    ]


async def _scroll_past(ctx: DriverContext, options: list[Node]) -> bool:
    """Scroll the list from its last shown option; False when there is nothing to scroll.

    Virtual lists may rebuild their rows more than once per scroll, so the last option can
    be replaced between reading it and scrolling from it; a fresh read gets the new row.
    """
    for _ in range(_SCROLL_RETRIES):
        last = options[-1] if options else None
        if last is None or last.handle is None:
            return False
        try:
            await ctx.act(last.handle, Action(ActionKind.SCROLL), budget=0.4)
            return True
        except LayerError as exc:
            if exc.code != STALE_REF:
                raise
        options = _visible_options(await ctx.nodes())
    return False


async def _wait_for_options(ctx: DriverContext, known: set[Handle]) -> list[Node]:
    """Options that appeared since ``known`` was taken: older ones belong to other widgets.

    Waits until the list stops changing: remote suggestions often arrive in stages, first
    from an earlier query or a cache, then for what was typed.
    """
    deadline = asyncio.get_running_loop().time() + _OPTION_WAIT
    previous: tuple[str, ...] | None = None
    while True:
        fresh = [n for n in _visible_options(await ctx.nodes()) if n.handle not in known]
        names = tuple(n.name for n in fresh)
        if fresh and names == previous:
            return fresh
        if asyncio.get_running_loop().time() >= deadline:
            return fresh
        previous = names if fresh else None
        await asyncio.sleep(_OPTION_POLL)


class ListboxPopupDriver:
    """A button that opens a list, with virtual scrolling when the list is long."""

    name: ClassVar[str] = "listbox"
    kind: ClassVar[FieldKind] = FieldKind.LISTBOX

    def match(self, node: Node, probe: Probe) -> int:
        if probe.tag in {"INPUT", "SELECT", "TEXTAREA"}:
            return 0
        popup = probe.popup in {"listbox", "menu", "true"} or State.HASPOPUP in node.states
        return 7 if popup and node.role in {Role.BUTTON, Role.COMBOBOX} else 0

    async def options(self, ctx: DriverContext, field: Field) -> tuple[str, ...]:
        return ()

    async def read(self, ctx: DriverContext, field: Field) -> str:
        text = str(await _call(ctx, field.handle, POPUP_READ_JS))
        placeholder = text.casefold().startswith(("select", "choose", "please select", "--"))
        return "" if placeholder else text

    async def _find(
        self, ctx: DriverContext, value: str, first: list[Node]
    ) -> tuple[Node | None, tuple[str, ...]]:
        options = first
        seen: set[str] = set()
        for _ in range(_SCROLL_PAGES):
            seen.update(n.name for n in options)
            chosen, candidates = match_option([n.name for n in options], value)
            if chosen is not None:
                return next(n for n in options if n.name == chosen), ()
            if candidates:
                return None, candidates
            if not await _scroll_past(ctx, options):
                break
            options = _visible_options(await ctx.nodes())
            if not options or {n.name for n in options} <= seen:
                break
        return None, ()

    async def write(self, ctx: DriverContext, field: Field, value: str) -> WriteOutcome:
        current = await self.read(ctx, field)
        if same_value(current, value):
            return WriteOutcome(WriteStatus.UNCHANGED, current, Evidence.DRIVER)
        known = {n.handle for n in _visible_options(await ctx.nodes())}
        await ctx.act(field.handle, Action(ActionKind.PRESS), budget=0.8)
        options = await _wait_for_options(ctx, known)
        if not options:
            await ctx.key("Escape", budget=0.3)
            return WriteOutcome(WriteStatus.NOT_FOUND, current, note="the list did not open")
        option, candidates = await self._find(ctx, value, options)
        if option is None or option.handle is None:
            await ctx.key("Escape", budget=0.3)
            status = WriteStatus.AMBIGUOUS if candidates else WriteStatus.NOT_FOUND
            return WriteOutcome(status, current, candidates=candidates)
        await ctx.act(option.handle, Action(ActionKind.PRESS))
        got = await self.read(ctx, field)
        if normal(option.name).casefold() in normal(got).casefold():
            return WriteOutcome(WriteStatus.OK, got, Evidence.DRIVER)
        return WriteOutcome(WriteStatus.MISMATCH, got, note=f'clicked "{option.name}"')
