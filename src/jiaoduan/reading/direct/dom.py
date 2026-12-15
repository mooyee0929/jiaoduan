"""A small HTML tree, built on the standard library's tokenizer.

It follows the parts of the HTML parsing rules that decide how real pages nest: elements that
never have children, start tags that close what is still open (a new ``<li>`` ends the one
before), end tags that match nothing, the ``<html>``, ``<head>`` and ``<body>`` a page may
leave out, and text that is not markup. Scripts are never run.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from html.parser import HTMLParser
from urllib.parse import urljoin

# Deeper nesting is flattened: the readers of this tree recurse, and no page needs more.
MAX_DEPTH = 120
MAX_NODES = 400_000

VOID = frozenset({
    "AREA", "BASE", "BR", "COL", "EMBED", "HR", "IMG", "INPUT", "LINK", "META", "PARAM",
    "SOURCE", "TRACK", "WBR",
})
_HEADINGS = frozenset({"H1", "H2", "H3", "H4", "H5", "H6"})
# A start tag from this set ends a paragraph that is still open.
_ENDS_PARAGRAPH = _HEADINGS | frozenset({
    "ADDRESS", "ARTICLE", "ASIDE", "BLOCKQUOTE", "CENTER", "DETAILS", "DIALOG", "DIR", "DIV",
    "DL", "DD", "DT", "FIELDSET", "FIGCAPTION", "FIGURE", "FOOTER", "FORM", "HEADER", "HGROUP",
    "HR", "LI", "LISTING", "MAIN", "MENU", "NAV", "OL", "P", "PRE", "SEARCH", "SECTION",
    "SUMMARY", "TABLE", "UL", "XMP",
})
# What an implied end tag may not reach past.
_WALLS = frozenset({"TABLE", "TD", "TH", "CAPTION", "TEMPLATE", "HTML", "OBJECT", "MARQUEE"})
_TABLE_PARTS = frozenset({
    "TABLE", "TBODY", "THEAD", "TFOOT", "TR", "TD", "TH", "CAPTION", "COLGROUP", "TEMPLATE",
})
# tag -> (tags it closes when they are open, tags the search stops at)
_CLOSES: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "LI": (frozenset({"LI"}), _WALLS | {"UL", "OL", "MENU"}),
    "DT": (frozenset({"DT", "DD"}), _WALLS | {"DL"}),
    "DD": (frozenset({"DT", "DD"}), _WALLS | {"DL"}),
    "TR": (frozenset({"TR"}), frozenset({"TABLE", "TEMPLATE", "HTML"})),
    "TD": (frozenset({"TD", "TH"}), frozenset({"TR", "TABLE", "TEMPLATE", "HTML"})),
    "TH": (frozenset({"TD", "TH"}), frozenset({"TR", "TABLE", "TEMPLATE", "HTML"})),
    "TBODY": (frozenset({"TBODY", "THEAD", "TFOOT"}), frozenset({"TABLE", "TEMPLATE", "HTML"})),
    "THEAD": (frozenset({"TBODY", "THEAD", "TFOOT"}), frozenset({"TABLE", "TEMPLATE", "HTML"})),
    "TFOOT": (frozenset({"TBODY", "THEAD", "TFOOT"}), frozenset({"TABLE", "TEMPLATE", "HTML"})),
    "OPTION": (frozenset({"OPTION"}), frozenset({"SELECT", "DATALIST", "OPTGROUP", "HTML"})),
    "OPTGROUP": (frozenset({"OPTION", "OPTGROUP"}), frozenset({"SELECT", "DATALIST", "HTML"})),
    "A": (frozenset({"A"}), _WALLS | {"BUTTON"}),
    "BUTTON": (frozenset({"BUTTON"}), _WALLS),
}
_DROPS_FIRST_NEWLINE = frozenset({"PRE", "TEXTAREA", "LISTING"})
_ONCE = frozenset({"HTML", "HEAD", "BODY"})
_TOP_LEVEL = frozenset({"#DOCUMENT", "HTML", "HEAD"})
# Anything else ends a head that was never closed.
_HEAD_CONTENT = frozenset({
    "BASE", "BASEFONT", "BGSOUND", "LINK", "META", "NOFRAMES", "NOSCRIPT", "SCRIPT", "STYLE",
    "TEMPLATE", "TITLE",
})


class Text:
    __slots__ = ("parent", "value")

    def __init__(self, value: str, parent: Element) -> None:
        self.value = value
        self.parent = parent


class Element:
    """One element. ``tag`` is upper case, as in the DOM; attribute names are lower case."""

    __slots__ = ("_length", "attrs", "children", "foreign", "parent", "tag")

    def __init__(
        self, tag: str, attrs: dict[str, str], parent: Element | None, foreign: bool = False
    ) -> None:
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.foreign = foreign
        self.children: list[Element | Text] = []
        self._length = -1

    def get(self, name: str) -> str | None:
        return self.attrs.get(name)

    def has(self, name: str) -> bool:
        return name in self.attrs

    @property
    def id(self) -> str:
        return self.attrs.get("id", "")

    @property
    def classes(self) -> list[str]:
        return list(dict.fromkeys(self.attrs.get("class", "").split()))

    def elements(self) -> list[Element]:
        return [child for child in self.children if isinstance(child, Element)]

    def descendants(self) -> Iterator[Element]:
        """Every element below this one, in document order."""
        stack = [child for child in reversed(self.children) if isinstance(child, Element)]
        while stack:
            element = stack.pop()
            yield element
            stack.extend(
                child for child in reversed(element.children) if isinstance(child, Element)
            )

    def texts(self) -> Iterator[Text]:
        """Every text node below this one, in document order."""
        stack: list[Element | Text] = list(reversed(self.children))
        while stack:
            node = stack.pop()
            if isinstance(node, Text):
                yield node
            else:
                stack.extend(reversed(node.children))

    def text_content(self) -> str:
        return "".join(text.value for text in self.texts())

    def text_length(self) -> int:
        """``len(text_content())`` without building the string, remembered once counted."""
        if self._length < 0:
            self._length = sum(
                len(child.value) if isinstance(child, Text) else child.text_length()
                for child in self.children
            )
        return self._length

    def ancestors(self) -> Iterator[Element]:
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    def closest(self, test: Callable[[Element], bool]) -> Element | None:
        """This element or the nearest one above it that passes ``test``."""
        node: Element | None = self
        while node is not None:
            if test(node):
                return node
            node = node.parent
        return None

    def contains(self, other: Element) -> bool:
        return other is self or any(node is self for node in other.ancestors())

    def find(self, test: Callable[[Element], bool]) -> Element | None:
        return next((element for element in self.descendants() if test(element)), None)

    def find_all(self, test: Callable[[Element], bool]) -> list[Element]:
        return [element for element in self.descendants() if test(element)]


def tagged(*tags: str) -> Callable[[Element], bool]:
    wanted = frozenset(tags)
    return lambda element: element.tag in wanted


class Document:
    def __init__(self, root: Element, url: str, truncated: bool) -> None:
        self.root = root
        self.url = url
        self.truncated = truncated
        self.html = root.find(tagged("HTML"))
        self.head = root.find(tagged("HEAD"))
        found = root.find(tagged("BODY"))
        # Only a page with nothing to show has no body.
        self.has_body = found is not None
        self.body = found if found is not None else root
        self.by_id: dict[str, Element] = {}
        for element in root.descendants():
            if element.id and element.id not in self.by_id:
                self.by_id[element.id] = element
        base = root.find(lambda element: element.tag == "BASE" and element.has("href"))
        self.base_url = urljoin(url, (base.get("href") or "").strip()) if base else url

    def body_text_length(self) -> int:
        """Length of the body's text. Without a ``<body>`` tag, the head is still left out."""
        if self.has_body or self.head is None:
            return self.body.text_length()
        return self.body.text_length() - self.head.text_length()


class _Builder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Element("#DOCUMENT", {}, None)
        self._stack = [self.root]
        self._seen: set[str] = set()
        self._once: dict[str, Element] = {}
        # Elements nested too deeply to be given children still have end tags to account for.
        self._too_deep: list[str] = []
        self._nodes = 0
        self.truncated = False

    @property
    def _top(self) -> Element:
        return self._stack[-1]

    def _pop_through(self, index: int) -> None:
        del self._stack[index:]

    def _open_index(self, tags: frozenset[str], walls: frozenset[str]) -> int:
        """Where the innermost open element from ``tags`` is, or -1 if a wall comes first."""
        for index in range(len(self._stack) - 1, 0, -1):
            tag = self._stack[index].tag
            if tag in tags:
                return index
            if tag in walls:
                return -1
        return -1

    def _close_implied(self, tag: str) -> None:
        if tag in _ENDS_PARAGRAPH:
            index = self._open_index(frozenset({"P"}), _WALLS | {"BUTTON"})
            if index > 0:
                self._pop_through(index)
        if tag in _HEADINGS and self._top.tag in _HEADINGS:
            self._stack.pop()
        rule = _CLOSES.get(tag)
        if rule is not None:
            index = self._open_index(*rule)
            if index > 0:
                self._pop_through(index)

    def _implied(self, name: str) -> None:
        element = Element(name, {}, self._top)
        self._top.children.append(element)
        self._stack.append(element)
        self._seen.add(name)
        self._once[name] = element
        self._nodes += 1

    def _make_room(self, name: str) -> None:
        """Put in the ``<html>``, ``<head>`` and ``<body>`` that a page may leave out.

        Only at the top of the document: inside anything else (a ``<noscript>`` in the head,
        say) content stays where it was written.
        """
        if "BODY" in self._seen or self._top.tag not in _TOP_LEVEL or name == "HTML":
            return
        if "HTML" not in self._seen:
            self._implied("HTML")
        if name in ("HEAD", "BODY"):
            return
        if name in _HEAD_CONTENT:
            if "HEAD" not in self._seen:
                self._implied("HEAD")
            return
        if self._top.tag == "HEAD":
            self._stack.pop()
        self._implied("BODY")

    def _start(self, tag: str, attrs: list[tuple[str, str | None]], closed: bool) -> None:
        name = tag.upper()
        if self._nodes >= MAX_NODES:
            self.truncated = True
            return
        foreign = self._top.foreign or name in ("SVG", "MATH")
        values = {key.lower(): value or "" for key, value in reversed(attrs)}
        if not foreign:
            self._make_room(name)
            if name in _ONCE:
                if name in self._seen:
                    # A second one adds what it says to the first, as browsers do.
                    known = self._once[name].attrs
                    known.update({key: value for key, value in values.items() if key not in known})
                    return
                self._seen.add(name)
            if name == "FORM" and any(open_.tag == "FORM" for open_ in self._stack):
                return  # forms do not nest: the inner start tag is dropped, as browsers do
            if self._top.tag == "HEAD" and name not in _HEAD_CONTENT:
                self._stack.pop()
            self._close_implied(name)
        element = Element(name, values, self._top, foreign)
        if name in _ONCE and not foreign:
            self._once[name] = element
        self._top.children.append(element)
        self._nodes += 1
        if name in VOID or (closed and foreign):
            return
        if len(self._stack) < MAX_DEPTH:
            self._stack.append(element)
        else:
            self._too_deep.append(name)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, closed=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, closed=True)

    def handle_endtag(self, tag: str) -> None:
        name = tag.upper()
        if name == "BR":
            self._start("br", [], closed=False)
            return
        if name in ("HTML", "BODY") or name in VOID:
            return
        if name in self._too_deep:
            position = len(self._too_deep) - 1 - self._too_deep[::-1].index(name)
            del self._too_deep[position:]
            return
        walls = frozenset({"HTML"}) if name in _TABLE_PARTS else _WALLS
        index = self._open_index(frozenset({name}), walls - {name})
        if index > 0:
            self._pop_through(index)

    def handle_data(self, data: str) -> None:
        if not data or self._nodes >= MAX_NODES:
            return
        if self._top.tag in _TOP_LEVEL and "BODY" not in self._seen:
            if not data.strip():
                return  # space between the tags that set a page up is not content
            self._make_room("#text")
        parent = self._top
        if not parent.children and parent.tag in _DROPS_FIRST_NEWLINE and data.startswith("\n"):
            data = data[1:]
            if not data:
                return
        last = parent.children[-1] if parent.children else None
        if isinstance(last, Text):
            last.value += data
            return
        parent.children.append(Text(data, parent))
        self._nodes += 1


def parse_html(text: str, url: str) -> Document:
    """Build the tree for a page that was served from ``url``."""
    builder = _Builder()
    builder.feed(text.replace("\r\n", "\n").replace("\r", "\n"))
    builder.close()
    return Document(builder.root, url, builder.truncated)
