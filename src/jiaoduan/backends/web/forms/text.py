"""Drivers for inputs that hold text or a native value: text, number, rich text, date, range."""

from __future__ import annotations

import asyncio
from typing import ClassVar

from jiaoduan.backends.web.forms.common import TEXT_READ_JS, _call, _web
from jiaoduan.core.model import Action, ActionKind, Evidence, Node, Role
from jiaoduan.forms.schema import (
    DriverContext,
    Field,
    FieldKind,
    Probe,
    WriteOutcome,
    WriteStatus,
    normal,
    same_text,
)

_COMMIT_WAIT = 1.2
_COMMIT_POLL = 0.1

VALUE_SET_JS = """function (value) {
  const owner = this instanceof HTMLTextAreaElement ? HTMLTextAreaElement : HTMLInputElement;
  const desc = Object.getOwnPropertyDescriptor(owner.prototype, 'value');
  if (desc && desc.set) desc.set.call(this, value);
  else this.value = value;
  this.dispatchEvent(new Event('input', {bubbles: true}));
  this.dispatchEvent(new Event('change', {bubbles: true}));
  return String(this.value || '');
}"""


def _ok(got: str, wanted: str, evidence: Evidence) -> WriteOutcome:
    note = ""
    if normal(got).casefold() != normal(wanted).casefold():
        note = "the field reformatted the value"
    return WriteOutcome(WriteStatus.OK, got, evidence, note=note)


class TextDriver:
    name: ClassVar[str] = "text"
    kind: ClassVar[FieldKind] = FieldKind.TEXT

    def match(self, node: Node, probe: Probe) -> int:
        if node.role not in {Role.TEXTBOX, Role.SEARCHBOX}:
            return 0
        return 5 if not probe.autocomplete else 1

    async def options(self, ctx: DriverContext, field: Field) -> tuple[str, ...]:
        return ()

    async def _facts(self, ctx: DriverContext, field: Field) -> tuple[str, str | None]:
        facts = await _call(ctx, field.handle, TEXT_READ_JS)
        framework = facts.get("framework")
        return str(facts.get("dom") or ""), None if framework is None else str(framework)

    async def read(self, ctx: DriverContext, field: Field) -> str:
        return (await self._facts(ctx, field))[0]

    def _grade(
        self, field: Field, dom: str, framework: str | None, wanted: str
    ) -> WriteOutcome | None:
        """Tree evidence from the DOM; driver evidence when the framework's state agrees."""
        if not same_text(dom, wanted, field.input_type):
            return None
        if framework is None:
            return _ok(dom, wanted, Evidence.TREE)
        if same_text(framework, wanted, field.input_type):
            return _ok(dom, wanted, Evidence.DRIVER)
        return None

    async def _settled(
        self, ctx: DriverContext, field: Field, wanted: str
    ) -> tuple[str, str | None, WriteOutcome | None]:
        """Read back, waiting while only the framework is behind the DOM.

        Many forms commit their state on a later tick, after a debounce or a re-render; a
        read straight after typing would call a value the page is about to take a mismatch.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _COMMIT_WAIT
        while True:
            dom, framework = await self._facts(ctx, field)
            graded = self._grade(field, dom, framework, wanted)
            behind = graded is None and same_text(dom, wanted, field.input_type)
            if not behind or loop.time() >= deadline:
                return dom, framework, graded
            await asyncio.sleep(_COMMIT_POLL)

    async def write(self, ctx: DriverContext, field: Field, value: str) -> WriteOutcome:
        dom, framework = await self._facts(ctx, field)
        graded = self._grade(field, dom, framework, value)
        if graded is not None:
            return WriteOutcome(WriteStatus.UNCHANGED, dom, graded.evidence)
        await ctx.act(field.handle, Action(ActionKind.SET, text=value))
        dom, framework, graded = await self._settled(ctx, field, value)
        if graded is not None:
            return graded
        # Some fields only accept real key events.
        await ctx.act(field.handle, Action(ActionKind.SET, text=""))
        await _web(ctx).type_keys(ctx.surface, field.handle, value)
        dom, framework, graded = await self._settled(ctx, field, value)
        if graded is not None:
            return WriteOutcome(graded.status, dom, graded.evidence, note="needed key events")
        note = f'the framework holds "{framework}"' if framework is not None else ""
        return WriteOutcome(WriteStatus.MISMATCH, dom, note=note)


class NumberDriver:
    """A number input, which the tree calls a spinbutton; it takes typed text like a box."""

    name: ClassVar[str] = "number"
    kind: ClassVar[FieldKind] = FieldKind.NUMBER

    def __init__(self) -> None:
        self._text = TextDriver()

    def match(self, node: Node, probe: Probe) -> int:
        return 10 if node.role is Role.SPINBUTTON and probe.tag == "INPUT" else 0

    async def options(self, ctx: DriverContext, field: Field) -> tuple[str, ...]:
        return ()

    async def read(self, ctx: DriverContext, field: Field) -> str:
        return await self._text.read(ctx, field)

    async def write(self, ctx: DriverContext, field: Field, value: str) -> WriteOutcome:
        return await self._text.write(ctx, field, value)


class RichtextDriver:
    name: ClassVar[str] = "richtext"
    kind: ClassVar[FieldKind] = FieldKind.RICHTEXT

    def match(self, node: Node, probe: Probe) -> int:
        return 8 if probe.input_type == "richtext" else 0

    async def options(self, ctx: DriverContext, field: Field) -> tuple[str, ...]:
        return ()

    async def read(self, ctx: DriverContext, field: Field) -> str:
        facts = await _call(ctx, field.handle, TEXT_READ_JS)
        return str(facts.get("dom") or "")

    async def write(self, ctx: DriverContext, field: Field, value: str) -> WriteOutcome:
        await ctx.act(field.handle, Action(ActionKind.SET, text=value))
        got = await self.read(ctx, field)
        if same_text(got, value):
            return WriteOutcome(WriteStatus.OK, got, Evidence.TREE)
        return WriteOutcome(WriteStatus.MISMATCH, got)


_DATE_TYPES = frozenset({"date", "time", "datetime-local", "month", "week"})
_RANGE_TYPES = frozenset({"range", "color"})


class _NativeValueDriver:
    """Shared base for native HTML inputs (date, time, range, color) written via value setter."""

    name: ClassVar[str]
    kind: ClassVar[FieldKind]

    async def options(self, ctx: DriverContext, field: Field) -> tuple[str, ...]:
        return ()

    async def read(self, ctx: DriverContext, field: Field) -> str:
        facts = await _call(ctx, field.handle, TEXT_READ_JS)
        return str(facts.get("dom") or "")

    async def write(self, ctx: DriverContext, field: Field, value: str) -> WriteOutcome:
        got = str(await _call(ctx, field.handle, VALUE_SET_JS, [value]))
        if same_text(got, value, field.input_type):
            return WriteOutcome(WriteStatus.OK, got, Evidence.DRIVER)
        return WriteOutcome(WriteStatus.MISMATCH, got)


class DateDriver(_NativeValueDriver):
    name: ClassVar[str] = "date"
    kind: ClassVar[FieldKind] = FieldKind.DATE

    def match(self, node: Node, probe: Probe) -> int:
        return 8 if probe.input_type.lower() in _DATE_TYPES else 0


class RangeDriver(_NativeValueDriver):
    name: ClassVar[str] = "range"
    kind: ClassVar[FieldKind] = FieldKind.RANGE

    def match(self, node: Node, probe: Probe) -> int:
        if node.role is Role.SLIDER or probe.input_type.lower() in _RANGE_TYPES:
            return 8
        return 0
