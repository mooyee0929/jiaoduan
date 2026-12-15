from __future__ import annotations

import asyncio
from typing import cast

import pytest

from jiaoduan.backends.web.forms import ListboxPopupDriver, marked_member
from jiaoduan.core.errors import NOT_ACTIONABLE, STALE_REF, LayerError
from jiaoduan.core.model import Action, Locator, Node, Role
from jiaoduan.forms.fill import confirmed, toggle_word
from jiaoduan.forms.schema import (
    DriverContext,
    FieldKind,
    match_option,
    same_phone,
    same_text,
    same_value,
)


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


class _RebuildingList:
    """A 30-row virtual list whose rows get new handles each time it rebuilds them.

    The tests rebuild it between the first reading and the first scroll, so the row the
    driver scrolls from is already gone, as happened on the Linux CI runner.
    """

    def __init__(self, error: str = STALE_REF) -> None:
        self.rows = [f"School {i}" for i in range(30)]
        self.first = 0
        self.build = 0
        self.error = error
        self.scrolls = 0

    def visible(self) -> list[Node]:
        return [
            Node(
                handle=(self.build, i), role=Role.OPTION, native_role="option",
                name=self.rows[i], value=None, states=frozenset(), depth=1, actionable=True,
                container=False, locator=Locator(Role.OPTION, self.rows[i]),
            )
            for i in range(self.first, min(self.first + 8, len(self.rows)))
        ]

    async def act(self, handle: object, action: Action, budget: float = 0.0) -> None:
        if not isinstance(handle, tuple) or handle[0] != self.build:
            raise LayerError(self.error, "the element left the page before it could be scrolled")
        self.scrolls += 1
        self.first = min(self.first + 6, len(self.rows) - 8)
        self.build += 2

    async def nodes(self) -> list[Node]:
        return self.visible()


def test_listbox_scrolls_again_from_a_fresh_row_when_the_list_rebuilt_it() -> None:
    rows = _RebuildingList()
    first = rows.visible()
    rows.build += 1
    found, candidates = asyncio.run(
        ListboxPopupDriver()._find(cast(DriverContext, rows), "School 20", first)
    )
    assert found is not None and found.name == "School 20"
    assert candidates == ()


def test_listbox_does_not_retry_errors_other_than_a_stale_row() -> None:
    rows = _RebuildingList(error=NOT_ACTIONABLE)
    first = rows.visible()
    rows.build += 1
    with pytest.raises(LayerError) as caught:
        asyncio.run(ListboxPopupDriver()._find(cast(DriverContext, rows), "School 20", first))
    assert caught.value.code == NOT_ACTIONABLE
    assert rows.scrolls == 0
