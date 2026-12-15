"""File inputs: the scripts that tell several uploads apart, and the driver that uploads."""

from __future__ import annotations

import os
from typing import Any, ClassVar

from jiaoduan.backends.web.forms.common import _LABEL_HELPERS, _call, _web
from jiaoduan.core.errors import LayerError
from jiaoduan.core.model import Action, ActionKind, Evidence, Node
from jiaoduan.forms.schema import (
    DriverContext,
    Field,
    FieldKind,
    Probe,
    WriteOutcome,
    WriteStatus,
)

FILE_READ_JS = """function () {
  return [...(this.files || [])].map((f) => f.name).join(', ');
}"""

# Helpers shared by the file scripts. A file input's own label is usually its button's word
# ("Attach"); the group around it carries the label that tells several uploads apart.
_FILE_GROUP_HELPERS = _LABEL_HELPERS + """
  const foreign = (el, input) => [...el.querySelectorAll('input,select,textarea')].some(
    (f) => f !== input && f.type !== 'hidden' && f.type !== 'file'
      && f.getAttribute('aria-hidden') !== 'true' && (!f.checkVisibility || f.checkVisibility()));
  const fileGroup = (input) => {
    let best = null;
    let box = input.parentElement;
    for (let depth = 0; box && depth < 6; depth++, box = box.parentElement) {
      if (['FORM', 'BODY'].includes(box.tagName)) break;
      if (box.querySelectorAll('input[type=file]').length > 1 || foreign(box, input)) break;
      if (isGroup(box) && named(box)) return {el: box, label: named(box)};
      best = box;
    }
    if (!best) return {el: null, label: ''};
    const own = [...(input.labels || [])];
    const walker = best.ownerDocument.createTreeWalker(best, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const parent = walker.currentNode.parentElement;
      if (!parent || parent.closest('button,[role=button],[aria-live]')) continue;
      if (own.some((label) => label.contains(parent))) continue;
      if (parent.checkVisibility && !parent.checkVisibility()) continue;
      if (clean(walker.currentNode.nodeValue)) return {el: best, label: textOf(parent)};
    }
    return {el: best, label: ''};
  };
  const fileGroups = (doc) => {
    const groups = new Map();
    for (const input of doc.querySelectorAll('input[type=file]')) {
      const found = fileGroup(input);
      if (found.el && found.label) groups.set(found.el, found.label);
    }
    for (const el of doc.querySelectorAll('fieldset,[role=group],[role=radiogroup]')) {
      if (!groups.has(el) && named(el)) groups.set(el, named(el));
    }
    return groups;
  };
  const shows = (el, name) => {
    const target = name.toLowerCase();
    const files = [...el.querySelectorAll('input[type=file]')]
      .flatMap((input) => [...(input.files || [])].map((f) => f.name.toLowerCase()));
    const quoted = target.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&');
    const whole = new RegExp(`(^|[\\\\s,;:(\\\\["'])${quoted}($|[\\\\s,;)\\\\]"'])`);
    return files.includes(target) || whole.test((el.innerText || '').toLowerCase());
  };
"""

FILE_LABEL_JS = """function () {""" + _FILE_GROUP_HELPERS + """
  const required = this.required || this.getAttribute('aria-required') === 'true';
  const group = fileGroup(this);
  const done = (own) => ({
    label: own.slice(0, 60), group: group.label.slice(0, 60),
    required: required || Boolean(group.el && group.el.getAttribute('aria-required') === 'true'),
  });
  if (this.labels && this.labels.length && clean(this.labels[0].innerText)) {
    return done(clean(this.labels[0].innerText));
  }
  if (named(this)) return done(named(this));
  let box = this.parentElement;
  for (let depth = 0; box && depth < 5; depth++, box = box.parentElement) {
    const text = clean(box.innerText);
    if (text) return done(text);
  }
  return done(this.name || 'file');
}"""

# Which groups show a file name now, innermost only: an upload often replaces its input.
FILE_LANDED_JS = """function (name) {""" + _FILE_GROUP_HELPERS + """
  const doc = this.ownerDocument || this;
  const showing = [...fileGroups(doc)].filter(([el]) => shows(el, name));
  return showing.filter(([el]) => !showing.some(([other]) => other !== el && el.contains(other)))
    .map(([, label]) => label);
}"""

# File names a group shows, for a group whose input was replaced or reset after an upload.
FILE_SHOWN_JS = """function (label) {""" + _FILE_GROUP_HELPERS + """
  const doc = this.ownerDocument || this;
  const names = [];
  for (const [el, own] of fileGroups(doc)) {
    if (own !== label) continue;
    const labels = labelling(el);
    const walker = doc.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const parent = walker.currentNode.parentElement;
      if (!parent || parent.closest('label') || labels.some((l) => l.contains(parent))) continue;
      for (const word of walker.currentNode.nodeValue.split(/\\s+/)) {
        if (/^[^\\\\/]+\\.[A-Za-z0-9]{2,5}$/.test(word) && !names.includes(word)) names.push(word);
      }
    }
  }
  return names.join(', ');
}"""


class FileDriver:
    name: ClassVar[str] = "file"
    kind: ClassVar[FieldKind] = FieldKind.FILE

    def match(self, node: Node, probe: Probe) -> int:
        return 0

    async def options(self, ctx: DriverContext, field: Field) -> tuple[str, ...]:
        return ()

    async def _on_document(
        self, ctx: DriverContext, field: Field, function: str, arg: str
    ) -> Any:
        document = await _web(ctx).document_of(ctx.surface, field.handle)
        return await _call(ctx, document, function, [arg])

    async def read(self, ctx: DriverContext, field: Field) -> str:
        """The input's files, or the names its group shows once the input was replaced."""
        try:
            files = str(await _call(ctx, field.handle, FILE_READ_JS))
        except LayerError:
            files = ""
        if files or not field.group:
            return files
        return str(await self._on_document(ctx, field, FILE_SHOWN_JS, field.group))

    async def write(self, ctx: DriverContext, field: Field, value: str) -> WriteOutcome:
        path = os.path.expanduser(value)
        if not os.path.isfile(path):
            return WriteOutcome(WriteStatus.ERROR, note=f"no such file: {value}")
        await ctx.act(field.handle, Action(ActionKind.UPLOAD, paths=(path,)), budget=3.0)
        base = os.path.basename(path)
        try:
            got = str(await _call(ctx, field.handle, FILE_READ_JS))
        except LayerError:
            got = ""  # the widget replaced its input; the page text below decides
        held = base.casefold() in got.casefold()
        landed = [str(g) for g in await self._on_document(ctx, field, FILE_LANDED_JS, base)]
        where = ", ".join(f'"{group}"' for group in landed)
        if field.group and landed and field.group not in landed:
            return WriteOutcome(WriteStatus.MISMATCH, got, note=f"landed in {where}")
        if landed:
            evidence = Evidence.DRIVER if held else Evidence.TREE
            return WriteOutcome(WriteStatus.OK, got or base, evidence, note=f"landed in {where}")
        if held:
            return WriteOutcome(WriteStatus.OK, got, Evidence.DRIVER)
        text = " ".join(f"{n.name} {n.value or ''}" for n in await ctx.nodes())
        if base.casefold() in text.casefold():
            return WriteOutcome(WriteStatus.OK, base, Evidence.TREE, note="the page shows the name")
        return WriteOutcome(WriteStatus.MISMATCH, got)
