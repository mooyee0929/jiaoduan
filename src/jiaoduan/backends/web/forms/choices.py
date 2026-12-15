"""Drivers for widgets chosen by pressing: checkboxes and switches, radios, button groups."""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from jiaoduan.backends.web.forms.common import _call
from jiaoduan.core.model import Action, ActionKind, Evidence, Node, Role, State
from jiaoduan.forms.fill import toggle_word
from jiaoduan.forms.schema import (
    DriverContext,
    Field,
    FieldKind,
    Member,
    Probe,
    WriteOutcome,
    WriteStatus,
    match_option,
)

TOGGLE_READ_JS = """function () {
  if (typeof this.checked === 'boolean' && this.tagName === 'INPUT') return this.checked;
  return this.getAttribute('aria-checked') === 'true';
}"""

MEMBER_READ_JS = """function () {
  const on = (name) => this.getAttribute(name) === 'true';
  return {
    aria: this.hasAttribute('aria-pressed') || this.hasAttribute('aria-checked')
      || this.hasAttribute('aria-selected'),
    selected: on('aria-pressed') || on('aria-checked') || on('aria-selected')
      || this.getAttribute('data-state') === 'on'
      || this.getAttribute('data-state') === 'checked',
    className: String(this.className || ''),
  };
}"""


class ToggleDriver:
    name: ClassVar[str] = "toggle"
    kind: ClassVar[FieldKind] = FieldKind.TOGGLE

    def match(self, node: Node, probe: Probe) -> int:
        return 10 if node.role in {Role.CHECKBOX, Role.SWITCH} else 0

    async def options(self, ctx: DriverContext, field: Field) -> tuple[str, ...]:
        return ()

    async def read(self, ctx: DriverContext, field: Field) -> str:
        return "on" if await _call(ctx, field.handle, TOGGLE_READ_JS) else "off"

    async def write(self, ctx: DriverContext, field: Field, value: str) -> WriteOutcome:
        wanted = toggle_word(value)
        if await self.read(ctx, field) == wanted:
            return WriteOutcome(WriteStatus.UNCHANGED, wanted, Evidence.DRIVER)
        await ctx.act(field.handle, Action(ActionKind.PRESS))
        got = await self.read(ctx, field)
        if got == wanted:
            return WriteOutcome(WriteStatus.OK, got, Evidence.DRIVER)
        return WriteOutcome(WriteStatus.MISMATCH, got)


def marked_member(labels: Sequence[str], class_names: Sequence[str]) -> str | None:
    """The one member carrying class tokens the others lack, e.g. "opt selected" among "opt".

    None when every member looks the same, or when several carry their own extra tokens
    ("opt on" next to "opt off"), since the style alone cannot say which means chosen.
    """
    tokens = [frozenset(name.split()) for name in class_names]
    if len(tokens) < 2:
        return None
    shared = frozenset.intersection(*tokens)
    extra = [label for label, own in zip(labels, tokens, strict=True) if own - shared]
    return extra[0] if len(extra) == 1 else None


def _member(node: Node) -> Member:
    return Member(node.name, node.handle, bool({State.CHECKED, State.PRESSED} & node.states))


async def _fresh_members(ctx: DriverContext, field: Field) -> tuple[Member, ...]:
    """The group's own members as they are now.

    The same elements when they still exist. Otherwise choosing one re-rendered the rest,
    and they are found again by label, but only within this field's question: another
    question may offer the very same option text.
    """
    role = Role.RADIO if field.kind is FieldKind.RADIO else Role.BUTTON
    nodes = [n for n in await ctx.nodes() if n.role is role and n.handle is not None]
    by_handle = {n.handle: n for n in nodes}
    own = [by_handle.get(m.handle) for m in field.members]
    if all(node is not None for node in own):
        return tuple(_member(node) for node in own if node is not None)
    labels = {m.label for m in field.members}
    found = [n for n in nodes if n.name in labels and n.locator.scope == field.locator.scope]
    if field.group:
        found = [
            n for n in found
            if (await ctx.support.probe(ctx.surface, n)).question == field.group
        ]
    return tuple(_member(n) for n in found) or field.members


def _choose(field: Field, value: str) -> tuple[Member | None, tuple[str, ...]]:
    chosen, candidates = match_option([m.label for m in field.members], value)
    member = next((m for m in field.members if m.label == chosen), None)
    return member, candidates


class RadioDriver:
    name: ClassVar[str] = "radio"
    kind: ClassVar[FieldKind] = FieldKind.RADIO

    def match(self, node: Node, probe: Probe) -> int:
        return 10 if node.role is Role.RADIO else 0

    async def options(self, ctx: DriverContext, field: Field) -> tuple[str, ...]:
        return tuple(m.label for m in field.members)

    async def read(self, ctx: DriverContext, field: Field) -> str:
        members = await _fresh_members(ctx, field)
        return next((m.label for m in members if m.checked), "")

    async def write(self, ctx: DriverContext, field: Field, value: str) -> WriteOutcome:
        member, candidates = _choose(field, value)
        if member is None:
            status = WriteStatus.AMBIGUOUS if candidates else WriteStatus.NOT_FOUND
            return WriteOutcome(status, await self.read(ctx, field), candidates=candidates)
        if await self.read(ctx, field) == member.label:
            return WriteOutcome(WriteStatus.UNCHANGED, member.label, Evidence.TREE)
        await ctx.act(member.handle, Action(ActionKind.PRESS))
        got = await self.read(ctx, field)
        if got == member.label:
            return WriteOutcome(WriteStatus.OK, got, Evidence.TREE)
        return WriteOutcome(WriteStatus.MISMATCH, got)


class ButtonGroupDriver:
    name: ClassVar[str] = "buttons"
    kind: ClassVar[FieldKind] = FieldKind.BUTTONS

    def match(self, node: Node, probe: Probe) -> int:
        return 0

    async def options(self, ctx: DriverContext, field: Field) -> tuple[str, ...]:
        return tuple(m.label for m in field.members)

    async def _selection(self, ctx: DriverContext, field: Field) -> tuple[str, Evidence]:
        """Which member looks chosen: ARIA state first, then the one styled differently."""
        members = await _fresh_members(ctx, field)
        facts = [await _call(ctx, m.handle, MEMBER_READ_JS) for m in members]
        if any(f["aria"] or f["selected"] for f in facts):
            pressed = [m.label for m, f in zip(members, facts, strict=True) if f["selected"]]
            return (pressed[0] if pressed else ""), Evidence.DRIVER
        styled = marked_member([m.label for m in members], [str(f["className"]) for f in facts])
        return (styled, Evidence.TREE) if styled is not None else ("", Evidence.NONE)

    async def read(self, ctx: DriverContext, field: Field) -> str:
        return (await self._selection(ctx, field))[0]

    async def write(self, ctx: DriverContext, field: Field, value: str) -> WriteOutcome:
        member, candidates = _choose(field, value)
        if member is None:
            status = WriteStatus.AMBIGUOUS if candidates else WriteStatus.NOT_FOUND
            return WriteOutcome(status, candidates=candidates)
        current, evidence = await self._selection(ctx, field)
        if current == member.label:  # pressing a chosen button again would deselect it
            return WriteOutcome(WriteStatus.UNCHANGED, current, evidence)
        await ctx.act(member.handle, Action(ActionKind.PRESS))
        got, evidence = await self._selection(ctx, field)
        if got == member.label:
            return WriteOutcome(WriteStatus.OK, got, evidence)
        if evidence is Evidence.NONE:
            return WriteOutcome(
                WriteStatus.OK, member.label, Evidence.NONE,
                note="pressed, but this group shows no state that can be read back",
            )
        return WriteOutcome(WriteStatus.MISMATCH, got)
