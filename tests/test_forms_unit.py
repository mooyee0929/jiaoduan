from __future__ import annotations

import asyncio
from typing import cast

import pytest

from jiaoduan.forms.drivers import web as web_drivers
from jiaoduan.forms.drivers.web import ListboxPopupDriver, marked_member
from jiaoduan.forms.fill import confirmed, toggle_word
from jiaoduan.forms.schema import (
    DriverContext,
    FieldKind,
    match_option,
    same_phone,
    same_text,
    same_value,
)
from jiaoduan.model import Action, Locator, Node, Role


@pytest.mark.parametrize("classes, chosen", [
    (["opt selected", "opt"], "Yes"),
    (["opt", "opt is-active"], "No"),
    (["opt", "opt"], None),
    (["opt on", "opt off"], None),
    (["btn", "btn primary chosen", "btn"], "No"),
])
def test_the_styled_member_is_the_one_with_extra_class_tokens(
    classes: list[str], chosen: str | None
) -> None:
    labels = ["Yes", "No", "Maybe"][: len(classes)]
    assert marked_member(labels, classes) == chosen


def test_a_doubled_text_value_is_not_confirmed() -> None:
    assert not confirmed("AdaAda", "Ada", FieldKind.TEXT)
    assert confirmed("(555) 123-4567", "5551234567", FieldKind.TEXT)
    assert confirmed("Master of Science (MS)", "Master of Science", FieldKind.COMBOBOX)
    assert confirmed("resume.pdf", "/tmp/x/resume.pdf", FieldKind.FILE)
    assert confirmed("on", "yes", FieldKind.TOGGLE)


def test_same_value_ignores_formatting_but_not_content() -> None:
    assert same_value("  Ada  Lovelace ", "ada lovelace")
    assert not same_value("Ada", "Adam")


@pytest.mark.parametrize("got, wanted, same", [
    ("(626) 423-4933", "6264234933", True),
    ("+1 (626) 423-4933", "6264234933", True),
    ("626-423-4933", "+1 626 423 4933", True),
    ("62642349336264234933", "6264234933", False),
    ("16264234933", "6264234933", False),
    ("+886 626 423 4933", "6264234933", True),
    ("(626) 423-4930", "6264234933", False),
    ("ext. 6264234933", "6264234933", False),
])
def test_a_phone_reformatted_by_the_page_is_the_same_number(
    got: str, wanted: str, same: bool
) -> None:
    assert same_phone(got, wanted) is same


def test_phone_reformatting_is_only_accepted_for_tel_fields() -> None:
    assert same_text("+1 (626) 423-4933", "6264234933", "tel")
    assert not same_text("+1 (626) 423-4933", "6264234933")
    assert confirmed("+1 (626) 423-4933", "6264234933", FieldKind.TEXT, "tel")
    assert not confirmed("AdaAda", "Ada", FieldKind.TEXT, "tel")
    assert not confirmed("20265", "2026", FieldKind.NUMBER)


def test_match_option_prefers_exact_then_unique_prefix() -> None:
    options = ["No", "Not sure", "Master of Science", "Master of Business Administration"]
    assert match_option(options, "no") == ("No", ())
    chosen, candidates = match_option(options, "Master")
    assert chosen is None and len(candidates) == 2
    assert match_option(options, "Master of Sci")[0] == "Master of Science"


def test_toggle_words() -> None:
    assert toggle_word("Checked") == "on" and toggle_word("0") == "off"


def test_match_option_treats_typographic_quotes_and_dashes_as_plain() -> None:
    options = ["Basic science master’s", "Other master’s degree", "Other graduate degree"]
    assert match_option(options, "Other master's degree") == ("Other master’s degree", ())
    assert match_option(["Jan – Mar", "Apr – Jun"], "Jan - Mar")[0] == "Jan – Mar"
    assert same_value("“Yes”", '"Yes"')


class _SlowVirtualList:
    """A 30-row virtual list that redraws a couple of reads after each scroll."""

    def __init__(self, redraw_after: int) -> None:
        self.rows = [f"School {i}" for i in range(30)]
        self.first = 0
        self.redraw_after = redraw_after
        self.pending = 0
        self.scrolls = 0

    def visible(self) -> list[Node]:
        return [
            Node(
                handle=f"row-{i}", role=Role.OPTION, native_role="option", name=self.rows[i],
                value=None, states=frozenset(), depth=1, actionable=True, container=False,
                locator=Locator(Role.OPTION, self.rows[i]),
            )
            for i in range(self.first, min(self.first + 8, len(self.rows)))
        ]

    async def act(self, handle: object, action: Action, budget: float = 0.0) -> None:
        self.scrolls += 1
        self.pending = self.redraw_after

    async def nodes(self) -> list[Node]:
        if self.pending:
            self.pending -= 1
            if not self.pending:
                self.first = min(self.first + 6, len(self.rows) - 8)
        return self.visible()


def test_listbox_waits_for_a_virtual_list_that_redraws_late() -> None:
    rows = _SlowVirtualList(redraw_after=2)
    ctx = cast(DriverContext, rows)
    found, candidates = asyncio.run(ListboxPopupDriver()._find(ctx, "School 20", rows.visible()))
    assert found is not None and found.name == "School 20"
    assert candidates == ()


def test_listbox_gives_up_once_the_list_stops_changing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web_drivers, "_SCROLL_REDRAW_WAIT", 0.2)
    rows = _SlowVirtualList(redraw_after=1)
    ctx = cast(DriverContext, rows)
    found, _ = asyncio.run(ListboxPopupDriver()._find(ctx, "Nowhere College", rows.visible()))
    assert found is None
    assert rows.first == len(rows.rows) - 8
    assert rows.scrolls < 10
