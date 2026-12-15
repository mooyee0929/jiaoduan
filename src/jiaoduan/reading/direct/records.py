"""Lists of things and discussions, found without a browser.

A port of the second half of ``extract/inpage.js``: a run of siblings built the same way is a
list of records, and records with authors but no titles are a discussion. Two things the
original takes from layout are approximated here. Type size comes from the page's own styles,
and how far a reply is indented comes from spacer images and stated left margins, which is how
pages without nested markup indent their replies.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from jiaoduan.reading.direct.css import Styles
from jiaoduan.reading.direct.dom import Element, Text, tagged
from jiaoduan.reading.direct.util import SKIP, absolute, clean, first_of, has_role, integer

MAX_RECORDS = 500
MAX_PARENTS = 20000

_VARIABLE_CLASS = re.compile(
    r"[0-9]|^(?:active|selected|current|first|last|odd|even|open|closed|collapsed|expanded|new"
    r"|unread|read|highlight(?:ed)?|hidden|visible|is-.*|has-.*|js-.*)$",
    re.I,
)
_UTILITY_CLASS = re.compile(
    r"^(?:text|font|bg|flex|grid|inline|block|items|justify|rounded|border|shadow|truncate"
    r"|uppercase|lowercase|capitalize|leading|tracking|whitespace|overflow|relative|absolute"
    r"|float|clear|container|row|col|cell|wrapper|inner|outer|left|right|center|small|large"
    r"|bold|muted|link|btn|button|icon)(?:-.*)?$",
    re.I,
)
_NOT_A_RECORD = frozenset({
    "P", "BR", "HR", "H1", "H2", "H3", "H4", "H5", "H6", "SPAN", "A", "IMG", "B", "I", "EM",
    "STRONG", "SMALL", "LABEL", "CODE", "PRE", "TD", "TH", "THEAD", "TBODY", "TFOOT", "COL",
    "COLGROUP", "FORM", "TABLE", "UL", "OL", "IFRAME",
})
_LOOSE_TAGS = frozenset({"DIV", "SECTION"})
_HEADINGS = frozenset({"H1", "H2", "H3", "H4", "H5", "H6"})
_AUTHOR_CLASSES = ("author", "byline", "username", "user-name", "hnuser", "poster")
_AUTHOR_LINKS = ("user?id=", "/user/", "/users/", "/u/", "/profile/", "/member/")
_TIME_CLASS = re.compile(
    r"(?:^|[\s_-])(?:age|date|time|timestamp|posted|published|datetime)(?:$|[\s_-])", re.I
)
_DATE_LIKE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}")
_RECORD_KEYS = frozenset({
    "n", "level", "parent", "title", "url", "author", "time", "text", "image",
})
_TITLE_KEYS = frozenset({"title", "headline", "name", "subject"})
_KEY_JUNK = re.compile(r"[^a-z0-9]+")


def signature(element: Element) -> str:
    """The tag and up to three class names that do not change from one item to the next."""
    names = sorted(name for name in element.classes if not _VARIABLE_CLASS.search(name))[:3]
    return element.tag + ("." + ".".join(names) if names else "")


def _tag_of(sig: str) -> str:
    return sig.split(".")[0]


def _beside_content(element: Element) -> bool:
    return element.tag in ("NAV", "ASIDE") or has_role(
        element, "navigation", "complementary", "banner", "contentinfo", "search"
    )


def _is_author(element: Element) -> bool:
    if "author" in (element.get("rel") or "").lower().split():
        return True
    if "author" in (element.get("itemprop") or "").split():
        return True
    names = (element.get("class") or "").lower()
    if any(word in names for word in _AUTHOR_CLASSES):
        return True
    href = element.get("href") or ""
    return element.tag == "A" and any(piece in href for piece in _AUTHOR_LINKS)


def _label_key(element: Element) -> str:
    stated = clean(element.get("itemprop"))
    names = [stated] if stated else [
        name for name in element.classes
        if not _VARIABLE_CLASS.search(name) and not _UTILITY_CLASS.search(name)
        and 3 <= len(name) <= 24
    ]
    return _KEY_JUNK.sub("_", names[0].lower()).strip("_") if names else ""


@dataclass
class _Span:
    start: int
    end: int
    total: int
    depth: int


@dataclass
class _Link:
    start: int
    end: int
    text: str
    url: str
    element: Element
    size: float


@dataclass
class _Info:
    """Everything one record says, read once."""

    texts: list[str] = field(default_factory=list)
    pieces: int = 0
    links: list[_Link] = field(default_factory=list)
    spans: list[_Span] = field(default_factory=list)
    sizes: dict[float, int] = field(default_factory=dict)
    heading: _Span | None = None
    author: str = ""
    author_element: Element | None = None
    time: str = ""
    time_element: Element | None = None
    image: str = ""
    labelled: list[tuple[str, str]] = field(default_factory=list)
    left: float | None = None
    spacers: float = 0.0
    total: int = 0
    values: dict[str, str] = field(default_factory=dict)

    def said(self, start: int, end: int) -> str:
        return " ".join(self.texts[start:end])


@dataclass
class _Run:
    period: int
    pattern: list[str]
    units: list[list[Element]]


@dataclass
class _Candidate:
    period: int
    pattern: list[str]
    shared: bool
    units: list[list[Element]]
    members: set[int] = field(default_factory=set)
    depths: list[int] = field(default_factory=list)


def _within(link: _Link, element: Element | None) -> bool:
    if element is None:
        return False
    return element.contains(link.element) or link.element.contains(element)


def _title_of(info: _Info) -> tuple[str, str]:
    heading = info.heading
    if heading is not None:
        over = next(
            (link for link in info.links if link.start < heading.end and link.end > heading.start),
            None,
        )
        return info.said(heading.start, heading.end), over.url if over is not None else ""
    # Without a heading, the title is a link near the start that either makes up much of the
    # record or is set larger than the rest of it.
    common = 0.0
    for size, chars in info.sizes.items():
        if chars > info.sizes.get(common, 0):
            common = size
    for link in info.links:
        if (len(link.text) < 3 or _within(link, info.author_element)
                or _within(link, info.time_element)):
            continue
        if len(info.said(0, link.start)) > 40:
            break
        if len(link.text) >= 0.25 * info.total or link.size > common + 0.5:
            return link.text, link.url
    return "", ""


def _body_of(info: _Info, inner: bool) -> str:
    """The deepest element holding most of the record's text, or "" when ``inner`` is asked for
    and nothing below the record itself stands out."""
    best = _Span(0, len(info.texts), 0, 0)
    for span in info.spans:
        if span.total >= 0.6 * info.total and span.depth > best.depth:
            best = span
    if inner and best.depth < 1:
        return ""
    return info.said(best.start, best.end)


class _Finder:
    def __init__(self, root: Element, styles: Styles, full: bool, base: str) -> None:
        self.root = root
        self.styles = styles
        self.full = full
        self.base = base
        self._signatures: dict[int, str] = {}

    def rendered(self, element: Element) -> bool:
        return self.styles.of(element).shown

    def beside_content(self, element: Element) -> bool:
        return not self.full and element.closest(_beside_content) is not None

    def signature(self, element: Element) -> str:
        known = self._signatures.get(id(element))
        if known is None:
            known = self._signatures[id(element)] = signature(element)
        return known

    def repeating_runs(self, parent: Element) -> list[_Run]:
        """Runs of children that repeat with a period of one, two or three elements."""
        children = [
            child for child in parent.elements() if child.tag not in SKIP and self.rendered(child)
        ]
        sigs = [self.signature(child) for child in children]
        runs: list[_Run] = []
        for period in (1, 2, 3):
            streak = -1
            for index in range(period, len(children) + 1):
                if index < len(children) and sigs[index] == sigs[index - period]:
                    if streak < 0:
                        streak = index
                    continue
                if streak < 0:
                    continue
                first = streak - period
                count = (index - first) // period
                streak = -1
                pattern = sigs[first:first + period]
                if period > 1 and len(set(pattern)) == 1:
                    continue
                if all(_tag_of(sig) in _NOT_A_RECORD for sig in pattern):
                    continue
                loose = all("." not in sig and _tag_of(sig) in _LOOSE_TAGS for sig in pattern)
                if count < (5 if loose else 3):
                    continue
                if _tag_of(pattern[0]) == "TR":
                    table = parent.closest(tagged("TABLE"))
                    if table is not None and table.find(tagged("TH")) is not None:
                        continue  # a data table: it becomes CSV instead
                units = [
                    children[first + k * period:first + (k + 1) * period] for k in range(count)
                ]
                runs.append(_Run(period, pattern, units))
        return runs

    def describe(self, elements: list[Element], members: set[int]) -> _Info:
        info = _Info()

        def visit(element: Element, top: bool, depth: int, shift: float) -> int:
            if not top and id(element) in members:
                return 0  # a nested record: left for its own turn
            tag = element.tag
            if tag == "SVG" and element.foreign:
                return 0
            if tag == "IMG":
                width = integer(element.get("width"))
                height = integer(element.get("height"))
                if info.left is None and element.has("height") and height <= 2:
                    info.spacers += width
                stated = element.has("width") and element.has("height")
                # Spacers, bullets and icons are not the record's picture.
                if not info.image and element.get("src") and (
                    not stated or (width >= 48 and height >= 48)
                ):
                    info.image = absolute(
                        self.base, element.get("src") or "", keep_fragment=True
                    ) or ""
                return 0
            if tag in SKIP:
                return 0
            style = self.styles.of(element)
            if style.hidden:
                return 0
            shift += style.left_shift
            start = len(info.texts)
            own = 0
            total = 0
            unreadable: bool | None = None
            for child in element.children:
                if isinstance(child, Text):
                    value = clean(child.value)
                    if not value:
                        continue
                    if unreadable is None:
                        unreadable = bool(self.styles.text_hidden(element))
                    if unreadable:
                        continue
                    if info.left is None:
                        info.left = info.spacers + shift
                    info.texts.append(value)
                    own += len(value)
                else:
                    total += visit(child, False, depth + 1, shift)
            total += own
            if not total:
                return 0
            end = len(info.texts)
            size = style.font_px
            if own:
                info.pieces += 1
                info.sizes[size] = info.sizes.get(size, 0) + own
            info.spans.append(_Span(start, end, total, depth))
            # A labelled value is a short element that holds its text itself, not a wrapper.
            key = _label_key(element) if total <= 80 and own >= 0.5 * total else ""
            if info.heading is None and (
                tag in _HEADINGS or has_role(element, "heading")
                or (total <= 300 and key in _TITLE_KEYS)
            ):
                info.heading = _Span(start, end, total, depth)
            elif key and key not in _RECORD_KEYS:
                info.labelled.append((key, info.said(start, end)))
            if tag == "A" and element.has("href"):
                url = absolute(self.base, element.get("href") or "", keep_fragment=True)
                if url:
                    info.links.append(_Link(start, end, info.said(start, end), url, element, size))
            if not info.time and tag == "TIME":
                info.time = clean(element.get("datetime")) or info.said(start, end)
                info.time_element = element
            elif not info.time and total <= 40 and _TIME_CLASS.search(element.get("class") or ""):
                hint = clean(first_of(element.get("title"), element.get("datetime")))
                info.time = hint.split(" ")[0] if _DATE_LIKE.match(hint) else info.said(start, end)
                info.time_element = element
            if (not info.author and total <= 60 and _is_author(element)
                    and element.find(_is_author) is None):
                info.author = info.said(start, end)
                info.author_element = element
            return total

        info.total = sum(visit(element, True, 0, 0.0) for element in elements)
        return info

    def collect(self) -> dict[str, Any] | None:
        root = self.root
        root_chars = root.text_length() or 1
        candidates: dict[str, _Candidate] = {}
        by_tag: dict[str, list[Element]] = {}
        parents = [root]
        for element in root.descendants():
            by_tag.setdefault(element.tag, []).append(element)
            if len(parents) <= MAX_PARENTS:
                parents.append(element)
        for index, parent in enumerate(parents):
            held = sum(1 for child in parent.children if isinstance(child, Element))
            if held < 3 or not self.rendered(parent) or self.beside_content(parent):
                continue
            for run in self.repeating_runs(parent):
                shared = any("." in sig for sig in run.pattern)
                key = f"{run.period}:{'+'.join(run.pattern)}" + ("" if shared else f"@{index}")
                known = candidates.get(key)
                if known is not None:
                    known.units.extend(run.units)
                else:
                    candidates[key] = _Candidate(run.period, run.pattern, shared, run.units)

        ranked: list[tuple[float, _Candidate]] = []
        for candidate in candidates.values():
            if candidate.period == 1 and candidate.shared:
                # The same kind of element anywhere on the page, so a lone reply is found too.
                sig = candidate.pattern[0]
                candidate.units = [
                    [element] for element in by_tag.get(_tag_of(sig), ())
                    if self.signature(element) == sig and self.rendered(element)
                    and not self.beside_content(element)
                ]
            members = {id(element) for unit in candidate.units for element in unit}
            candidate.members = members
            candidate.depths = []
            for unit in candidate.units:
                depth = 0
                above = unit[0].parent
                while above is not None and above is not root:
                    if id(above) in members:
                        depth += 1
                    above = above.parent
                candidate.depths.append(depth)
            covered = sum(
                sum(element.text_length() for element in unit)
                for unit, depth in zip(candidate.units, candidate.depths, strict=True)
                if not depth
            )
            share = covered / root_chars
            if share >= 0.25 or (len(candidate.units) >= 8 and share >= 0.1):
                ranked.append((share * math.log2(1 + len(candidate.units)), candidate))
        ranked.sort(key=lambda entry: -entry[0])

        for _, candidate in ranked[:3]:
            infos = [
                self.describe(unit, candidate.members) for unit in candidate.units[:MAX_RECORDS]
            ]
            rich = sum(
                1 for info in infos
                if info.pieces >= 2
                and (info.links or info.author or info.time or info.heading or info.image)
            )
            if rich >= 0.6 * len(infos):
                return _build(candidate, infos)
        return None


def _levels_from_indent(infos: list[_Info]) -> list[int] | None:
    """Reply levels from how far each post starts from the left, when that varies in steps."""
    steps: list[float] = []
    for left in sorted(info.left for info in infos if info.left is not None):
        if not steps or left - steps[-1] > 8:
            steps.append(left)
    if not 1 < len(steps) <= 30:
        return None
    levels = []
    for info in infos:
        level = 0
        if info.left is not None:
            while level + 1 < len(steps) and info.left >= steps[level + 1] - 1:
                level += 1
        levels.append(level)
    return levels


def _build(candidate: _Candidate, infos: list[_Info]) -> dict[str, Any]:
    titles = [_title_of(info) for info in infos]
    authored = sum(1 for info in infos if info.author)
    titled = sum(1 for title, _ in titles if title)
    thread = authored >= 0.5 * len(infos) and titled < 0.5 * len(infos)

    levels = candidate.depths[:len(infos)]
    if thread and not any(levels):
        levels = _levels_from_indent(infos) or levels

    # A titled record keeps only a description that stands apart; anything else keeps it all.
    bodies = [
        _body_of(info, not thread and bool(titles[index][0]))[:4000]
        for index, info in enumerate(infos)
    ]

    # Keep a labelled value only if most records have it and it tells them apart.
    seen: dict[str, tuple[list[int], set[str]]] = {}
    for index, info in enumerate(infos):
        said = {titles[index][0], info.author, info.time, bodies[index]}
        for key, value in info.labelled:
            if key not in info.values and value not in said:
                info.values[key] = value
        for key, value in info.values.items():
            count, values = seen.setdefault(key, ([0], set()))
            count[0] += 1
            values.add(value)
    kept = [
        (key, count[0]) for key, (count, values) in seen.items()
        if count[0] >= 0.5 * len(infos) and len(values) > 1
    ]
    kept.sort(key=lambda entry: -entry[1])
    keys = [key for key, _ in kept[:8]]

    last_at: list[int] = []
    items: list[dict[str, Any]] = []
    for index, info in enumerate(infos):
        item: dict[str, Any] = {"n": index + 1}
        title, url = titles[index]
        if thread:
            level = levels[index]
            item["level"] = level
            if 0 < level <= len(last_at) and last_at[level - 1]:
                item["parent"] = last_at[level - 1]
            last_at.extend([0] * (level + 1 - len(last_at)))
            last_at[level] = index + 1
            del last_at[level + 1:]
        elif title:
            item["title"] = title[:300]
            if url:
                item["url"] = url
        if info.author:
            item["author"] = info.author
        if info.time:
            item["time"] = info.time
        if bodies[index] and bodies[index] != item.get("title"):
            item["text"] = bodies[index]
        if info.image:
            item["image"] = info.image
        for key in keys:
            if key in info.values:
                item[key] = info.values[key]
        items.append(item)
    return {"kind": "thread" if thread else "list", "total": len(candidate.units), "items": items}


def collect_records(
    root: Element, styles: Styles, *, full: bool, base: str
) -> dict[str, Any] | None:
    """The page's list or discussion as the in-page extractor reports it, or None."""
    return _Finder(root, styles, full, base).collect()
