"""JavaScript the web backend runs inside pages, in its own isolated world."""

from __future__ import annotations

WORLD = "jiaoduan"
BINDING = "jiaoduanEvent"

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

# What core/humancheck.py needs to know about one document. A Turnstile that passed by itself has
# filled its response field, so only an empty one is pending.
HUMAN_CHECK_JS = r"""(() => {
  if (/(^|\.)(challenges\.cloudflare|hcaptcha|captcha-delivery)\.com$/.test(location.hostname)) {
    return {};
  }
  const all = (selector) => [...document.querySelectorAll(selector)];
  const shown = (el) => {
    const box = el.getBoundingClientRect();
    return box.width >= 60 && box.height >= 40 && box.bottom + scrollY > 0
      && box.right + scrollX > 0 && getComputedStyle(el).visibility !== 'hidden';
  };
  const answered = (name) => all(`[name="${name}"]`).some((el) => el.value);
  const turnstile = all('[name="cf-turnstile-response"]');
  return {
    cloudflare_page: typeof window._cf_chl_opt !== 'undefined'
      || !!document.querySelector('#cf-error-details'),
    turnstile_pending: turnstile.length > 0 && turnstile.some((el) => !el.value),
    hcaptcha_done: answered('h-captcha-response'),
    recaptcha_done: answered('g-recaptcha-response'),
    frames: all('iframe').filter(shown).map((el) => el.src),
  };
})()"""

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
