"""Just enough CSS to tell whether a person could see a piece of text.

Reads the page's own ``<style>`` blocks and ``style`` attributes: simple selectors, the cascade,
and the dozen properties that hide things (display, visibility, opacity, tiny or transparent
type, text the colour of its background, boxes pushed off-screen or clipped to nothing).

Linked stylesheets are not fetched. When a page has any, ``Styles.partial`` is true and nothing
is assumed about colours that were not stated: guessing would hide text people can read.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

from jiaoduan.reading.direct.dom import Document, Element

Colour = tuple[float, float, float, float]

MAX_CSS_CHARS = 600_000
MAX_RULES = 20_000

_WHITE: Colour = (255.0, 255.0, 255.0, 1.0)
_BLACK: Colour = (0.0, 0.0, 0.0, 1.0)
_LINK_BLUE: Colour = (0.0, 0.0, 238.0, 1.0)
_NAMED: dict[str, Colour] = {
    "white": _WHITE, "black": _BLACK, "transparent": (0.0, 0.0, 0.0, 0.0),
    "red": (255.0, 0.0, 0.0, 1.0), "green": (0.0, 128.0, 0.0, 1.0),
    "blue": (0.0, 0.0, 255.0, 1.0), "yellow": (255.0, 255.0, 0.0, 1.0),
    "gray": (128.0, 128.0, 128.0, 1.0), "grey": (128.0, 128.0, 128.0, 1.0),
    "silver": (192.0, 192.0, 192.0, 1.0), "navy": (0.0, 0.0, 128.0, 1.0),
    "maroon": (128.0, 0.0, 0.0, 1.0), "orange": (255.0, 165.0, 0.0, 1.0),
    "purple": (128.0, 0.0, 128.0, 1.0), "teal": (0.0, 128.0, 128.0, 1.0),
    "aqua": (0.0, 255.0, 255.0, 1.0), "fuchsia": (255.0, 0.0, 255.0, 1.0),
    "lime": (0.0, 255.0, 0.0, 1.0), "olive": (128.0, 128.0, 0.0, 1.0),
    "whitesmoke": (245.0, 245.0, 245.0, 1.0), "snow": (255.0, 250.0, 250.0, 1.0),
    "ivory": (255.0, 255.0, 240.0, 1.0),
}
_BLOCK_TAGS = frozenset({
    "ADDRESS", "ARTICLE", "ASIDE", "BLOCKQUOTE", "BODY", "CAPTION", "CENTER", "COL", "COLGROUP",
    "DD", "DETAILS", "DIALOG", "DIR", "DIV", "DL", "DT", "FIELDSET", "FIGCAPTION", "FIGURE",
    "FOOTER", "FORM", "FRAMESET", "H1", "H2", "H3", "H4", "H5", "H6", "HEADER", "HGROUP", "HR",
    "HTML", "LEGEND", "LI", "LISTING", "MAIN", "MENU", "NAV", "OL", "OPTGROUP", "OPTION", "P",
    "PLAINTEXT", "PRE", "SEARCH", "SECTION", "SUMMARY", "TABLE", "TBODY", "TD", "TFOOT", "TH",
    "THEAD", "TR", "UL", "XMP", "#DOCUMENT",
})
# The browser's own sizes for elements that are not set at the size of their parent.
_FONT_SCALE = {
    "H1": 2.0, "H2": 1.5, "H3": 1.17, "H5": 0.83, "H6": 0.67, "SMALL": 0.83, "BIG": 1.2,
    "SUB": 0.83, "SUP": 0.83,
}
_FONT_KEYWORDS = {
    "xx-small": 9.0, "x-small": 10.0, "small": 13.0, "medium": 16.0, "large": 18.0,
    "x-large": 24.0, "xx-large": 32.0, "xxx-large": 48.0,
}
_BLOCKIFIES_CHILDREN = frozenset({"flex", "inline-flex", "grid", "inline-grid"})
_NOT_A_VALUE = frozenset({"inherit", "initial", "unset", "revert", "revert-layer"})
_WANTED = frozenset({
    "display", "visibility", "opacity", "font-size", "color", "background", "background-color",
    "background-image", "background-clip", "-webkit-background-clip", "position", "left", "top",
    "width", "height", "overflow", "overflow-x", "overflow-y", "clip", "clip-path",
    "text-indent", "margin-left", "padding-left",
})
# Class names that mean "not shown" in stylesheets nearly every site links and we do not read.
_HIDING_CLASSES = {
    "sr-only": "clipped to nothing", "visually-hidden": "clipped to nothing",
    "visuallyhidden": "clipped to nothing", "screen-reader-text": "clipped to nothing",
    "screen-reader-only": "clipped to nothing", "d-none": "display:none",
    "hidden": "display:none", "invisible": "visibility:hidden",
}
_SHOWN_AT_SOME_WIDTH = re.compile(r"^(?:(?:sm|md|lg|xl|2xl):|d-(?:sm|md|lg|xl|xxl)-)")

_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_LENGTH = re.compile(r"^(-?(?:\d+\.?\d*|\.\d+))(px|em|rem|pt|vw|vh|%)?$")
_FUNCTION_COLOUR = re.compile(r"^rgba?\(([^)]*)\)$")
_ATTRIBUTE = re.compile(
    r"""^\s*([\w-]+)\s*(?:([~|^$*]?=)\s*(?:"([^"]*)"|'([^']*)'|([^\s\]]+))\s*([iIsS])?)?\s*$"""
)


@dataclass(frozen=True)
class Compound:
    """One step of a selector: ``div.card#main[data-x]``."""

    tag: str = ""
    id: str = ""
    classes: tuple[str, ...] = ()
    attributes: tuple[tuple[str, str, str, bool], ...] = ()
    root: bool = False

    def matches(self, element: Element) -> bool:
        if self.tag and element.tag != self.tag:
            return False
        if self.id and element.id != self.id:
            return False
        if self.root and (element.parent is None or element.parent.tag != "#DOCUMENT"):
            return False
        if self.classes:
            have = element.attrs.get("class", "").split()
            if any(name not in have for name in self.classes):
                return False
        return all(_attribute_matches(element, *test) for test in self.attributes)


def _attribute_matches(
    element: Element, name: str, operator: str, wanted: str, loose: bool
) -> bool:
    value = element.attrs.get(name)
    if value is None:
        return False
    if not operator:
        return True
    if loose:
        value, wanted = value.lower(), wanted.lower()
    if operator == "=":
        return value == wanted
    if operator == "~=":
        return wanted in value.split()
    if operator == "|=":
        return value == wanted or value.startswith(wanted + "-")
    if not wanted:
        return False
    if operator == "^=":
        return value.startswith(wanted)
    if operator == "$=":
        return value.endswith(wanted)
    return wanted in value


@dataclass(frozen=True)
class Selector:
    steps: tuple[Compound, ...]
    children: tuple[bool, ...]  # children[i]: step i+1 must be a child of step i, not just below
    specificity: tuple[int, int, int]

    def matches(self, element: Element) -> bool:
        return self.steps[-1].matches(element) and self._above(element, len(self.steps) - 2)

    def _above(self, element: Element, index: int) -> bool:
        if index < 0:
            return True
        step = self.steps[index]
        parent = element.parent
        if self.children[index]:
            return parent is not None and step.matches(parent) and self._above(parent, index - 1)
        while parent is not None:
            if step.matches(parent) and self._above(parent, index - 1):
                return True
            parent = parent.parent
        return False


@dataclass(frozen=True)
class Rule:
    selector: Selector
    declarations: tuple[tuple[str, str, bool], ...]
    order: int


def _identifier(text: str, start: int) -> tuple[str, int]:
    """A CSS name starting at ``start``, with backslash escapes undone, and where it ends."""
    out = []
    index = start
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            out.append(text[index + 1])
            index += 2
        elif char.isalnum() or char in "-_" or ord(char) > 127:
            out.append(char)
            index += 1
        else:
            break
    return "".join(out), index


def _compound(text: str) -> Compound | None:
    """Parse one step, or None when it uses something this reader does not understand."""
    index = 0
    tag = ""
    if text.startswith("*"):
        index = 1
    else:
        tag, index = _identifier(text, 0)
    identifier = ""
    classes: list[str] = []
    attributes: list[tuple[str, str, str, bool]] = []
    root = False
    while index < len(text):
        char = text[index]
        if char in ".#":
            name, index = _identifier(text, index + 1)
            if not name:
                return None
            if char == ".":
                classes.append(name)
            else:
                identifier = name
        elif char == "[":
            end = text.find("]", index)
            match = _ATTRIBUTE.match(text[index + 1:end]) if end > 0 else None
            if match is None:
                return None
            wanted = next((g for g in match.group(3, 4, 5) if g is not None), "")
            loose = (match.group(6) or "").lower() == "i"
            attributes.append((match.group(1).lower(), match.group(2) or "", wanted, loose))
            index = end + 1
        elif text.startswith(":root", index) and not text[index + 5:index + 6].isalnum():
            root = True
            index += 5
        else:
            return None  # a pseudo-class or pseudo-element: not about the element as it stands
    return Compound(tag.upper(), identifier, tuple(classes), tuple(attributes), root)


def parse_selector(text: str) -> Selector | None:
    steps: list[Compound] = []
    children: list[bool] = []
    child_next = False
    for token in re.findall(r"\s*([>+~])\s*|((?:\[[^\]]*\]|\\.|[^\s>+~\[])+)", text.strip()):
        combinator, step = token
        if combinator:
            if combinator != ">" or not steps:
                return None
            child_next = True
            continue
        parsed = _compound(step)
        if parsed is None:
            return None
        if steps:
            children.append(child_next)
        steps.append(parsed)
        child_next = False
    if not steps or child_next:
        return None
    specificity = (
        sum(1 for step in steps if step.id),
        sum(len(step.classes) + len(step.attributes) + (1 if step.root else 0) for step in steps),
        sum(1 for step in steps if step.tag),
    )
    return Selector(tuple(steps), tuple(children), specificity)


def _split(text: str, separator: str) -> list[str]:
    """Split on ``separator`` where it is not inside quotes, parentheses or brackets."""
    parts = []
    depth = 0
    quote = ""
    start = 0
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char in "([":
            depth += 1
        elif char in ")]":
            depth = max(depth - 1, 0)
        elif char == separator and depth == 0:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return parts


def parse_declarations(text: str) -> list[tuple[str, str, bool]]:
    """``(property, value, important)`` for the properties this module reads."""
    found = []
    for part in _split(text, ";"):
        name, colon, value = part.partition(":")
        name = name.strip().lower()
        if not colon or name not in _WANTED:
            continue
        value = " ".join(value.split()).lower()
        important = value.endswith("!important") or value.endswith("! important")
        if important:
            value = value[: value.rindex("!")].strip()
        if value:
            found.append((name, value, important))
    return found


def _blocks(text: str) -> Iterator[tuple[str, str]]:
    """Top-level ``prelude { body }`` pairs. Statements that end in a semicolon are skipped."""
    depth = 0
    quote = ""
    start = 0
    opened = 0
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char == "{":
            if depth == 0:
                opened = index
            depth += 1
        elif char == "}" and depth > 0:
            depth -= 1
            if depth == 0:
                yield text[start:opened].strip(), text[opened + 1:index]
                start = index + 1
        elif char == ";" and depth == 0:
            start = index + 1
    if depth > 0:
        # A block still open when the sheet ends is taken as closed there, as browsers do.
        yield text[start:opened].strip(), text[opened + 1:]


def _always_applies(prelude: str) -> bool:
    """Whether an at-rule's contents count on an ordinary screen of unknown width."""
    lowered = prelude.lower()
    if lowered.startswith(("@layer", "@supports")):
        return True
    if lowered.startswith("@media"):
        return " ".join(lowered[6:].split()) in ("", "all", "screen", "only screen")
    return False


def parse_stylesheet(text: str, first_order: int = 0) -> list[Rule]:
    rules: list[Rule] = []

    def read(source: str) -> None:
        for prelude, body in _blocks(source):
            if len(rules) >= MAX_RULES:
                return
            if prelude.startswith("@"):
                if _always_applies(prelude):
                    read(body)
                continue
            declarations = tuple(parse_declarations(body))
            if not declarations:
                continue
            for part in _split(prelude, ","):
                selector = parse_selector(part)
                if selector is not None:
                    rules.append(Rule(selector, declarations, first_order + len(rules)))

    read(_COMMENT.sub("", text[:MAX_CSS_CHARS]))
    return rules


def parse_colour(value: str) -> Colour | None:
    """A colour as ``(red, green, blue, alpha)``, or None when it cannot be known from here."""
    text = value.strip().lower()
    if text in _NAMED:
        return _NAMED[text]
    if text.startswith("#"):
        digits = text[1:]
        if len(digits) in (3, 4):
            digits = "".join(char * 2 for char in digits)
        if len(digits) not in (6, 8) or any(char not in "0123456789abcdef" for char in digits):
            return None
        alpha = int(digits[6:8], 16) / 255 if len(digits) == 8 else 1.0
        return (float(int(digits[0:2], 16)), float(int(digits[2:4], 16)),
                float(int(digits[4:6], 16)), alpha)
    match = _FUNCTION_COLOUR.match(text)
    if match is None:
        return None
    numbers = []
    for position, part in enumerate(p for p in re.split(r"[\s,/]+", match.group(1)) if p):
        whole = 0.0
        if part.endswith("%"):
            part = part[:-1]
            whole = 1.0 if position == 3 else 255.0
        try:
            number = float(part)
        except ValueError:
            return None
        numbers.append(number / 100 * whole if whole else number)
    if len(numbers) < 3:
        return None
    return (numbers[0], numbers[1], numbers[2], numbers[3] if len(numbers) > 3 else 1.0)


def _length(value: str, font_px: float) -> float | None:
    """A length in pixels, or None for anything that depends on layout."""
    match = _LENGTH.match(value.strip())
    if match is None:
        return None
    number = float(match.group(1))
    unit = match.group(2)
    if unit in (None, "px"):
        return number if unit or number == 0 else None
    if unit == "em":
        return number * font_px
    if unit == "rem":
        return number * 16.0
    if unit == "pt":
        return number * 4 / 3
    if unit == "vw":
        return number * 12.8
    if unit == "vh":
        return number * 8.0
    return None


@dataclass(frozen=True)
class Style:
    """What is known about how one element is drawn."""

    display: str
    shown: bool  # neither this element nor anything above it has ``display: none``
    visibility: str
    font_px: float
    colour: Colour | None
    background: Colour | None
    painted: bool  # an image or gradient is behind the text, so its colour cannot be compared
    clip_text: bool
    position: str
    text_indent: float
    left_shift: float
    hidden: str  # why this element's box cannot be seen, or ""

    @property
    def inline(self) -> bool:
        return self.display.startswith("inline") or self.display == "contents"


_ROOT_STYLE = Style(
    display="block", shown=True, visibility="visible", font_px=16.0, colour=None,
    background=None, painted=False, clip_text=False, position="static", text_indent=0.0,
    left_shift=0.0, hidden="",
)


class Styles:
    def __init__(self, document: Document) -> None:
        self._by_id: dict[str, list[Rule]] = {}
        self._by_class: dict[str, list[Rule]] = {}
        self._by_tag: dict[str, list[Rule]] = {}
        self._any: list[Rule] = []
        self._cache: dict[int, Style] = {}
        self._inline: dict[str, list[tuple[str, str, bool]]] = {}
        sheets = 0
        imports = False
        order = 0
        for element in document.root.descendants():
            if element.tag == "LINK" and "stylesheet" in (element.get("rel") or "").lower().split():
                sheets += 1
            if element.tag != "STYLE" or element.foreign or not _for_screens(element):
                continue
            text = element.text_content()
            imports = imports or "@import" in text
            for rule in parse_stylesheet(text, order):
                order = rule.order + 1
                self._file(rule)
        self.partial = sheets > 0 or imports
        self.rules = order
        self._root = _ROOT_STYLE if self.partial else replace(_ROOT_STYLE, colour=_BLACK)

    def _file(self, rule: Rule) -> None:
        last = rule.selector.steps[-1]
        if last.id:
            self._by_id.setdefault(last.id, []).append(rule)
        elif last.classes:
            self._by_class.setdefault(last.classes[0], []).append(rule)
        elif last.tag:
            self._by_tag.setdefault(last.tag, []).append(rule)
        else:
            self._any.append(rule)

    def _declared(self, element: Element) -> dict[str, str]:
        """The winning value of each property stated for this element."""
        candidates: list[Rule] = []
        if self.rules:
            candidates.extend(self._any)
            candidates.extend(self._by_tag.get(element.tag, ()))
            if element.id:
                candidates.extend(self._by_id.get(element.id, ()))
            for name in element.attrs.get("class", "").split():
                candidates.extend(self._by_class.get(name, ()))
        ranked: list[tuple[tuple[bool, tuple[int, int, int, int], int], str, str]] = []
        for rule in candidates:
            if not rule.selector.matches(element):
                continue
            weight = (0, *rule.selector.specificity)
            for name, value, important in rule.declarations:
                ranked.append(((important, weight, rule.order), name, value))
        inline = element.attrs.get("style")
        if inline:
            parsed = self._inline.get(inline)
            if parsed is None:
                parsed = self._inline[inline] = parse_declarations(inline)
            for name, value, important in parsed:
                ranked.append(((important, (1, 0, 0, 0), 0), name, value))
        ranked.sort(key=lambda entry: entry[0])
        return {name: value for _, name, value in ranked}

    def of(self, element: Element) -> Style:
        known = self._cache.get(id(element))
        if known is not None:
            return known
        parent = self.of(element.parent) if element.parent is not None else self._root
        style = self._compute(element, parent)
        self._cache[id(element)] = style
        return style

    def _compute(self, element: Element, parent: Style) -> Style:
        declared = self._declared(element)
        tag = element.tag

        display = declared.get("display", "").split(" ")[0]
        if not display or display in _NOT_A_VALUE:
            if element.has("hidden") or (tag == "DIALOG" and not element.has("open")):
                display = "none"
            else:
                display = "block" if tag in _BLOCK_TAGS else "inline"
        if parent.display in _BLOCKIFIES_CHILDREN and display.startswith("inline"):
            display = "block"

        visibility = declared.get("visibility", parent.visibility)
        if visibility == "inherit":
            visibility = parent.visibility

        font_px = parent.font_px * _FONT_SCALE.get(tag, 1.0)
        size = declared.get("font-size")
        if size is not None:
            if size in _FONT_KEYWORDS:
                font_px = _FONT_KEYWORDS[size]
            elif size.endswith("%"):
                font_px = _percent(size, parent.font_px, font_px)
            elif size not in ("inherit", "smaller", "larger"):
                font_px = _or(_length(size, parent.font_px), font_px)

        colour = parent.colour
        if tag == "A" and element.has("href") and colour is not None:
            colour = _LINK_BLUE
        stated = declared.get("color")
        if stated is not None and stated not in ("inherit", "currentcolor"):
            colour = parse_colour(stated)

        background: Colour | None = None
        painted = False
        for name in ("background", "background-color"):
            value = declared.get(name)
            if value is None:
                continue
            if "url(" in value or "gradient(" in value:
                painted = True
            for token in _split(value, " "):
                found = parse_colour(token)
                if found is not None:
                    background = found
                    break
        image = declared.get("background-image")
        if image is not None and image != "none":
            painted = True

        clip_text = "text" in (
            declared.get("background-clip"), declared.get("-webkit-background-clip")
        )
        position = declared.get("position", "static")
        text_indent = parent.text_indent
        if "text-indent" in declared:
            text_indent = _or(_length(declared["text-indent"], font_px), 0.0)
        left_shift = sum(
            max(_or(_length(declared.get(name, "0"), font_px), 0.0), 0.0)
            for name in ("margin-left", "padding-left")
        )

        hidden = ""
        if display == "none":
            hidden = "display:none"
        elif visibility in ("hidden", "collapse"):
            hidden = "visibility:hidden"
        elif _is_zero(declared.get("opacity")):
            hidden = "opacity:0"
        elif text_indent < -500:
            hidden = "text pushed off-screen"
        elif position in ("absolute", "fixed"):
            hidden = _out_of_sight(declared, font_px)
        if not hidden and self.partial:
            hidden = _hidden_by_convention(element, declared)
            if hidden == "display:none":
                display = "none"

        return Style(
            display=display, shown=parent.shown and display != "none", visibility=visibility,
            font_px=font_px, colour=colour, background=background, painted=painted,
            clip_text=clip_text, position=position, text_indent=text_indent,
            left_shift=left_shift, hidden=hidden,
        )

    def _backdrop(self, element: Element) -> Colour | None:
        """The nearest opaque colour behind an element's text, or None when it is not known."""
        if self.partial:
            # Any element in between may be coloured by a stylesheet that was not read.
            style = self.of(element)
            solid = style.background is not None and style.background[3] > 0.5
            return style.background if solid and not style.painted else None
        node: Element | None = element
        while node is not None:
            style = self.of(node)
            if style.painted:
                return None
            if style.background is not None and style.background[3] > 0.5:
                return style.background
            node = node.parent
        return _WHITE

    def text_hidden(self, element: Element) -> str:
        """Why text directly inside ``element`` cannot be read by a person, or ""."""
        style = self.of(element)
        if style.font_px < 2:
            return "font size below 2px"
        colour = style.colour
        if colour is None or style.clip_text:
            return ""
        if colour[3] < 0.1:
            return "transparent text"
        behind = self._backdrop(element)
        if behind is not None and sum(abs(colour[i] - behind[i]) for i in range(3)) < 12:
            return "same colour as background"
        return ""


def _for_screens(style: Element) -> bool:
    """Whether a ``<style>`` block applies to a page shown on a screen with scripts running."""
    media = " ".join((style.get("media") or "").lower().split())
    if media not in ("", "all", "screen", "only screen"):
        return False
    return style.closest(lambda element: element.tag == "NOSCRIPT") is None


def _or(value: float | None, fallback: float) -> float:
    return fallback if value is None else value


def _percent(value: str, of: float, fallback: float) -> float:
    try:
        return float(value[:-1]) / 100 * of
    except ValueError:
        return fallback


def _is_zero(value: str | None) -> bool:
    if value is None:
        return False
    try:
        return float(value[:-1] if value.endswith("%") else value) == 0
    except ValueError:
        return False


def _out_of_sight(declared: dict[str, str], font_px: float) -> str:
    """For a positioned box: moved far off the page, or cut down to a single pixel."""
    for side in ("left", "top"):
        offset = _length(declared.get(side, ""), font_px)
        if offset is not None and offset <= -1000:
            return "positioned off-screen"
    width = _length(declared.get("width", ""), font_px)
    height = _length(declared.get("height", ""), font_px)
    clipped = (
        any(declared.get(name, "visible") != "visible"
            for name in ("overflow", "overflow-x", "overflow-y"))
        or declared.get("clip", "auto") != "auto"
        or declared.get("clip-path", "none") != "none"
    )
    if width is not None and height is not None and width <= 1 and height <= 1 and clipped:
        return "clipped to nothing"
    return ""


def _hidden_by_convention(element: Element, declared: dict[str, str]) -> str:
    names = element.attrs.get("class", "").split()
    if "display" in declared or any(_SHOWN_AT_SOME_WIDTH.match(name) for name in names):
        return ""
    return next((_HIDING_CLASSES[name] for name in names if name in _HIDING_CLASSES), "")
