"""Drivers that pick one option by its text: a native select and a typed combobox."""

from __future__ import annotations

from typing import ClassVar

from jiaoduan.backends.web.forms.common import _call
from jiaoduan.backends.web.forms.listbox import _visible_options, _wait_for_options
from jiaoduan.core.model import Action, ActionKind, Evidence, Node, Role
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

SELECT_READ_JS = """function () {
  const chosen = this.selectedOptions && this.selectedOptions[0];
  return {
    text: chosen && chosen.value !== '' ? chosen.text : '',
    options: [...this.options].filter((o) => o.value !== '' && !o.disabled).map((o) => o.text),
  };
}"""

SELECT_WRITE_JS = """function (text) {
  const option = [...this.options].find((o) => o.text === text);
  if (!option) return false;
  const proto = Object.getPrototypeOf(this);
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(this, option.value);
  this.dispatchEvent(new Event('input', {bubbles: true}));
  this.dispatchEvent(new Event('change', {bubbles: true}));
  return true;
}"""

COMBOBOX_READ_JS = """function () {
  const clean = (t) => (t || '').replace(/\\s+/g, ' ').trim();
  const skip = (el) => el.closest(
    '[aria-live],[class*="placeholder" i],[role=listbox],[role=menu],[role=alert],[hidden]')
    || (el.checkVisibility && !el.checkVisibility());
  const typed = clean(this.value);
  const expanded = this.getAttribute('aria-expanded') === 'true';
  const fields = 'input:not([type=hidden]),select,textarea';
  const labels = (this.getAttribute('aria-labelledby') || '').split(/\\s+/).filter(Boolean)
    .map((id) => document.getElementById(id)).filter(Boolean);
  let box = this.parentElement;
  for (let depth = 0; box && depth < 5; depth++, box = box.parentElement) {
    if (box.querySelectorAll(fields).length > 1 || box.querySelector('label')
        || labels.some((label) => box.contains(label))
        || ['FORM', 'FIELDSET', 'BODY', 'LABEL'].includes(box.tagName)) break;
    const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
    const parts = [];
    while (walker.nextNode()) {
      if (skip(walker.currentNode.parentElement)) continue;
      const text = clean(walker.currentNode.nodeValue);
      if (text) parts.push(text);
    }
    if (parts.length) return {text: parts.join(' '), typed, expanded};
  }
  return {text: '', typed, expanded};
}"""


class SelectDriver:
    name: ClassVar[str] = "select"
    kind: ClassVar[FieldKind] = FieldKind.SELECT

    def match(self, node: Node, probe: Probe) -> int:
        return 10 if probe.tag == "SELECT" else 0

    async def options(self, ctx: DriverContext, field: Field) -> tuple[str, ...]:
        facts = await _call(ctx, field.handle, SELECT_READ_JS)
        return tuple(str(o) for o in facts["options"])

    async def read(self, ctx: DriverContext, field: Field) -> str:
        return str((await _call(ctx, field.handle, SELECT_READ_JS))["text"])

    async def write(self, ctx: DriverContext, field: Field, value: str) -> WriteOutcome:
        chosen, candidates = match_option(await self.options(ctx, field), value)
        if chosen is None:
            status = WriteStatus.AMBIGUOUS if candidates else WriteStatus.NOT_FOUND
            return WriteOutcome(status, await self.read(ctx, field), candidates=candidates)
        if normal(await self.read(ctx, field)) == normal(chosen):
            return WriteOutcome(WriteStatus.UNCHANGED, chosen, Evidence.DRIVER)
        await _call(ctx, field.handle, SELECT_WRITE_JS, [chosen])
        got = await self.read(ctx, field)
        if normal(got) == normal(chosen):
            return WriteOutcome(WriteStatus.OK, got, Evidence.DRIVER)
        return WriteOutcome(WriteStatus.MISMATCH, got)


class ComboboxDriver:
    """A text input with a popup list: type to filter, then click the exact option."""

    name: ClassVar[str] = "combobox"
    kind: ClassVar[FieldKind] = FieldKind.COMBOBOX

    def match(self, node: Node, probe: Probe) -> int:
        if probe.tag != "INPUT":
            return 0
        if node.role is Role.COMBOBOX:
            return 8
        return 6 if probe.autocomplete in {"list", "both"} else 0

    async def options(self, ctx: DriverContext, field: Field) -> tuple[str, ...]:
        return ()

    async def read(self, ctx: DriverContext, field: Field) -> str:
        facts = await _call(ctx, field.handle, COMBOBOX_READ_JS)
        return str(facts["text"] or (facts["typed"] if not facts["expanded"] else ""))

    async def _abandon(self, ctx: DriverContext, field: Field) -> None:
        """Leave no half-typed text and no open popup. Never Return: it can submit."""
        await ctx.act(field.handle, Action(ActionKind.SET, text=""), budget=0.5)
        await ctx.key("Escape", budget=0.5)

    async def _search(self, ctx: DriverContext, field: Field, value: str) -> list[Node]:
        known = {n.handle for n in _visible_options(await ctx.nodes())}
        await ctx.act(field.handle, Action(ActionKind.PRESS), budget=0.5)
        queries = [value]
        words = value.split()
        if len(words) > 1:
            queries.append(words[0])
        for query in queries:
            await ctx.act(field.handle, Action(ActionKind.SET, text=query), budget=0.5)
            found = await _wait_for_options(ctx, known)
            if found:
                return found
        return []

    async def write(self, ctx: DriverContext, field: Field, value: str) -> WriteOutcome:
        facts = await _call(ctx, field.handle, COMBOBOX_READ_JS)
        if same_value(str(facts["text"]), value):
            return WriteOutcome(WriteStatus.UNCHANGED, str(facts["text"]), Evidence.DRIVER)
        # Text typed into the box is not a choice: many autocompletes only take a value when
        # an option is picked, so a box that merely reads right is searched and picked again.
        options = await self._search(ctx, field, value)
        chosen, candidates = match_option([n.name for n in options], value)
        option = next((n for n in options if n.name == chosen), None)
        if option is None or option.handle is None:
            await self._abandon(ctx, field)
            status = WriteStatus.AMBIGUOUS if candidates else WriteStatus.NOT_FOUND
            note = "" if options else "no options appeared"
            return WriteOutcome(
                status, await self.read(ctx, field), candidates=candidates, note=note
            )
        await ctx.act(option.handle, Action(ActionKind.PRESS))
        after = await _call(ctx, field.handle, COMBOBOX_READ_JS)
        got = await self.read(ctx, field)
        if same_value(got, option.name) or normal(option.name).casefold() in got.casefold():
            note = "" if same_value(option.name, value) else f'picked "{option.name}"'
            # The widget showing the choice outside the box is stronger than the box's text.
            evidence = Evidence.DRIVER if str(after["text"]) else Evidence.TREE
            return WriteOutcome(WriteStatus.OK, got, evidence, note=note)
        return WriteOutcome(WriteStatus.MISMATCH, got, note=f'clicked "{option.name}"')
