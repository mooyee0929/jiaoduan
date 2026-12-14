(function jiaoduanExtract(options) {
  "use strict";
  // Runs inside the page, in an isolated world. Reads the DOM, computed style and layout, and
  // returns plain data: content blocks, links, media, forms, buttons and text a person cannot see.
  const opt = Object.assign({full: false, maxHidden: 200, maxLinks: 3000, maxActions: 200}, options || {});

  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "META", "LINK", "TITLE",
    "OBJECT", "EMBED", "PARAM", "SOURCE", "TRACK", "MAP", "AREA", "DATALIST", "OPTGROUP", "OPTION",
    "CANVAS", "INPUT", "SELECT", "TEXTAREA", "BUTTON"]);
  const CHROME_ROLES = new Set(["navigation", "banner", "contentinfo", "complementary", "search"]);
  const WRAP = {STRONG: "**", B: "**", EM: "*", I: "*", CODE: "`", KBD: "`", SAMP: "`", TT: "`",
    DEL: "~~", S: "~~", STRIKE: "~~"};
  const SVG_NS = "http://www.w3.org/2000/svg";

  const squash = (s) => s.replace(/\s+/g, " ");
  const clean = (s) => squash(s || "").trim();
  const styleOf = (el) => (el.ownerDocument.defaultView || window).getComputedStyle(el);
  const rendered = (el) => el.getClientRects().length > 0;
  const parentOf = (node) => node.parentElement || (node.parentNode && node.parentNode.host) || null;

  // ---- what a person cannot see -------------------------------------------------------------

  const hidden = [];
  let hiddenCount = 0;

  function plainText(el, limit) {
    const walker = el.ownerDocument.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let text = "";
    while (walker.nextNode() && text.length < limit * 2) {
      const parent = walker.currentNode.parentElement;
      if (parent && SKIP.has(parent.tagName) && parent.tagName !== "BUTTON" && parent.tagName !== "OPTION") continue;
      text += walker.currentNode.nodeValue + " ";
    }
    return clean(text).slice(0, limit);
  }

  function noteHidden(why, text) {
    if (!text) return;
    hiddenCount += 1;
    if (hidden.length < opt.maxHidden) hidden.push({why, text: text.slice(0, 400)});
  }

  function parseColor(value) {
    const match = /^rgba?\(([^)]+)\)$/.exec(value || "");
    if (!match) return null;
    const parts = match[1].split(/[\s,\/]+/).filter(Boolean).map(Number);
    if (parts.length < 3 || parts.some(Number.isNaN)) return null;
    return {r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1};
  }

  // Nearest opaque background colour, or null when an image or gradient makes it unknowable.
  function backdrop(el) {
    let node = el;
    while (node && node.nodeType === 1) {
      const cs = styleOf(node);
      if (cs.backgroundImage && cs.backgroundImage !== "none") return null;
      const colour = parseColor(cs.backgroundColor);
      if (colour && colour.a > 0.5) return colour;
      node = parentOf(node);
    }
    return {r: 255, g: 255, b: 255, a: 1};
  }

  function boxHiddenReason(el, cs) {
    if (cs.display === "none") return "display:none";
    if (cs.visibility === "hidden" || cs.visibility === "collapse") return "visibility:hidden";
    if (parseFloat(cs.opacity) === 0) return "opacity:0";
    const indent = parseFloat(cs.textIndent) || 0;
    if (indent < -500) return "text pushed off-screen";
    if (cs.position === "absolute" || cs.position === "fixed") {
      const box = el.getBoundingClientRect();
      const view = el.ownerDocument.defaultView || window;
      if ((box.width > 0 || box.height > 0)
          && (box.right + view.scrollX < 0 || box.bottom + view.scrollY < 0)) return "positioned off-screen";
      const clipped = cs.overflow !== "visible" || cs.clip !== "auto" || cs.clipPath !== "none";
      if (box.width <= 1 && box.height <= 1 && clipped) return "clipped to nothing";
    }
    return null;
  }

  const textReasons = new Map();
  function textHiddenReason(el) {
    if (textReasons.has(el)) return textReasons.get(el);
    const cs = styleOf(el);
    let reason = null;
    const colour = parseColor(cs.color);
    if (parseFloat(cs.fontSize) < 2) reason = "font size below 2px";
    else if (colour && cs.webkitBackgroundClip !== "text" && cs.backgroundClip !== "text") {
      if (colour.a < 0.1) reason = "transparent text";
      else {
        const behind = backdrop(el);
        if (behind && Math.abs(colour.r - behind.r) + Math.abs(colour.g - behind.g)
            + Math.abs(colour.b - behind.b) < 12) reason = "same colour as background";
      }
    }
    textReasons.set(el, reason);
    return reason;
  }

  // Returns the computed style, or null when the element is hidden and has been recorded.
  function enter(el) {
    const cs = styleOf(el);
    const reason = boxHiddenReason(el, cs);
    if (reason) { noteHidden(reason, plainText(el, 400)); return null; }
    return cs;
  }

  // ---- links and media ------------------------------------------------------------------------

  const here = location.href.split("#")[0];
  const links = [];
  const linkIds = new Map();
  const linkEls = new Map();

  function registerLink(a, text, area) {
    const raw = a.getAttribute("href") || "";
    let url;
    try { url = new URL(raw, a.ownerDocument.baseURI); } catch (error) { return null; }
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    url.hash = "";
    if (raw.startsWith("#") && url.href === here) return null;
    let index = linkIds.get(url.href);
    if (index === undefined) {
      if (links.length >= opt.maxLinks) return null;
      index = links.length;
      linkIds.set(url.href, index);
      links.push({id: "L" + (index + 1), url: url.href, text: text.slice(0, 200), area,
        nofollow: /\bnofollow\b/i.test(a.getAttribute("rel") || "")});
      linkEls.set("L" + (index + 1), a);
    } else {
      if (!links[index].text && text) links[index].text = text.slice(0, 200);
      if (area === "main") links[index].area = "main";
    }
    return "L" + (index + 1);
  }

  const media = [];
  const mediaIds = new Map();

  function imageToken(el) {
    let src = el.currentSrc || el.getAttribute("src") || "";
    if (!src || src.startsWith("data:")) {
      src = el.getAttribute("data-src") || el.getAttribute("data-lazy-src") || el.getAttribute("data-original") || "";
    }
    const alt = clean(el.getAttribute("alt") || el.getAttribute("title") || "");
    const box = el.getBoundingClientRect();
    const width = Math.round(box.width || el.naturalWidth || Number(el.getAttribute("width")) || 0);
    const height = Math.round(box.height || el.naturalHeight || Number(el.getAttribute("height")) || 0);
    if (!src || src.startsWith("data:")) return alt;
    if (width > 0 && height > 0 && (width < 48 || height < 48)) return alt;
    let url;
    try { url = new URL(src, el.ownerDocument.baseURI).href; } catch (error) { return alt; }
    if (!/^https?:/.test(url)) return alt;
    let index = mediaIds.get(url);
    if (index === undefined) {
      index = media.length;
      mediaIds.set(url, index);
      media.push({id: "M" + (index + 1), url, alt, width, height});
    }
    return "![" + alt.replace(/[\[\]]/g, "") + "][M" + (index + 1) + "]";
  }

  // ---- forms and buttons ----------------------------------------------------------------------

  const live = {forms: new Map(), actions: new Map(), links: linkEls};
  const forms = [];
  const actions = [];
  const formIds = new Map();

  function labelText(label) {
    const copy = label.cloneNode(true);
    copy.querySelectorAll("input,select,textarea,button,script,style").forEach((node) => node.remove());
    return clean(copy.textContent);
  }

  function byIds(el, attribute) {
    const ids = el.getAttribute(attribute);
    if (!ids) return "";
    return clean(ids.split(/\s+/).map((id) => {
      const node = el.ownerDocument.getElementById(id);
      return node ? node.textContent : "";
    }).join(" "));
  }

  function labelOf(el) {
    const aria = clean(el.getAttribute("aria-label"));
    if (aria) return aria;
    const referenced = byIds(el, "aria-labelledby");
    if (referenced) return referenced;
    if (el.labels && el.labels.length) {
      const text = clean(Array.from(el.labels).map(labelText).join(" "));
      if (text) return text;
    }
    const wrapper = el.closest("label");
    if (wrapper) { const text = labelText(wrapper); if (text) return text; }
    return clean(el.getAttribute("placeholder") || el.getAttribute("title") || el.getAttribute("name") || el.id || "");
  }

  function groupLabel(el) {
    const group = el.closest('fieldset, [role="radiogroup"], [role="group"]');
    if (group) {
      const legend = group.querySelector("legend");
      const text = clean((legend && legend.textContent) || group.getAttribute("aria-label") || "")
        || byIds(group, "aria-labelledby");
      if (text) return text;
    }
    return clean(el.getAttribute("name") || "");
  }

  function buttonName(el) {
    const image = el.querySelector ? el.querySelector("img[alt]") : null;
    return clean(el.getAttribute("aria-label") || el.textContent || el.value
      || el.getAttribute("title") || (image && image.getAttribute("alt")) || "").slice(0, 80);
  }

  const isSubmit = (el) => (el.tagName === "BUTTON" && (el.type === "submit"))
    || (el.tagName === "INPUT" && (el.type === "submit" || el.type === "image"));
  const inChrome = (el) => !!el.closest(
    'nav, header, footer, aside, [role="navigation"], [role="banner"], [role="contentinfo"]');

  function fieldsOf(controls) {
    const fields = [];
    const els = new Map();
    const groups = new Map();
    const used = new Set();
    const nameCounts = new Map();
    for (const el of controls) {
      if (el.tagName === "INPUT" && el.type === "checkbox" && el.name) {
        nameCounts.set(el.name, (nameCounts.get(el.name) || 0) + 1);
      }
    }
    const uniqueKey = (raw) => {
      const base = clean(raw).toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "_").replace(/^_+|_+$/g, "").slice(0, 40) || "field";
      let key = base;
      for (let n = 2; used.has(key); n++) key = base + "_" + n;
      used.add(key);
      return key;
    };
    for (const el of controls) {
      const tag = el.tagName;
      const editable = tag !== "INPUT" && tag !== "SELECT" && tag !== "TEXTAREA";
      // form.elements also lists fieldsets, buttons and outputs; only editable regions are fields.
      if (editable && !el.isContentEditable) continue;
      if (!editable && el.disabled) continue;
      let type = editable ? "richtext" : tag === "TEXTAREA" ? "textarea" : tag === "SELECT" ? "select"
        : (el.getAttribute("type") || "text").toLowerCase();
      if (["hidden", "submit", "button", "image", "reset"].includes(type)) continue;
      const loose = type === "radio" || type === "checkbox" || type === "file";
      if (!rendered(el) && !loose) continue;
      if (type === "radio" || (type === "checkbox" && (nameCounts.get(el.name) || 0) > 1)) {
        const groupKey = type + ":" + el.name;
        let field = groups.get(groupKey);
        if (!field) {
          field = {key: uniqueKey(el.name || labelOf(el)), label: groupLabel(el),
            type: type === "radio" ? "radio" : "checkboxes", required: !!el.required, options: [],
            value: type === "radio" ? "" : []};
          groups.set(groupKey, field);
          fields.push(field);
          els.set(field.key, []);
        }
        const option = labelOf(el) || el.value;
        field.options.push(option);
        if (el.checked) { if (type === "radio") field.value = option; else field.value.push(option); }
        els.get(field.key).push(el);
        continue;
      }
      const field = {key: uniqueKey(el.getAttribute("name") || el.id || labelOf(el) || type),
        label: labelOf(el), type,
        required: !!el.required || el.getAttribute("aria-required") === "true"};
      if (tag === "SELECT") {
        field.options = Array.from(el.options).slice(0, 300).map((o) => clean(o.textContent));
        const chosen = Array.from(el.selectedOptions).map((o) => clean(o.textContent));
        if (el.multiple) { field.type = "select-multiple"; field.value = chosen; }
        else field.value = chosen[0] || "";
      } else if (type === "checkbox") field.value = !!el.checked;
      else if (type === "password") field.value = el.value ? "(set)" : "";
      else if (type === "file") field.value = Array.from(el.files || []).map((f) => f.name).join(", ");
      else if (editable) field.value = clean(el.textContent).slice(0, 200);
      else field.value = el.value || "";
      const placeholder = clean(el.getAttribute("placeholder"));
      if (placeholder && placeholder !== field.label) field.placeholder = placeholder;
      if (el.getAttribute("role") === "combobox" || el.getAttribute("aria-autocomplete")
          || el.getAttribute("aria-haspopup") === "listbox") field.widget = "combobox";
      fields.push(field);
      els.set(field.key, el);
    }
    return {fields, els};
  }

  function formName(form) {
    const heading = form.querySelector("legend, h1, h2, h3, h4");
    let action = "";
    try { action = new URL(form.getAttribute("action") || "", document.baseURI).pathname; } catch (error) { action = ""; }
    return clean(form.getAttribute("aria-label") || byIds(form, "aria-labelledby")
      || (heading && heading.textContent) || form.getAttribute("name") || form.id || action || "form").slice(0, 80);
  }

  const EDITABLE = '[contenteditable="true"], [contenteditable=""]';

  function collectForms() {
    const orphans = Array.from(document.querySelectorAll("input, select, textarea, " + EDITABLE))
      .filter((el) => !el.closest("form") && !(el.form));
    const loose = fieldsOf(orphans);
    if (loose.fields.length) {
      forms.push({id: "F0", name: "fields outside any form", method: "", action: "", fields: loose.fields, submit: []});
      live.forms.set("F0", {form: null, els: loose.els, submits: []});
    }
    let count = 0;
    for (const form of Array.from(document.forms)) {
      const controls = Array.from(form.elements).concat(Array.from(form.querySelectorAll(EDITABLE)));
      const {fields, els} = fieldsOf(controls);
      const submits = Array.from(form.querySelectorAll(
        'button[type="submit"], button:not([type]), input[type="submit"], input[type="image"]'))
        .filter((el) => rendered(el) && !el.disabled);
      if (!fields.length && !submits.length) continue;
      count += 1;
      const id = "F" + count;
      formIds.set(form, id);
      let action = "";
      try { action = new URL(form.getAttribute("action") || "", document.baseURI).href; } catch (error) { action = ""; }
      forms.push({id, name: formName(form), method: (form.getAttribute("method") || "get").toUpperCase(),
        action, fields, submit: submits.map(buttonName)});
      live.forms.set(id, {form, els, submits});
    }
  }

  function collectActions() {
    const seen = new Map();
    const nodes = document.querySelectorAll('button, input[type="button"], input[type="submit"], '
      + '[role="button"], summary, [role="tab"], [role="menuitem"], [role="switch"]');
    for (const el of Array.from(nodes)) {
      if (actions.length >= opt.maxActions) break;
      if (el.closest("form") && isSubmit(el)) continue;
      if (el.closest("form") && el.tagName === "BUTTON" && !el.hasAttribute("type")) continue;
      if (!rendered(el) || el.disabled || el.getAttribute("aria-disabled") === "true") continue;
      const name = buttonName(el);
      if (!name) continue;
      const nth = (seen.get(name) || 0) + 1;
      seen.set(name, nth);
      const id = "A" + (actions.length + 1);
      const role = el.getAttribute("role");
      let state = null;
      for (const attribute of ["aria-expanded", "aria-pressed", "aria-selected", "aria-checked"]) {
        if (el.hasAttribute(attribute)) { state = attribute.slice(5) + "=" + el.getAttribute(attribute); break; }
      }
      actions.push({id, kind: role || el.tagName.toLowerCase(), name, nth,
        area: inChrome(el) ? "chrome" : "main", state});
      live.actions.set(id, el);
    }
  }

  // ---- content --------------------------------------------------------------------------------

  let target = [];
  let inline = [];
  let inlineOnly = 0;

  const tidy = (text) => text.split("\n").map((line) => squash(line).trim()).join("\n")
    .replace(/\n{2,}/g, "\n").trim();

  function flush() {
    if (inlineOnly) { inline.push(" "); return; }
    const text = tidy(inline.join(""));
    inline = [];
    if (text) target.push({t: "p", text});
  }

  function push(block) { if (!inlineOnly) target.push(block); }

  function scoped(work) {
    const saved = [target, inline, inlineOnly];
    target = []; inline = []; inlineOnly = 0;
    work();
    flush();
    const blocks = target;
    target = saved[0]; inline = saved[1]; inlineOnly = saved[2];
    return blocks;
  }

  // What an element says as one line, and the space, if any, at each end of it. The space in
  // "<a>1. </a><a>Introduction</a>" is inside the first link, and still separates two words.
  function inlinePartsOf(el) {
    const saved = [inline, inlineOnly];
    inline = []; inlineOnly = saved[1] + 1;
    walkChildren(el);
    const raw = inline.join("");
    inline = saved[0]; inlineOnly = saved[1];
    return {text: tidy(raw).replace(/\n/g, " "),
      lead: raw !== raw.trimStart() ? " " : "", trail: raw !== raw.trimEnd() ? " " : ""};
  }

  const inlineOf = (el) => inlinePartsOf(el).text;

  function addText(node) {
    const value = node.nodeValue;
    if (!value) return;
    if (value.trim()) {
      const parent = parentOf(node);
      const reason = parent && parent.nodeType === 1 ? textHiddenReason(parent) : null;
      if (reason) { noteHidden(reason, clean(value)); return; }
    }
    inline.push(squash(value));
  }

  function walkChildren(node) {
    for (const child of Array.from(node.childNodes)) walk(child);
  }

  function isPageChrome(el, tag, cs) {
    if (opt.full) return false;
    const role = el.getAttribute("role");
    if (tag === "NAV" || tag === "ASIDE" || (role && CHROME_ROLES.has(role))) return true;
    if (tag === "FOOTER" && !el.closest("article")) return true;
    if (tag === "HEADER" && !el.closest("article, main, section, [role='main']")) return true;
    if (cs.position === "fixed" || cs.position === "sticky") {
      const box = el.getBoundingClientRect();
      const view = el.ownerDocument.defaultView || window;
      if (box.width * box.height < 0.5 * view.innerWidth * view.innerHeight) return true;
    }
    return false;
  }

  function listBlock(el) {
    const items = [];
    for (const item of Array.from(el.children)) {
      if (item.tagName !== "LI" || !enter(item)) continue;
      const blocks = scoped(() => walkChildren(item));
      let text = "";
      if (blocks.length && blocks[0].t === "p") text = blocks.shift().text;
      if (text || blocks.length) items.push({text, blocks});
    }
    return items.length ? {t: "list", ordered: el.tagName === "OL", items} : null;
  }

  const MAX_TABLE_ROWS = 2000;
  let tableCount = 0;

  function tableBlock(el) {
    const role = el.getAttribute("role");
    if (role === "presentation" || role === "none") return null;
    const rows = Array.from(el.rows).filter((row) => styleOf(row).display !== "none");
    if (rows.length < 2) return null;
    let widest = 0;
    let header = null;
    const body = [];
    for (const row of rows.slice(0, MAX_TABLE_ROWS)) {
      const cells = [];
      for (const cell of Array.from(row.cells)) {
        if (cell.querySelector("table") || plainText(cell, 1200).length > 1000) return null;
        cells.push(inlineOf(cell).replace(/\|/g, "\\|"));
        for (let extra = 1; extra < (cell.colSpan || 1); extra++) cells.push("");
      }
      widest = Math.max(widest, cells.length);
      const heading = row.cells.length > 0 && Array.from(row.cells).every((cell) => cell.tagName === "TH");
      if (!header && !body.length && (heading || row.parentElement.tagName === "THEAD")) header = cells;
      else body.push(cells);
    }
    if (widest < 2) return null;
    tableCount += 1;
    return {t: "table", n: tableCount, header, rows: body,
      caption: el.caption ? clean(el.caption.textContent) : "", truncated: rows.length > MAX_TABLE_ROWS};
  }

  function walk(node) {
    if (node.nodeType === 3) { addText(node); return; }
    if (node.nodeType !== 1) return;
    const el = node;
    const tag = el.tagName.toUpperCase();
    if (SKIP.has(tag) || el.namespaceURI === SVG_NS) return;
    const cs = enter(el);
    if (!cs) return;
    if (isPageChrome(el, tag, cs)) return;

    if (el.getAttribute("role") === "heading" || /^H[1-6]$/.test(tag)) {
      flush();
      const level = /^H[1-6]$/.test(tag) ? Number(tag[1]) : Number(el.getAttribute("aria-level")) || 2;
      const text = inlineOf(el);
      if (text) push({t: "h", n: Math.min(Math.max(level, 1), 6), text});
      return;
    }
    switch (tag) {
      case "BR": inline.push("\n"); return;
      case "HR": flush(); push({t: "hr"}); return;
      case "IMG": { const token = imageToken(el); if (token) inline.push(" " + token + " "); return; }
      case "PRE": {
        flush();
        const code = el.querySelector("code") || el;
        const hint = /(?:language|lang|highlight-source)-([\w+#.-]+)/.exec((el.className || "") + " " + (code.className || ""));
        const text = el.textContent.replace(/\s+$/, "").slice(0, 200000);
        if (text.trim()) push({t: "code", lang: hint ? hint[1] : "", text});
        return;
      }
      case "BLOCKQUOTE": { flush(); const blocks = scoped(() => walkChildren(el)); if (blocks.length) push({t: "quote", blocks}); return; }
      case "UL": case "OL": { flush(); const block = listBlock(el); if (block) push(block); return; }
      case "TABLE": {
        flush();
        const block = inlineOnly ? null : tableBlock(el);
        if (block) push(block); else { walkChildren(el); flush(); }
        return;
      }
      case "A": {
        const href = el.getAttribute("href");
        if (!href) { walkChildren(el); return; }
        if (!inlineOnly && el.querySelector("h1,h2,h3,h4,h5,h6,p,div,li,table,ul,ol,section,article")) {
          flush();
          const start = target.length;
          walkChildren(el);
          flush();
          const first = target.slice(start).find((block) => (block.t === "p" || block.t === "h") && block.text);
          const id = registerLink(el, first ? first.text : clean(el.textContent), "main");
          if (first && id) first.text = "[" + first.text + "][" + id + "]";
          return;
        }
        const said = inlinePartsOf(el);
        const text = said.text || clean(el.getAttribute("aria-label") || el.getAttribute("title") || "");
        if (!text) { inline.push(said.lead || said.trail); return; }
        if (/^(mailto|tel):/i.test(href)) { inline.push(said.lead + "[" + text + "](" + href + ")" + said.trail); return; }
        const id = registerLink(el, text.replace(/!\[[^\]]*\]\[M\d+\]/g, "").trim() || text, "main");
        inline.push(said.lead + (id ? "[" + text + "][" + id + "]" : text) + said.trail);
        return;
      }
      case "FORM": {
        flush();
        const id = formIds.get(el);
        if (id) push({t: "form", id});
        if (el.querySelectorAll("p, h1, h2, h3, h4, li").length >= 3) { walkChildren(el); flush(); }
        return;
      }
      case "IFRAME": {
        flush();
        let doc = null;
        try { doc = el.contentDocument; } catch (error) { doc = null; }
        if (doc && doc.body) { walkChildren(doc.body); flush(); return; }
        const src = el.getAttribute("src") || "";
        if (/^https?:/.test(el.src || "")) push({t: "embed", kind: "iframe", src: el.src, title: clean(el.getAttribute("title"))});
        else if (src) push({t: "embed", kind: "iframe", src, title: clean(el.getAttribute("title"))});
        return;
      }
      case "VIDEO": case "AUDIO": {
        flush();
        const src = el.currentSrc || el.getAttribute("src") || "";
        if (src) push({t: "embed", kind: tag.toLowerCase(), src, title: clean(el.getAttribute("title") || el.getAttribute("aria-label"))});
        return;
      }
      case "SLOT": {
        const assigned = el.assignedNodes ? el.assignedNodes({flatten: true}) : [];
        if (assigned.length) { for (const child of assigned) walk(child); } else walkChildren(el);
        return;
      }
      case "DT": { flush(); inline.push("**"); walkChildren(el); inline.push("**"); flush(); return; }
      default: break;
    }
    const wrap = WRAP[tag];
    if (wrap) {
      const said = inlinePartsOf(el);
      inline.push(said.text ? said.lead + wrap + said.text + wrap + said.trail : said.lead || said.trail);
      return;
    }
    const source = el.shadowRoot || el;
    if (cs.display.startsWith("inline") || cs.display === "contents") { walkChildren(source); return; }
    flush();
    walkChildren(source);
    flush();
  }

  function pickRoot() {
    const body = document.body;
    if (opt.full || !body) return body;
    const total = body.textContent.length || 1;
    const main = Array.from(document.querySelectorAll('main, [role="main"]')).filter(rendered)
      .sort((a, b) => b.textContent.length - a.textContent.length)[0];
    if (main && main.textContent.length >= 0.3 * total) return main;
    const articles = Array.from(document.querySelectorAll("article")).filter(rendered);
    if (articles.length === 1 && articles[0].textContent.length >= 0.5 * total) return articles[0];
    return body;
  }

  // ---- repeated structures: lists of things, and discussions ----------------------------------
  //
  // A run of siblings built the same way (the same tag and classes, or the same short pattern of
  // them repeating) is a list of records. Each record gets its title, link, author, time, text
  // and any short labelled values. Records with authors but no titles are a discussion: their
  // reply level comes from DOM nesting or, failing that, from how far each one is indented.

  const VARIABLE_CLASS = /\d|^(?:active|selected|current|first|last|odd|even|open|closed|collapsed|expanded|new|unread|read|highlight(?:ed)?|hidden|visible|is-.*|has-.*|js-.*)$/i;
  const UTILITY_CLASS = /^(?:text|font|bg|flex|grid|inline|block|items|justify|rounded|border|shadow|truncate|uppercase|lowercase|capitalize|leading|tracking|whitespace|overflow|relative|absolute|float|clear|container|row|col|cell|wrapper|inner|outer|left|right|center|small|large|bold|muted|link|btn|button|icon)(?:-.*)?$/i;
  const NOT_A_RECORD = new Set(["P", "BR", "HR", "H1", "H2", "H3", "H4", "H5", "H6", "SPAN", "A", "IMG",
    "B", "I", "EM", "STRONG", "SMALL", "LABEL", "CODE", "PRE", "TD", "TH", "THEAD", "TBODY", "TFOOT",
    "COL", "COLGROUP", "FORM", "TABLE", "UL", "OL", "IFRAME"]);
  const LOOSE_TAGS = new Set(["DIV", "SECTION"]);
  const PAGE_CHROME = 'nav, aside, [role="navigation"], [role="complementary"], [role="banner"], [role="contentinfo"], [role="search"]';
  const AUTHOR = '[rel~="author"], [itemprop~="author"], [class*="author" i], [class*="byline" i], '
    + '[class*="username" i], [class*="user-name" i], [class*="hnuser" i], [class*="poster" i], '
    + 'a[href*="user?id="], a[href*="/user/"], a[href*="/users/"], a[href*="/u/"], a[href*="/profile/"], a[href*="/member/"]';
  const TIME_CLASS = /(?:^|[\s_-])(?:age|date|time|timestamp|posted|published|datetime)(?:$|[\s_-])/i;
  const DATE_LIKE = /^\d{4}-\d{2}-\d{2}/;
  const RECORD_KEYS = new Set(["n", "level", "parent", "title", "url", "author", "time", "text", "image"]);
  const MAX_RECORDS = 500;

  function signature(el) {
    const classes = Array.from(el.classList).filter((name) => !VARIABLE_CLASS.test(name)).sort().slice(0, 3);
    return el.tagName.toUpperCase() + (classes.length ? "." + classes.join(".") : "");
  }

  const besideContent = (el) => !opt.full && !!el.closest(PAGE_CHROME);
  const tagOf = (sig) => sig.split(".")[0];

  // Runs of children that repeat with a period of one, two or three elements.
  function repeatingRuns(parent) {
    const children = Array.from(parent.children)
      .filter((el) => !SKIP.has(el.tagName.toUpperCase()) && rendered(el));
    const sigs = children.map(signature);
    const runs = [];
    for (let period = 1; period <= 3; period++) {
      let streak = -1;
      for (let i = period; i <= children.length; i++) {
        if (i < children.length && sigs[i] === sigs[i - period]) { if (streak < 0) streak = i; continue; }
        if (streak < 0) continue;
        const first = streak - period;
        const count = Math.floor((i - first) / period);
        streak = -1;
        const pattern = sigs.slice(first, first + period);
        if (period > 1 && new Set(pattern).size === 1) continue;
        if (pattern.every((sig) => NOT_A_RECORD.has(tagOf(sig)))) continue;
        const loose = pattern.every((sig) => !sig.includes(".") && LOOSE_TAGS.has(tagOf(sig)));
        if (count < (loose ? 5 : 3)) continue;
        if (tagOf(pattern[0]) === "TR") {
          const table = parent.closest("table");
          if (table && table.querySelector("th")) continue;  // a data table: it becomes CSV instead
        }
        const units = [];
        for (let k = 0; k < count; k++) units.push(children.slice(first + k * period, first + (k + 1) * period));
        runs.push({period, pattern, units});
      }
    }
    return runs;
  }

  function leftEdge(textNode) {
    const range = textNode.ownerDocument.createRange();
    range.selectNodeContents(textNode);
    const box = range.getBoundingClientRect();
    return box.width || box.height ? box.left + (textNode.ownerDocument.defaultView || window).scrollX : null;
  }

  function labelKey(el) {
    const prop = clean(el.getAttribute("itemprop"));
    const names = prop ? [prop] : Array.from(el.classList)
      .filter((name) => !VARIABLE_CLASS.test(name) && !UTILITY_CLASS.test(name) && name.length >= 3 && name.length <= 24);
    return names.length ? names[0].toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") : "";
  }

  // Everything one record says, read once: its visible text in order, and where the title,
  // author, time, picture and labelled values are. Nested records are left for their own turn.
  function describeUnit(els, unitSet) {
    const info = {texts: [], pieces: 0, links: [], spans: [], sizes: new Map(), heading: null,
      author: "", authorEl: null, time: "", timeEl: null, image: "", labelled: [], left: null};

    function visit(el, top, depth) {
      if (!top && unitSet.has(el)) return 0;
      const tag = el.tagName.toUpperCase();
      if (el.namespaceURI === SVG_NS) return 0;
      if (tag === "IMG") {
        const src = el.currentSrc || el.src || "";
        const box = el.getBoundingClientRect();
        // Spacers, bullets and icons are not the record's picture.
        if (!info.image && /^https?:/.test(src) && box.width >= 48 && box.height >= 48) info.image = src;
        return 0;
      }
      if (SKIP.has(tag)) return 0;
      const cs = styleOf(el);
      if (boxHiddenReason(el, cs)) return 0;
      const start = info.texts.length;
      let own = 0;
      let total = 0;
      for (const child of Array.from((el.shadowRoot || el).childNodes)) {
        if (child.nodeType === 3) {
          const value = clean(child.nodeValue);
          if (!value || textHiddenReason(el)) continue;
          if (info.left === null) info.left = leftEdge(child);
          info.texts.push(value);
          own += value.length;
        } else if (child.nodeType === 1) total += visit(child, false, depth + 1);
      }
      total += own;
      if (!total) return 0;
      const end = info.texts.length;
      const text = () => info.texts.slice(start, end).join(" ");
      const size = parseFloat(cs.fontSize) || 0;
      if (own) {
        info.pieces += 1;
        info.sizes.set(size, (info.sizes.get(size) || 0) + own);
      }
      info.spans.push({start, end, total, depth});
      // A labelled value is a short element that holds its text itself, not a wrapper of others.
      const key = total <= 80 && own >= 0.5 * total ? labelKey(el) : "";
      if (!info.heading && (/^H[1-6]$/.test(tag) || el.getAttribute("role") === "heading"
          || (total <= 300 && /^(?:title|headline|name|subject)$/.test(key)))) {
        info.heading = {start, end, text: text()};
      } else if (key && !RECORD_KEYS.has(key)) info.labelled.push([key, text()]);
      if (tag === "A" && /^https?:/.test(el.href || "")) info.links.push({start, end, text: text(), url: el.href, el, size});
      if (!info.time && tag === "TIME") {
        info.time = clean(el.getAttribute("datetime")) || text();
        info.timeEl = el;
      } else if (!info.time && total <= 40 && TIME_CLASS.test(el.getAttribute("class") || "")) {
        const hint = clean(el.getAttribute("title") || el.getAttribute("datetime"));
        info.time = DATE_LIKE.test(hint) ? hint.split(" ")[0] : text();
        info.timeEl = el;
      }
      if (!info.author && total <= 60 && el.matches(AUTHOR) && !el.querySelector(AUTHOR)) {
        info.author = text();
        info.authorEl = el;
      }
      return total;
    }

    info.total = els.reduce((sum, el) => sum + visit(el, true, 0), 0);
    return info;
  }

  function titleOf(info) {
    const within = (link, el) => !!el && (el.contains(link.el) || link.el.contains(el));
    if (info.heading) {
      const link = info.links.find((item) => item.start < info.heading.end && item.end > info.heading.start);
      return {title: info.heading.text, url: link ? link.url : ""};
    }
    // Without a heading, the title is a link near the start that either makes up much of the
    // record or is set larger than the rest of it.
    let common = 0;
    for (const [size, chars] of info.sizes) if (chars > (info.sizes.get(common) || 0)) common = size;
    for (const link of info.links) {
      if (link.text.length < 3 || within(link, info.authorEl) || within(link, info.timeEl)) continue;
      const before = info.texts.slice(0, link.start).join(" ").length;
      if (before > 40) break;
      if (link.text.length >= 0.25 * info.total || link.size > common + 0.5) return {title: link.text, url: link.url};
    }
    return {title: "", url: ""};
  }

  // The deepest element holding most of the record's text: the post without its byline, the
  // card's description without its price. ``inner`` asks for "" when no such element stands out.
  function bodyOf(info, inner) {
    let best = {start: 0, end: info.texts.length, depth: 0};
    for (const span of info.spans) {
      if (span.total >= 0.6 * info.total && span.depth > best.depth) best = span;
    }
    if (inner && best.depth < 1) return "";
    return info.texts.slice(best.start, best.end).join(" ");
  }

  function collectRecords(root) {
    const rootText = (root.textContent || "").length || 1;
    const candidates = new Map();
    const parents = [root, ...Array.from(root.querySelectorAll("*")).slice(0, 20000)];
    parents.forEach((parent, index) => {
      if (parent.children.length < 3 || !rendered(parent) || besideContent(parent)) return;
      for (const run of repeatingRuns(parent)) {
        const shared = run.pattern.some((sig) => sig.includes("."));
        const key = run.period + ":" + run.pattern.join("+") + (shared ? "" : "@" + index);
        const known = candidates.get(key);
        if (known) known.units.push(...run.units);
        else candidates.set(key, {period: run.period, pattern: run.pattern, shared, units: run.units});
      }
    });

    const ranked = [];
    for (const candidate of candidates.values()) {
      if (candidate.period === 1 && candidate.shared) {
        // The same kind of element anywhere on the page, so a lone reply is found as well.
        const sig = candidate.pattern[0];
        candidate.units = Array.from(root.getElementsByTagName(tagOf(sig)))
          .filter((el) => signature(el) === sig && rendered(el) && !besideContent(el)).map((el) => [el]);
      }
      const unitSet = new Set(candidate.units.flat());
      candidate.unitSet = unitSet;
      candidate.depths = candidate.units.map((unit) => {
        let depth = 0;
        for (let up = parentOf(unit[0]); up && up !== root; up = parentOf(up)) if (unitSet.has(up)) depth += 1;
        return depth;
      });
      const covered = candidate.units.reduce((sum, unit, index) => candidate.depths[index] ? sum
        : sum + unit.reduce((chars, el) => chars + (el.textContent || "").length, 0), 0);
      const share = covered / rootText;
      if (share >= 0.25 || (candidate.units.length >= 8 && share >= 0.1)) {
        ranked.push({candidate, score: share * Math.log2(1 + candidate.units.length)});
      }
    }
    ranked.sort((a, b) => b.score - a.score);

    for (const {candidate} of ranked.slice(0, 3)) {
      const units = candidate.units.slice(0, MAX_RECORDS);
      const infos = units.map((unit) => describeUnit(unit, candidate.unitSet));
      const rich = infos.filter((info) => info.pieces >= 2
        && (info.links.length || info.author || info.time || info.heading || info.image)).length;
      if (rich < 0.6 * infos.length) continue;
      return buildRecords(candidate, infos);
    }
    return null;
  }

  function buildRecords(candidate, infos) {
    const titles = infos.map(titleOf);
    const authored = infos.filter((info) => info.author).length;
    const titled = titles.filter((found) => found.title).length;
    const thread = authored >= 0.5 * infos.length && titled < 0.5 * infos.length;

    let levels = candidate.depths.slice(0, infos.length);
    if (thread && !levels.some(Boolean)) {
      const lefts = infos.map((info) => info.left).filter((left) => left !== null).sort((a, b) => a - b);
      const steps = [];
      for (const left of lefts) if (!steps.length || left - steps[steps.length - 1] > 8) steps.push(left);
      if (steps.length > 1 && steps.length <= 30) {
        levels = infos.map((info) => {
          if (info.left === null) return 0;
          let level = 0;
          while (level + 1 < steps.length && info.left >= steps[level + 1] - 1) level += 1;
          return level;
        });
      }
    }

    // A titled record keeps only a description that stands apart; anything else keeps it all.
    const bodies = infos.map((info, index) => bodyOf(info, !thread && !!titles[index].title).slice(0, 4000));

    // Keep a labelled value only if most records have it and it tells them apart.
    const seen = new Map();
    infos.forEach((info, index) => {
      const mine = new Map();
      const said = new Set([titles[index].title, info.author, info.time, bodies[index]]);
      for (const [key, value] of info.labelled) {
        if (!mine.has(key) && !said.has(value)) mine.set(key, value);
      }
      info.values = mine;
      for (const [key, value] of mine) {
        if (!seen.has(key)) seen.set(key, {count: 0, values: new Set()});
        seen.get(key).count += 1;
        seen.get(key).values.add(value);
      }
    });
    const keys = Array.from(seen.entries())
      .filter(([, use]) => use.count >= 0.5 * infos.length && use.values.size > 1)
      .sort((a, b) => b[1].count - a[1].count).slice(0, 8).map(([key]) => key);

    const lastAt = [];
    const items = infos.map((info, index) => {
      const item = {n: index + 1};
      if (thread) {
        const level = levels[index] || 0;
        item.level = level;
        if (level > 0 && lastAt[level - 1]) item.parent = lastAt[level - 1];
        lastAt[level] = index + 1;
        lastAt.length = level + 1;
      } else if (titles[index].title) {
        item.title = titles[index].title.slice(0, 300);
        if (titles[index].url) item.url = titles[index].url;
      }
      if (info.author) item.author = info.author;
      if (info.time) item.time = info.time;
      if (bodies[index] && bodies[index] !== item.title) item.text = bodies[index];
      if (info.image) item.image = info.image;
      for (const key of keys) if (info.values.has(key)) item[key] = info.values.get(key);
      return item;
    });
    return {kind: thread ? "thread" : "list", total: candidate.units.length, items};
  }

  const meta = (selector) => {
    const node = document.querySelector(selector);
    return clean(node ? (node.getAttribute("content") || node.getAttribute("href") || node.getAttribute("datetime") || "") : "");
  };

  // An address the page states about itself, in full. One that is not on the web, or cannot be
  // read as an address at all, is no answer.
  const webAddress = (raw) => {
    if (!raw) return "";
    try {
      const url = new URL(raw, document.baseURI);
      return url.protocol === "http:" || url.protocol === "https:" ? url.href : "";
    } catch (error) { return ""; }
  };

  collectForms();
  collectActions();
  const root = pickRoot();
  const blocks = root ? scoped(() => walkChildren(root)) : [];
  const records = root ? collectRecords(root) : null;

  for (const a of Array.from(document.querySelectorAll("a[href]"))) {
    registerLink(a, clean(a.textContent || a.getAttribute("aria-label") || "").slice(0, 200), "nav");
  }

  const firstHeading = blocks.find((block) => block.t === "h");
  globalThis.__jiaoduan = live;

  return {
    url: location.href,
    title: clean(document.title) || meta('meta[property="og:title"]') || (firstHeading ? firstHeading.text : ""),
    lang: clean(document.documentElement.getAttribute("lang")),
    description: meta('meta[name="description"]') || meta('meta[property="og:description"]'),
    canonical: webAddress(meta('link[rel="canonical"]')),
    author: meta('meta[name="author"]') || meta('meta[property="article:author"]'),
    published: meta('meta[property="article:published_time"]') || meta("time[datetime]"),
    site: meta('meta[property="og:site_name"]'),
    robots: meta('meta[name="robots"]').toLowerCase(),
    root: root === document.body ? "body" : (root ? root.tagName.toLowerCase() : ""),
    blocks, links, media, forms, actions, hidden, hiddenCount, records,
    jsonld: Array.from(document.querySelectorAll('script[type="application/ld+json"]')).slice(0, 5)
      .map((node) => node.textContent.slice(0, 20000)),
  };
})
