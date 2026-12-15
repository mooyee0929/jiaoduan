"""The page extractor, without a browser.

A port of ``extract/inpage.js`` to the tree in ``dom.py``. It returns the same plain data, in
the same order, so everything after it (Markdown, the page files, the index) cannot tell which
of the two read the page. Where the original asks the browser how an element is laid out, this
one reads the page's own styles (``css.py``) and otherwise takes the element to be shown.

What it cannot do, the caller has to decide about: nothing a script would add is here, and text
hidden by a linked stylesheet is not known to be hidden.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from jiaoduan.reading.direct.css import Style, Styles
from jiaoduan.reading.direct.dom import Document, Element, Text, tagged
from jiaoduan.reading.direct.records import collect_records
from jiaoduan.reading.direct.util import (
    SKIP,
    absolute,
    clean,
    first_of,
    has_role,
    integer,
    squash,
    text_without,
    trim,
    trim_end,
)

Block = dict[str, Any]

MAX_HIDDEN = 200
MAX_LINKS = 3000
MAX_ACTIONS = 200
MAX_TABLE_ROWS = 2000

_CHROME_ROLES = ("navigation", "banner", "contentinfo", "complementary", "search")
_WRAP = {
    "STRONG": "**", "B": "**", "EM": "*", "I": "*", "CODE": "`", "KBD": "`", "SAMP": "`",
    "TT": "`", "DEL": "~~", "S": "~~", "STRIKE": "~~",
}
_HEADINGS = frozenset({"H1", "H2", "H3", "H4", "H5", "H6"})
_BLOCKS_IN_A_LINK = frozenset({
    "H1", "H2", "H3", "H4", "H5", "H6", "P", "DIV", "LI", "TABLE", "UL", "OL", "SECTION",
    "ARTICLE",
})
_NOT_LABEL_TEXT = frozenset({"INPUT", "SELECT", "TEXTAREA", "BUTTON", "SCRIPT", "STYLE"})
_LABELABLE = frozenset({"BUTTON", "INPUT", "METER", "OUTPUT", "PROGRESS", "SELECT", "TEXTAREA"})
_LISTED = frozenset({"BUTTON", "FIELDSET", "INPUT", "OBJECT", "OUTPUT", "SELECT", "TEXTAREA"})
_FIELD_TAGS = frozenset({"INPUT", "SELECT", "TEXTAREA"})
_INPUT_TYPES = frozenset({
    "hidden", "text", "search", "tel", "url", "email", "password", "date", "month", "week",
    "time", "datetime-local", "number", "range", "color", "checkbox", "radio", "file", "submit",
    "image", "reset", "button",
})
_NOT_FIELDS = frozenset({"hidden", "submit", "button", "image", "reset"})
_STATES = ("aria-expanded", "aria-pressed", "aria-selected", "aria-checked")
_NOT_SOURCE_TEXT = frozenset({"NOSCRIPT", "TEMPLATE"})
_LANGUAGE = re.compile(r"(?:language|lang|highlight-source)-([A-Za-z0-9_+#.-]+)")
_IMAGE_TOKEN = re.compile(r"!\[[^\]]*\]\[M\d+\]")
_KEY_JUNK = re.compile(r"[\W_]+")
_NOFOLLOW = re.compile(r"\bnofollow\b", re.I)
_NOT_WEB = re.compile(r"(?:mailto|tel):", re.I)
_BLANK_LINES = re.compile(r"\n{2,}")


def _tidy(text: str) -> str:
    lines = (squash(line).strip(" ") for line in text.split("\n"))
    return _BLANK_LINES.sub("\n", "\n".join(lines)).strip(" \n")


def _states_a_size(image: Element, side: str) -> int:
    """The width or height an image is given in pixels, or a large number when it says none."""
    stated = (image.get(side) or "").strip()
    return int(stated) if stated.isascii() and stated.isdigit() else 1 << 30


def _input_type(element: Element) -> str:
    kind = (element.get("type") or "").lower()
    return kind if kind in _INPUT_TYPES else "text"


def _is_submit(element: Element) -> bool:
    if element.tag == "BUTTON":
        return (element.get("type") or "").lower() not in ("reset", "button")
    return element.tag == "INPUT" and _input_type(element) in ("submit", "image")


def _submits_a_form(element: Element) -> bool:
    kind = element.get("type")
    if element.tag == "BUTTON":
        return kind is None or kind.lower() == "submit"
    return element.tag == "INPUT" and (kind or "").lower() in ("submit", "image")


def _is_labelable(element: Element) -> bool:
    return element.tag in _LABELABLE and not (
        element.tag == "INPUT" and _input_type(element) == "hidden"
    )


def _marked_editable(element: Element) -> bool:
    return element.get("contenteditable") in ("", "true")


def _content_editable(element: Element) -> bool:
    holder = element.closest(lambda node: node.has("contenteditable"))
    return holder is not None and (holder.get("contenteditable") or "").lower() in (
        "", "true", "plaintext-only",
    )


def _presses(element: Element) -> bool:
    """Whether an element is something a person presses: a button, a tab, a menu item."""
    if element.tag in ("BUTTON", "SUMMARY"):
        return True
    if element.tag == "INPUT" and (element.get("type") or "").lower() in ("button", "submit"):
        return True
    return has_role(element, "button", "tab", "menuitem", "switch")


def _in_chrome(element: Element) -> bool:
    return element.closest(
        lambda node: node.tag in ("NAV", "HEADER", "FOOTER", "ASIDE")
        or has_role(node, "navigation", "banner", "contentinfo")
    ) is not None


def _column_span(cell: Element) -> int:
    span = integer(cell.get("colspan"))
    return span if 1 <= span <= 1000 else 1


def _rows(table: Element) -> list[Element]:
    """A table's own rows in the order a browser lists them: head, bodies, foot."""
    head: list[Element] = []
    body: list[Element] = []
    foot: list[Element] = []
    for child in table.elements():
        if child.tag == "TR":
            body.append(child)
        elif child.tag in ("THEAD", "TBODY", "TFOOT"):
            section = head if child.tag == "THEAD" else foot if child.tag == "TFOOT" else body
            section.extend(row for row in child.elements() if row.tag == "TR")
    return head + body + foot


def _selected(select: Element, options: list[Element]) -> list[str]:
    marked = [option for option in options if option.has("selected")]
    if select.has("multiple"):
        chosen = marked
    elif marked:
        chosen = marked[-1:]
    else:
        chosen = [option for option in options if not option.has("disabled")][:1]
    return [clean(option.text_content()) for option in chosen]


class _Extractor:
    def __init__(self, document: Document, full: bool) -> None:
        self.document = document
        self.full = full
        self.styles = Styles(document)
        self.base = document.base_url
        self.here = absolute(document.url, document.url) or document.url
        self.everything = list(document.root.descendants())
        self.body_chars = document.body_text_length() or 1
        self.hidden: list[dict[str, str]] = []
        self.hidden_count = 0
        self.links: list[dict[str, Any]] = []
        self.link_index: dict[str, int] = {}
        self.media: list[dict[str, Any]] = []
        self.media_index: dict[str, int] = {}
        self.forms: list[dict[str, Any]] = []
        self.actions: list[dict[str, Any]] = []
        self.form_ids: dict[int, str] = {}
        self.target: list[Block] = []
        self.inline: list[str] = []
        self.inline_only = 0
        self.tables = 0
        self.labels: dict[int, list[Element]] = {}
        for label in self.everything:
            if label.tag != "LABEL":
                continue
            named = label.get("for")
            control = (
                document.by_id.get(named) if named is not None else label.find(_is_labelable)
            )
            if control is not None and _is_labelable(control):
                self.labels.setdefault(id(control), []).append(label)

    def rendered(self, element: Element) -> bool:
        return self.styles.of(element).shown

    # ---- what a person cannot see --------------------------------------------------------

    def plain_text(self, element: Element, limit: int) -> str:
        pieces: list[str] = []
        length = 0
        stack: list[Element | Text] = list(reversed(element.children))
        while stack and length < limit * 2:
            node = stack.pop()
            if isinstance(node, Element):
                if node.tag not in _NOT_SOURCE_TEXT:
                    stack.extend(reversed(node.children))
                continue
            if node.parent.tag in SKIP and node.parent.tag not in ("BUTTON", "OPTION"):
                continue
            pieces.append(node.value + " ")
            length += len(node.value) + 1
        return clean("".join(pieces))[:limit]

    def note_hidden(self, why: str, text: str) -> None:
        if not text:
            return
        self.hidden_count += 1
        if len(self.hidden) < MAX_HIDDEN:
            self.hidden.append({"why": why, "text": text[:400]})

    def enter(self, element: Element) -> Style | None:
        """The element's style, or None when it is hidden and has been recorded as such."""
        style = self.styles.of(element)
        if style.hidden:
            self.note_hidden(style.hidden, self.plain_text(element, 400))
            return None
        return style

    # ---- links and media -----------------------------------------------------------------

    def register_link(self, anchor: Element, text: str, area: str) -> str | None:
        raw = anchor.get("href") or ""
        url = absolute(self.base, raw)
        if url is None or (raw.startswith("#") and url == self.here):
            return None
        index = self.link_index.get(url)
        if index is None:
            if len(self.links) >= MAX_LINKS:
                return None
            index = len(self.links)
            self.link_index[url] = index
            self.links.append({
                "id": f"L{index + 1}", "url": url, "text": text[:200], "area": area,
                "nofollow": bool(_NOFOLLOW.search(anchor.get("rel") or "")),
            })
        else:
            known = self.links[index]
            if not known["text"] and text:
                known["text"] = text[:200]
            if area == "main":
                known["area"] = "main"
        return f"L{index + 1}"

    def image_token(self, image: Element) -> str:
        source = image.get("src") or ""
        if not source:
            source = (image.get("srcset") or "").strip().split(" ")[0].rstrip(",")
        if not source or source.startswith("data:"):
            source = first_of(
                image.get("data-src"), image.get("data-lazy-src"), image.get("data-original")
            )
        alt = clean(first_of(image.get("alt"), image.get("title")))
        width = integer(image.get("width"))
        height = integer(image.get("height"))
        if not source or source.startswith("data:"):
            return alt
        # An icon, a spacer or a tracking pixel. Only the size the page states can be known
        # here, and one side stated as small is enough: "0" is how a spacer says no width.
        if any(_states_a_size(image, side) < 48 for side in ("width", "height")):
            return alt
        url = absolute(self.base, source, keep_fragment=True)
        if url is None:
            return alt
        index = self.media_index.get(url)
        if index is None:
            index = len(self.media)
            self.media_index[url] = index
            self.media.append({
                "id": f"M{index + 1}", "url": url, "alt": alt, "width": width, "height": height,
            })
        return f"![{alt.replace('[', '').replace(']', '')}][M{index + 1}]"

    # ---- forms and buttons ---------------------------------------------------------------

    def by_ids(self, element: Element, attribute: str) -> str:
        ids = element.get(attribute)
        if not ids:
            return ""
        named = (self.document.by_id.get(name) for name in ids.split())
        return clean(" ".join(node.text_content() if node is not None else "" for node in named))

    def label_of(self, element: Element) -> str:
        aria = clean(element.get("aria-label"))
        if aria:
            return aria
        referenced = self.by_ids(element, "aria-labelledby")
        if referenced:
            return referenced
        labels = self.labels.get(id(element))
        if labels:
            text = clean(" ".join(clean(text_without(label, _NOT_LABEL_TEXT)) for label in labels))
            if text:
                return text
        wrapper = element.closest(tagged("LABEL"))
        if wrapper is not None:
            text = clean(text_without(wrapper, _NOT_LABEL_TEXT))
            if text:
                return text
        return clean(first_of(
            element.get("placeholder"), element.get("title"), element.get("name"), element.id
        ))

    def group_label(self, element: Element) -> str:
        group = element.closest(
            lambda node: node.tag == "FIELDSET" or has_role(node, "radiogroup", "group")
        )
        if group is not None:
            legend = group.find(tagged("LEGEND"))
            text = clean(first_of(
                legend.text_content() if legend is not None else None, group.get("aria-label")
            )) or self.by_ids(group, "aria-labelledby")
            if text:
                return text
        return clean(element.get("name"))

    def button_name(self, element: Element) -> str:
        image = element.find(lambda node: node.tag == "IMG" and node.has("alt"))
        return clean(first_of(
            element.get("aria-label"),
            element.text_content(),
            element.get("value") if element.tag in ("BUTTON", "INPUT") else None,
            element.get("title"),
            image.get("alt") if image is not None else None,
        ))[:80]

    def fields_of(self, controls: list[Element]) -> list[dict[str, Any]]:
        fields: list[dict[str, Any]] = []
        groups: dict[str, dict[str, Any]] = {}
        used: set[str] = set()
        shared_names = Counter(
            control.get("name") for control in controls
            if control.tag == "INPUT" and _input_type(control) == "checkbox" and control.get("name")
        )

        def unique_key(raw: str) -> str:
            base = _KEY_JUNK.sub("_", clean(raw).lower()).strip("_")[:40] or "field"
            key = base
            number = 2
            while key in used:
                key = f"{base}_{number}"
                number += 1
            used.add(key)
            return key

        for control in controls:
            tag = control.tag
            editable = tag not in _FIELD_TAGS
            # A form also lists its fieldsets, buttons and outputs; only editable regions count.
            if editable and not _content_editable(control):
                continue
            if not editable and control.has("disabled"):
                continue
            if editable:
                kind = "richtext"
            elif tag == "INPUT":
                kind = (control.get("type") or "text").lower()
            else:
                kind = tag.lower()
            if kind in _NOT_FIELDS:
                continue
            if not self.rendered(control) and kind not in ("radio", "checkbox", "file"):
                continue
            name = control.get("name") or ""
            if kind == "radio" or (kind == "checkbox" and shared_names[name] > 1):
                group_key = f"{kind}:{name}"
                group = groups.get(group_key)
                if group is None:
                    group = {
                        "key": unique_key(name or self.label_of(control)),
                        "label": self.group_label(control),
                        "type": "radio" if kind == "radio" else "checkboxes",
                        "required": control.has("required"),
                        "options": [],
                        "value": "" if kind == "radio" else [],
                    }
                    groups[group_key] = group
                    fields.append(group)
                option = self.label_of(control) or control.attrs.get("value", "on")
                group["options"].append(option)
                if control.has("checked"):
                    if kind == "radio":
                        group["value"] = option
                    else:
                        group["value"].append(option)
                continue
            label = self.label_of(control)
            field: dict[str, Any] = {
                "key": unique_key(first_of(control.get("name"), control.id, label, kind)),
                "label": label,
                "type": kind,
                "required": control.has("required") or control.get("aria-required") == "true",
            }
            if tag == "SELECT":
                options = [node for node in control.descendants() if node.tag == "OPTION"]
                field["options"] = [clean(option.text_content()) for option in options[:300]]
                chosen = _selected(control, options)
                if control.has("multiple"):
                    field["type"] = "select-multiple"
                    field["value"] = chosen
                else:
                    field["value"] = chosen[0] if chosen else ""
            elif kind == "checkbox":
                field["value"] = control.has("checked")
            elif kind == "password":
                field["value"] = "(set)" if control.get("value") else ""
            elif kind == "file":
                field["value"] = ""
            elif editable:
                field["value"] = clean(control.text_content())[:200]
            elif tag == "TEXTAREA":
                field["value"] = control.text_content()
            else:
                field["value"] = control.get("value") or ""
            placeholder = clean(control.get("placeholder"))
            if placeholder and placeholder != label:
                field["placeholder"] = placeholder
            if (has_role(control, "combobox") or control.get("aria-autocomplete")
                    or control.get("aria-haspopup") == "listbox"):
                field["widget"] = "combobox"
            fields.append(field)
        return fields

    def form_name(self, form: Element) -> str:
        heading = form.find(tagged("LEGEND", "H1", "H2", "H3", "H4"))
        target = absolute(self.base, form.get("action") or "")
        return clean(first_of(
            form.get("aria-label"),
            self.by_ids(form, "aria-labelledby"),
            heading.text_content() if heading is not None else None,
            form.get("name"),
            form.id,
            urlsplit(target).path if target else None,
            "form",
        ))[:80]

    def _owner(self, control: Element) -> Element | None:
        """The form a control belongs to: the one it names, or else the one it sits in."""
        named = control.get("form")
        if named is not None and control.tag in _LISTED:
            form = self.document.by_id.get(named)
            return form if form is not None and form.tag == "FORM" else None
        return control.closest(tagged("FORM"))

    def collect_forms(self) -> None:
        owned: dict[int, list[Element]] = {}
        orphans: list[Element] = []
        for element in self.everything:
            field = element.tag in _FIELD_TAGS
            if not field and element.tag not in _LISTED and not _marked_editable(element):
                continue
            owner = self._owner(element) if element.tag in _LISTED else None
            if owner is not None:
                owned.setdefault(id(owner), []).append(element)
            elif (field or _marked_editable(element)) and element.closest(tagged("FORM")) is None:
                orphans.append(element)
        loose = self.fields_of(orphans)
        if loose:
            self.forms.append({
                "id": "F0", "name": "fields outside any form", "method": "", "action": "",
                "fields": loose, "submit": [],
            })
        count = 0
        for form in self.everything:
            if form.tag != "FORM":
                continue
            inside = list(form.descendants())
            controls = owned.get(id(form), []) + [node for node in inside if _marked_editable(node)]
            fields = self.fields_of(controls)
            submits = [
                node for node in inside
                if _submits_a_form(node) and self.rendered(node) and not node.has("disabled")
            ]
            if not fields and not submits:
                continue
            count += 1
            form_id = f"F{count}"
            self.form_ids[id(form)] = form_id
            stated = form.get("action") or ""
            self.forms.append({
                "id": form_id,
                "name": self.form_name(form),
                "method": (form.get("method") or "get").upper(),
                "action": absolute(self.base, stated, keep_fragment=bool(stated)) or "",
                "fields": fields,
                "submit": [self.button_name(node) for node in submits],
            })

    def collect_actions(self) -> None:
        seen: Counter[str] = Counter()
        for element in self.everything:
            if len(self.actions) >= MAX_ACTIONS:
                break
            if not _presses(element):
                continue
            if element.closest(tagged("FORM")) is not None and (
                _is_submit(element) or (element.tag == "BUTTON" and not element.has("type"))
            ):
                continue
            disabled = element.tag in ("BUTTON", "INPUT") and element.has("disabled")
            if not self.rendered(element) or disabled or element.get("aria-disabled") == "true":
                continue
            name = self.button_name(element)
            if not name:
                continue
            seen[name] += 1
            state = next(
                (f"{attribute[5:]}={element.get(attribute)}" for attribute in _STATES
                 if element.has(attribute)),
                None,
            )
            self.actions.append({
                "id": f"A{len(self.actions) + 1}",
                "kind": element.get("role") or element.tag.lower(),
                "name": name,
                "nth": seen[name],
                "area": "chrome" if _in_chrome(element) else "main",
                "state": state,
            })

    # ---- content -------------------------------------------------------------------------

    def flush(self) -> None:
        if self.inline_only:
            self.inline.append(" ")
            return
        text = _tidy("".join(self.inline))
        self.inline = []
        if text:
            self.target.append({"t": "p", "text": text})

    def push(self, block: Block) -> None:
        if not self.inline_only:
            self.target.append(block)

    def scoped(self, work: Callable[[], None]) -> list[Block]:
        """Run ``work`` and return the blocks it produced, leaving the outer ones untouched."""
        saved = (self.target, self.inline, self.inline_only)
        self.target, self.inline, self.inline_only = [], [], 0
        work()
        self.flush()
        blocks = self.target
        self.target, self.inline, self.inline_only = saved
        return blocks

    def blocks_of(self, element: Element) -> list[Block]:
        return self.scoped(lambda: self.walk_children(element))

    def inline_parts_of(self, element: Element) -> tuple[str, str, str]:
        """The element's contents as one line of inline Markdown, and the space, if any, at
        each end of them.

        The space in ``<a>1. </a><a>Introduction</a>`` is inside the first link, and still
        separates two words.
        """
        saved = (self.inline, self.inline_only)
        self.inline, self.inline_only = [], self.inline_only + 1
        self.walk_children(element)
        raw = "".join(self.inline)
        self.inline, self.inline_only = saved
        lead = " " if raw and not trim(raw[0]) else ""
        trail = " " if raw and not trim(raw[-1]) else ""
        return _tidy(raw).replace("\n", " "), lead, trail

    def inline_of(self, element: Element) -> str:
        """The element's contents as one line of inline Markdown."""
        return self.inline_parts_of(element)[0]

    def add_text(self, node: Text) -> None:
        if not node.value:
            return
        if trim(node.value):
            reason = self.styles.text_hidden(node.parent)
            if reason:
                self.note_hidden(reason, clean(node.value))
                return
        self.inline.append(squash(node.value))

    def walk_children(self, element: Element) -> None:
        for child in element.children:
            self.walk(child)

    def is_page_chrome(self, element: Element, style: Style) -> bool:
        if self.full:
            return False
        tag = element.tag
        if tag in ("NAV", "ASIDE") or has_role(element, *_CHROME_ROLES):
            return True
        if tag == "FOOTER" and element.closest(tagged("ARTICLE")) is None:
            return True
        if tag == "HEADER" and element.closest(
            lambda node: node.tag in ("ARTICLE", "MAIN", "SECTION") or has_role(node, "main")
        ) is None:
            return True
        # A bar pinned to the window is furniture, unless it holds most of the page.
        return (style.position in ("fixed", "sticky")
                and element.text_length() < 0.5 * self.body_chars)

    def list_block(self, element: Element) -> Block | None:
        items = []
        for item in element.elements():
            if item.tag != "LI" or self.enter(item) is None:
                continue
            blocks = self.blocks_of(item)
            text = ""
            if blocks and blocks[0].get("t") == "p":
                text = blocks.pop(0)["text"]
            if text or blocks:
                items.append({"text": text, "blocks": blocks})
        return {"t": "list", "ordered": element.tag == "OL", "items": items} if items else None

    def table_block(self, table: Element) -> Block | None:
        if has_role(table, "presentation", "none"):
            return None
        rows = [row for row in _rows(table) if self.styles.of(row).display != "none"]
        if len(rows) < 2:
            return None
        widest = 0
        header: list[str] | None = None
        body: list[list[str]] = []
        for row in rows[:MAX_TABLE_ROWS]:
            found = [cell for cell in row.elements() if cell.tag in ("TD", "TH")]
            cells: list[str] = []
            for cell in found:
                nested = cell.find(tagged("TABLE")) is not None
                if nested or len(self.plain_text(cell, 1200)) > 1000:
                    return None
                cells.append(self.inline_of(cell).replace("|", "\\|"))
                cells.extend([""] * (_column_span(cell) - 1))
            widest = max(widest, len(cells))
            heading = bool(found) and all(cell.tag == "TH" for cell in found)
            in_head = row.parent is not None and row.parent.tag == "THEAD"
            if header is None and not body and (heading or in_head):
                header = cells
            else:
                body.append(cells)
        if widest < 2:
            return None
        self.tables += 1
        caption = next((child for child in table.elements() if child.tag == "CAPTION"), None)
        return {
            "t": "table", "n": self.tables, "header": header, "rows": body,
            "caption": clean(caption.text_content()) if caption is not None else "",
            "truncated": len(rows) > MAX_TABLE_ROWS,
        }

    def _link(self, anchor: Element) -> None:
        href = anchor.get("href")
        if not href:
            self.walk_children(anchor)
            return
        holds_blocks = anchor.find(lambda node: node.tag in _BLOCKS_IN_A_LINK) is not None
        if not self.inline_only and holds_blocks:
            self.flush()
            start = len(self.target)
            self.walk_children(anchor)
            self.flush()
            first = next(
                (block for block in self.target[start:]
                 if block.get("t") in ("p", "h") and block.get("text")),
                None,
            )
            said = first["text"] if first is not None else clean(anchor.text_content())
            link = self.register_link(anchor, said, "main")
            if first is not None and link:
                first["text"] = f"[{first['text']}][{link}]"
            return
        said, lead, trail = self.inline_parts_of(anchor)
        text = said or clean(first_of(anchor.get("aria-label"), anchor.get("title")))
        if not text:
            self.inline.append(lead or trail)
            return
        if _NOT_WEB.match(href):
            self.inline.append(f"{lead}[{text}]({href}){trail}")
            return
        link = self.register_link(anchor, trim(_IMAGE_TOKEN.sub("", text)) or text, "main")
        self.inline.append(lead + (f"[{text}][{link}]" if link else text) + trail)

    def _embed(self, element: Element, kind: str, source: str) -> None:
        if source:
            self.push({
                "t": "embed", "kind": kind,
                "src": absolute(self.base, source, keep_fragment=True) or source,
                "title": clean(first_of(element.get("title"), element.get("aria-label"))),
            })

    def walk(self, node: Element | Text) -> None:
        if isinstance(node, Text):
            self.add_text(node)
            return
        tag = node.tag
        if tag in SKIP or (tag == "SVG" and node.foreign):
            return
        style = self.enter(node)
        if style is None or self.is_page_chrome(node, style):
            return

        if has_role(node, "heading") or tag in _HEADINGS:
            self.flush()
            level = int(tag[1]) if tag in _HEADINGS else integer(node.get("aria-level")) or 2
            text = self.inline_of(node)
            if text:
                self.push({"t": "h", "n": min(max(level, 1), 6), "text": text})
        elif tag == "BR":
            self.inline.append("\n")
        elif tag == "HR":
            self.flush()
            self.push({"t": "hr"})
        elif tag == "IMG":
            token = self.image_token(node)
            if token:
                self.inline.append(f" {token} ")
        elif tag == "PRE":
            self.flush()
            code = node.find(tagged("CODE")) or node
            hint = _LANGUAGE.search(f"{node.get('class') or ''} {code.get('class') or ''}")
            text = trim_end(node.text_content())[:200000]
            if trim(text):
                self.push({"t": "code", "lang": hint.group(1) if hint else "", "text": text})
        elif tag == "BLOCKQUOTE":
            self.flush()
            blocks = self.blocks_of(node)
            if blocks:
                self.push({"t": "quote", "blocks": blocks})
        elif tag in ("UL", "OL"):
            self.flush()
            listing = self.list_block(node)
            if listing is not None:
                self.push(listing)
        elif tag == "TABLE":
            self.flush()
            table = None if self.inline_only else self.table_block(node)
            if table is not None:
                self.push(table)
            else:
                self.walk_children(node)
                self.flush()
        elif tag == "A":
            self._link(node)
        elif tag == "FORM":
            self.flush()
            form_id = self.form_ids.get(id(node))
            if form_id:
                self.push({"t": "form", "id": form_id})
            prose = sum(1 for inner in node.descendants()
                        if inner.tag in ("P", "H1", "H2", "H3", "H4", "LI"))
            if prose >= 3:
                self.walk_children(node)
                self.flush()
        elif tag == "IFRAME":
            # The frame's own document is another address; it is not fetched from here.
            self.flush()
            self._embed(node, "iframe", node.get("src") or "")
        elif tag in ("VIDEO", "AUDIO"):
            self.flush()
            inner = node.find(lambda child: child.tag == "SOURCE" and bool(child.get("src")))
            source = first_of(node.get("src"), inner.get("src") if inner is not None else None)
            self._embed(node, tag.lower(), source)
        elif tag == "DT":
            self.flush()
            self.inline.append("**")
            self.walk_children(node)
            self.inline.append("**")
            self.flush()
        elif tag in _WRAP:
            text, lead, trail = self.inline_parts_of(node)
            mark = _WRAP[tag]
            self.inline.append(lead + mark + text + mark + trail if text else lead or trail)
        elif style.inline:
            self.walk_children(node)
        else:
            self.flush()
            self.walk_children(node)
            self.flush()

    def pick_root(self) -> Element:
        body = self.document.body
        if self.full:
            return body
        total = self.body_chars
        mains = [
            element for element in self.everything
            if (element.tag == "MAIN" or has_role(element, "main")) and self.rendered(element)
        ]
        if mains:
            main = max(mains, key=Element.text_length)
            if main.text_length() >= 0.3 * total:
                return main
        articles = [
            element for element in self.everything
            if element.tag == "ARTICLE" and self.rendered(element)
        ]
        if len(articles) == 1 and articles[0].text_length() >= 0.5 * total:
            return articles[0]
        return body

    # ---- the whole page ------------------------------------------------------------------

    def _meta(self, tag: str, attribute: str, value: str | None = None) -> str:
        """What the first matching element says in ``content``, ``href`` or ``datetime``."""
        for element in self.everything:
            if element.tag != tag or not element.has(attribute):
                continue
            stated = element.get(attribute) or ""
            if value is None or stated == value or (attribute == "rel" and stated.lower() == value):
                return clean(first_of(
                    element.get("content"), element.get("href"), element.get("datetime")
                ))
        return ""

    def _web_address(self, stated: str) -> str:
        """An address the page states about itself, in full. One that is not on the web, or
        cannot be read as an address at all, is no answer."""
        return (absolute(self.base, stated, keep_fragment=True) or "") if stated else ""

    def run(self) -> dict[str, Any]:
        document = self.document
        self.collect_forms()
        self.collect_actions()
        root = self.pick_root()
        blocks = self.blocks_of(root)
        records = collect_records(root, self.styles, full=self.full, base=self.base)
        for anchor in self.everything:
            if anchor.tag == "A" and anchor.has("href"):
                said = first_of(anchor.text_content(), anchor.get("aria-label"))
                self.register_link(anchor, clean(said)[:200], "nav")

        heading = next((block for block in blocks if block.get("t") == "h"), None)
        title = next(
            (element for element in self.everything
             if element.tag == "TITLE" and not element.foreign),
            None,
        )
        top = document.html
        return {
            "url": document.url,
            "title": (
                clean(title.text_content() if title is not None else "")
                or self._meta("META", "property", "og:title")
                or (heading["text"] if heading is not None else "")
            ),
            "lang": clean(top.get("lang") if top is not None else ""),
            "description": self._meta("META", "name", "description")
            or self._meta("META", "property", "og:description"),
            "canonical": self._web_address(self._meta("LINK", "rel", "canonical")),
            "author": self._meta("META", "name", "author")
            or self._meta("META", "property", "article:author"),
            "published": self._meta("META", "property", "article:published_time")
            or self._meta("TIME", "datetime"),
            "site": self._meta("META", "property", "og:site_name"),
            "robots": self._meta("META", "name", "robots").lower(),
            "root": "body" if root is document.body else root.tag.lower(),
            "blocks": blocks,
            "links": self.links,
            "media": self.media,
            "forms": self.forms,
            "actions": self.actions,
            "hidden": self.hidden,
            "hiddenCount": self.hidden_count,
            "records": records,
            "jsonld": [
                element.text_content()[:20000] for element in self.everything
                if element.tag == "SCRIPT" and element.get("type") == "application/ld+json"
            ][:5],
        }


def extract_document(document: Document, *, full: bool = False) -> dict[str, Any]:
    """Everything the in-page extractor would report for this document, as the same plain data."""
    return _Extractor(document, full).run()


def text_as_page(url: str, text: str) -> dict[str, Any]:
    """A plain-text, JSON or XML address as a page: its text, set as the browser sets text."""
    body = trim_end(text)[:200000]
    blocks = [{"t": "code", "lang": "", "text": body}] if trim(body) else []
    return {"url": url, "root": "body", "blocks": blocks}
