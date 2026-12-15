"""Helpers every web widget driver shares: calling into the page and naming elements."""

from __future__ import annotations

from typing import Any, cast

from jiaoduan.backends.web.backend import WebBackend
from jiaoduan.core.model import Handle
from jiaoduan.forms.schema import DriverContext

# Naming helpers shared by the page scripts.
_LABEL_HELPERS = """
  const clean = (t) => (t || '').replace(/\\s+/g, ' ').trim().replace(/[\\s*:]+$/, '');
  const textOf = (el) => clean(el.innerText || el.textContent);
  const rootOf = (el) => {
    const own = el.getRootNode && el.getRootNode();
    return own && own.getElementById ? own : el.ownerDocument;
  };
  const labelling = (el) => {
    const root = rootOf(el);
    const found = (el.getAttribute('aria-labelledby') || '').split(/\\s+/).filter(Boolean)
      .map((id) => root.getElementById(id)).filter(Boolean);
    const legend = el.tagName === 'FIELDSET' && el.querySelector(':scope > legend');
    return legend ? [...found, legend] : found;
  };
  const named = (el) => {
    const byId = labelling(el).filter((l) => l.tagName !== 'LEGEND').map(textOf).join(' ');
    if (byId) return byId;
    if (el.getAttribute('aria-label')) return clean(el.getAttribute('aria-label'));
    const legend = labelling(el).find((l) => l.tagName === 'LEGEND');
    return legend ? textOf(legend) : '';
  };
  const isGroup = (el) => el.tagName === 'FIELDSET'
    || ['group', 'radiogroup'].includes(el.getAttribute('role'));
"""

TEXT_READ_JS = """function () {
  const key = Object.keys(this).find((k) => k.startsWith('__reactProps$'));
  const props = key ? this[key] : null;
  // value={undefined} or value={null} leaves an input uncontrolled: the DOM is the state.
  const controlled = props && props.value !== undefined && props.value !== null;
  return {
    dom: this.isContentEditable ? this.innerText : this.value,
    framework: controlled ? String(props.value) : null,
  };
}"""


def _web(ctx: DriverContext) -> WebBackend:
    return cast(WebBackend, ctx.backend)


async def _call(
    ctx: DriverContext, handle: Handle, function: str, args: list[object] | None = None
) -> Any:
    return await _web(ctx).call_on(ctx.surface, handle, function, args)
