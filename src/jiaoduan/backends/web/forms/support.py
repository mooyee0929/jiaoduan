"""The form support a web page offers: probing elements, the driver list, file fields."""

from __future__ import annotations

from collections.abc import Sequence

from jiaoduan.backends.web.backend import WebBackend
from jiaoduan.backends.web.forms.choices import ButtonGroupDriver, RadioDriver, ToggleDriver
from jiaoduan.backends.web.forms.common import _LABEL_HELPERS
from jiaoduan.backends.web.forms.files import FILE_LABEL_JS, FileDriver
from jiaoduan.backends.web.forms.listbox import ListboxPopupDriver
from jiaoduan.backends.web.forms.selects import ComboboxDriver, SelectDriver
from jiaoduan.backends.web.forms.text import (
    DateDriver,
    NumberDriver,
    RangeDriver,
    RichtextDriver,
    TextDriver,
)
from jiaoduan.backends.web.tree import WebHandle
from jiaoduan.core.errors import NOT_ACTIONABLE, LayerError
from jiaoduan.core.model import Locator, Node, Role
from jiaoduan.forms.schema import DriverContext, Field, FieldKind, Probe, WidgetDriver

# Which question a radio or a choice button belongs to. Neighbouring questions often sit in
# unnamed wrappers, so the accessibility tree shows their options as one run of siblings;
# the DOM still says where one question ends. The key is the question's container (or the
# radio name), the label is that container's own text.
_CHOICE_HELPERS = _LABEL_HELPERS + """
  const CONTROLS = 'input:not([type=hidden]),select,textarea,button,[role=button],'
    + '[role=radio],[role=checkbox],[role=switch],[role=combobox],[role=textbox]';
  const shown = (el) => el.getAttribute('aria-hidden') !== 'true'
    && (!el.checkVisibility || el.checkVisibility());
  const pathOf = (el) => {
    const parts = [];
    for (let node = el; node && node.parentElement; node = node.parentElement) {
      parts.push([...node.parentElement.children].indexOf(node));
    }
    return parts.reverse().join('.');
  };
  const commonBox = (els) => {
    let box = els[0].parentElement;
    while (box && !els.every((el) => box.contains(el))) box = box.parentElement;
    return box;
  };
  const choiceGroup = (el) => {
    const role = el.getAttribute('role') || '';
    const radio = el.type === 'radio' || role === 'radio';
    const kind = radio ? 'input[type=radio],[role=radio]'
      : 'button,[role=button],input[type=button]';
    const doc = el.ownerDocument;
    let members = [el];
    let key = '';
    if (el.tagName === 'INPUT' && el.type === 'radio' && el.name) {
      members = [...(el.form || rootOf(el)).querySelectorAll('input[type=radio]')]
        .filter((r) => r.name === el.name);
      key = 'name:' + el.name;
    } else {
      let box = el.parentElement;
      for (let depth = 0; box && depth < 2; depth++, box = box.parentElement) {
        if (['FORM', 'BODY'].includes(box.tagName)) break;
        const found = [...box.querySelectorAll(kind)];
        if (found.length > 1) { members = found; break; }
        if (isGroup(box)) break;
      }
    }
    const row = members.length > 1 ? commonBox(members) : el.parentElement;
    const outside = (box) => [...box.querySelectorAll(CONTROLS)].some(
      (c) => !members.includes(c) && !(row && row.contains(c)) && shown(c));
    let box = row;
    let question = '';
    for (let depth = 0; box && depth < 6; depth++) {
      if (isGroup(box) && named(box)) { question = named(box); break; }
      const parent = box.parentElement;
      if (!parent || ['FORM', 'BODY'].includes(parent.tagName) || outside(parent)) break;
      box = parent;
    }
    if (box && !question) {
      const optionLabels = [...rootOf(el).querySelectorAll('label')].filter((label) => members.some(
        (m) => label.control === m || label.contains(m)));
      const walker = doc.createTreeWalker(box, NodeFilter.SHOW_TEXT);
      while (walker.nextNode()) {
        const parent = walker.currentNode.parentElement;
        if (!parent || members.some((m) => m.contains(parent))) continue;
        if (optionLabels.some((label) => label.contains(parent)) || !shown(parent)) continue;
        if (clean(walker.currentNode.nodeValue)) { question = textOf(parent); break; }
      }
    }
    return {key: key || (box ? 'at:' + pathOf(box) : ''), question: question.slice(0, 200)};
  };
"""

PROBE_JS = """function () {""" + _CHOICE_HELPERS + """
  const has = (name) => this.hasAttribute && this.hasAttribute(name);
  const own = this.getRootNode && this.getRootNode();
  const root = own && own.getElementById ? own : document;
  const outside = ((this.getAttribute && this.getAttribute('aria-labelledby')) || '')
    .split(/\\s+/).filter(Boolean).map((id) => root.getElementById(id))
    .filter((el) => el && el !== this && !this.contains(el))
    .map((el) => (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim())
    .filter(Boolean).join(' ');
  const role = (this.getAttribute && this.getAttribute('role')) || '';
  const choice = this.type === 'radio' || this.tagName === 'BUTTON'
    || ['radio', 'button'].includes(role);
  const group = choice ? choiceGroup(this) : {key: '', question: ''};
  return {
    label: outside,
    tag: this.tagName || '',
    type: this.isContentEditable
      ? 'richtext'
      : ((this.getAttribute && this.getAttribute('type')) || ''),
    popup: (this.getAttribute && this.getAttribute('aria-haspopup')) || '',
    autocomplete: (this.getAttribute && this.getAttribute('aria-autocomplete')) || '',
    name: (this.getAttribute && this.getAttribute('name')) || '',
    pressable: ['aria-pressed', 'aria-checked', 'aria-selected', 'data-state'].some(has),
    group: group.key,
    question: group.question,
  };
}"""


DRIVERS: tuple[WidgetDriver, ...] = (
    TextDriver(), NumberDriver(), DateDriver(), RangeDriver(), RichtextDriver(),
    SelectDriver(), ToggleDriver(), RadioDriver(), ButtonGroupDriver(),
    ComboboxDriver(), ListboxPopupDriver(), FileDriver(),
)


class WebForms:
    """What the form layer needs from a web page."""

    drivers: Sequence[WidgetDriver] = DRIVERS

    def __init__(self, backend: WebBackend) -> None:
        self._backend = backend

    async def probe(self, surface: str, node: Node) -> Probe:
        if not isinstance(node.handle, WebHandle):
            raise LayerError(NOT_ACTIONABLE, "that element does not belong to a web page")
        facts = await self._backend.call_on(surface, node.handle, PROBE_JS)  # type: ignore[arg-type]
        return Probe(
            tag=str(facts["tag"]), input_type=str(facts["type"]), popup=str(facts["popup"]),
            autocomplete=str(facts["autocomplete"]), name_attr=str(facts["name"]),
            pressable_state=bool(facts["pressable"]), label=str(facts["label"]),
            group=str(facts["group"]), question=str(facts["question"]),
        )

    async def extra_fields(self, ctx: DriverContext) -> list[Field]:
        driver = next(d for d in DRIVERS if d.kind is FieldKind.FILE)
        fields: list[Field] = []
        for handle in await self._backend.file_inputs(ctx.surface):
            info = await self._backend.call_on(ctx.surface, handle, FILE_LABEL_JS)
            group = str(info["group"])
            # The group's label is the identity: every input in a form may be named "Attach".
            label = group or str(info["label"])
            fields.append(Field(
                label=label, kind=FieldKind.FILE, driver=driver, handle=handle,
                locator=Locator(Role.OTHER, f"file:{label}"), required=bool(info["required"]),
                group=group,
            ))
        return fields
