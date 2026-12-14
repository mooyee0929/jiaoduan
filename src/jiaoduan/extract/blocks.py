"""Typed view of what the in-page extractor returns.

Content blocks stay as plain dictionaries because they nest (lists hold blocks, quotes hold
blocks); everything else gets a frozen dataclass.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

Block = dict[str, Any]
FieldValue = str | bool | tuple[str, ...]


@dataclass(frozen=True)
class Link:
    id: str
    url: str
    text: str
    area: str
    nofollow: bool


@dataclass(frozen=True)
class Media:
    id: str
    url: str
    alt: str
    width: int
    height: int


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    type: str
    required: bool
    value: FieldValue
    options: tuple[str, ...] = ()
    placeholder: str = ""
    widget: str = ""


@dataclass(frozen=True)
class Form:
    id: str
    name: str
    method: str
    action: str
    fields: tuple[Field, ...]
    submit: tuple[str, ...]

    def signature(self) -> tuple[str, tuple[str, ...]]:
        """What identifies this form across re-renders: its name and its field keys."""
        return self.name, tuple(field.key for field in self.fields)

    def field(self, key: str) -> Field | None:
        return next((field for field in self.fields if field.key == key), None)


@dataclass(frozen=True)
class Action:
    id: str
    kind: str
    name: str
    nth: int
    area: str
    state: str

    def signature(self) -> tuple[str, str, int]:
        return self.kind, self.name, self.nth


@dataclass(frozen=True)
class HiddenText:
    why: str
    text: str


RecordValue = str | int
RECORD_KEYS = ("n", "level", "parent", "title", "url", "author", "time", "text", "image")
_WHOLE_NUMBERS = frozenset({"n", "level", "parent"})


@dataclass(frozen=True)
class Records:
    """The items of a list, or the posts of a discussion, found on a page.

    ``total`` can be larger than ``len(items)``: only the first few hundred are kept.
    """

    kind: str
    total: int
    items: tuple[Mapping[str, RecordValue], ...]

    @property
    def keys(self) -> tuple[str, ...]:
        """Every key some item has: the standard ones in their usual order, then the rest."""
        used = {key for item in self.items for key in item}
        extra = sorted(used - set(RECORD_KEYS))
        return tuple(key for key in RECORD_KEYS if key in used) + tuple(extra)


def parse_records(raw: object) -> Records | None:
    """Records as the extractor reported them, with anything malformed dropped."""
    if not isinstance(raw, Mapping) or not isinstance(raw.get("items"), list):
        return None
    items: list[Mapping[str, RecordValue]] = []
    for entry in raw["items"]:
        if not isinstance(entry, Mapping):
            continue
        item: dict[str, RecordValue] = {}
        for key, value in entry.items():
            if key in _WHOLE_NUMBERS and isinstance(value, int) and not isinstance(value, bool):
                item[str(key)] = value
            elif key not in _WHOLE_NUMBERS and isinstance(value, str) and value.strip():
                item[str(key)] = value.strip()
        if len(item) > 1:
            items.append(item)
    if not items:
        return None
    kind = "thread" if raw.get("kind") == "thread" else "list"
    total = raw.get("total")
    return Records(kind, max(total if isinstance(total, int) else 0, len(items)), tuple(items))


@dataclass(frozen=True)
class Extraction:
    url: str
    title: str
    lang: str
    description: str
    canonical: str
    author: str
    published: str
    site: str
    robots: str
    root: str
    blocks: tuple[Block, ...]
    links: tuple[Link, ...]
    media: tuple[Media, ...]
    forms: tuple[Form, ...]
    actions: tuple[Action, ...]
    hidden: tuple[HiddenText, ...]
    hidden_count: int
    jsonld: tuple[str, ...]
    records: Records | None = None

    def form(self, form_id: str) -> Form | None:
        return next((form for form in self.forms if form.id == form_id), None)

    def action(self, action_id: str) -> Action | None:
        return next((action for action in self.actions if action.id == action_id), None)

    def link(self, link_id: str) -> Link | None:
        return next((link for link in self.links if link.id == link_id), None)


def _value(raw: Any) -> FieldValue:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, list):
        return tuple(str(item) for item in raw)
    return "" if raw is None else str(raw)


def _field(raw: Mapping[str, Any]) -> Field:
    return Field(
        key=str(raw["key"]),
        label=str(raw.get("label", "")),
        type=str(raw.get("type", "text")),
        required=bool(raw.get("required", False)),
        value=_value(raw.get("value")),
        options=tuple(str(option) for option in raw.get("options", ())),
        placeholder=str(raw.get("placeholder", "")),
        widget=str(raw.get("widget", "")),
    )


def _form(raw: Mapping[str, Any]) -> Form:
    return Form(
        id=str(raw["id"]),
        name=str(raw.get("name", "")),
        method=str(raw.get("method", "")),
        action=str(raw.get("action", "")),
        fields=tuple(_field(field) for field in raw.get("fields", ())),
        submit=tuple(str(name) for name in raw.get("submit", ())),
    )


def parse(raw: Mapping[str, Any]) -> Extraction:
    return Extraction(
        url=str(raw.get("url", "")),
        title=str(raw.get("title", "")),
        lang=str(raw.get("lang", "")),
        description=str(raw.get("description", "")),
        canonical=str(raw.get("canonical", "")),
        author=str(raw.get("author", "")),
        published=str(raw.get("published", "")),
        site=str(raw.get("site", "")),
        robots=str(raw.get("robots", "")),
        root=str(raw.get("root", "")),
        blocks=tuple(raw.get("blocks", ())),
        links=tuple(
            Link(str(link["id"]), str(link["url"]), str(link.get("text", "")),
                 str(link.get("area", "nav")), bool(link.get("nofollow", False)))
            for link in raw.get("links", ())
        ),
        media=tuple(
            Media(str(m["id"]), str(m["url"]), str(m.get("alt", "")), int(m.get("width", 0)),
                  int(m.get("height", 0)))
            for m in raw.get("media", ())
        ),
        forms=tuple(_form(form) for form in raw.get("forms", ())),
        actions=tuple(
            Action(str(a["id"]), str(a.get("kind", "")), str(a.get("name", "")),
                   int(a.get("nth", 1)), str(a.get("area", "main")), str(a.get("state") or ""))
            for a in raw.get("actions", ())
        ),
        hidden=tuple(HiddenText(str(h["why"]), str(h["text"])) for h in raw.get("hidden", ())),
        hidden_count=int(raw.get("hiddenCount", 0)),
        jsonld=tuple(str(item) for item in raw.get("jsonld", ())),
        records=parse_records(raw.get("records")),
    )
