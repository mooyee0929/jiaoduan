from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import pytest

from jiaoduan.core.errors import LayerError
from jiaoduan.core.gate import Gate, GateRequest, GateStatus, Policy
from jiaoduan.core.model import Ref, SurfaceId
from jiaoduan.core.rules import (
    MAX_LIFETIME,
    Attempt,
    RuleBook,
    parse_duration,
    parse_rules,
    where_of,
)

S = SurfaceId("fake:1")
T0 = 1_000_000.0
GH = "https://boards.greenhouse.io"

RULES = f"""
expires = "8h"
trusted = ["HTTPS://Docs.Example.com:443/", "app:Notes"]

[[rule]]
id = "greenhouse-submit"
agent = "job-*"
where = "{GH}"
action = "press"
label = "(?i)submit application"
max = 2
per = "1d"
"""


@dataclass
class FakeTaint:
    clean: bool = True
    lines: tuple[str, ...] = ()

    def notes(self) -> tuple[str, ...]:
        return self.lines


@dataclass
class Clock:
    now: float = T0

    def __call__(self) -> float:
        return self.now


@dataclass
class Setup:
    gate: Gate
    clock: Clock
    autos: list[GateRequest] = field(default_factory=list)


def setup(text: str = RULES, policy: Policy = Policy.ASK) -> Setup:
    clock = Clock()
    book = RuleBook()
    book.load(parse_rules(text, now=clock.now), clock.now)
    made = Setup(Gate(policy, book, clock), clock)
    made.gate.on_auto = made.autos.append
    return made


def press(
    gate: Gate,
    *,
    agent: str = "job-1",
    where: str = GH,
    action: str = "press",
    label: str = "Submit application",
    taint: FakeTaint | None = None,
    blind: bool = False,
    token: str | None = None,
) -> None:
    gate.require(
        agent=agent, surface=S, ref=Ref("e1"), action=action, what="button Submit",
        token=token, where=where, label=label,
        taint=FakeTaint() if taint is None else taint, blind=blind,
    )


def gated(call: object) -> LayerError:
    assert callable(call)
    with pytest.raises(LayerError) as caught:
        call()
    assert caught.value.code == "COMMIT_GATED"
    return caught.value


def rule_text(**fields: str) -> str:
    body = {
        "id": '"r"', "where": f'"{GH}"', "action": '"press"', "max": "1", "per": '"1h"',
    }
    body.update(fields)
    lines = "\n".join(f"{k} = {v}" for k, v in body.items() if v != "")
    return f'expires = "1h"\n[[rule]]\n{lines}\n'


# parsing


def test_parse_reads_every_field_and_normalises_trusted() -> None:
    ruleset = parse_rules(RULES, now=T0)
    (rule,) = ruleset.rules
    assert (rule.id, rule.agent, rule.where) == ("greenhouse-submit", "job-*", GH)
    assert rule.action == "press"
    assert rule.label is not None and rule.label.pattern == "(?i)submit application"
    assert (rule.max, rule.per, rule.require_clean) == (2, 86400.0, True)
    assert ruleset.trusted == frozenset({"https://docs.example.com", "app:Notes"})
    assert ruleset.expires_at == T0 + 8 * 3600
    assert ruleset.digest == hashlib.sha256(RULES.encode()).hexdigest()


def test_agent_defaults_to_any_and_label_to_none() -> None:
    (rule,) = parse_rules(rule_text(), now=T0).rules
    assert rule.agent == "*" and rule.label is None


@pytest.mark.parametrize(
    ("text", "seconds"), [("90s", 90.0), ("30m", 1800.0), ("8h", 28800.0), ("1d", 86400.0)]
)
def test_durations(text: str, seconds: float) -> None:
    assert parse_duration(text, "per") == seconds


@pytest.mark.parametrize("text", ["0s", "1w", "8", "h", "-1h", "1.5h", 30])
def test_bad_durations_are_rejected(text: object) -> None:
    with pytest.raises(LayerError):
        parse_duration(text, "per")


@pytest.mark.parametrize(
    "where",
    [
        '"*"', '"https://*.greenhouse.io"', '"https://boards.greenhouse.io?"',
        '"https://[ab].example"', '""', '"   "', '"app:"', '"app:Mail*"',
        '"ftp://example.com"', '"boards.greenhouse.io"', '"https://x.com/jobs"',
        '"https://x.com/?q=1"', '"https://user:pw@x.com"', '"https://x.com:99999"', "3", "",
    ],
)
def test_where_must_name_one_place_exactly(where: str) -> None:
    with pytest.raises(LayerError) as caught:
        parse_rules(rule_text(where=where), now=T0)
    assert caught.value.code == "INVALID_ARGS" and "'r'" in caught.value.message


@pytest.mark.parametrize(
    ("where", "normal"),
    [
        ('"HTTPS://Boards.Greenhouse.IO:443"', GH),
        ('"https://boards.greenhouse.io/"', GH),
        ('"http://localhost:8080"', "http://localhost:8080"),
        ('"http://x.com:80"', "http://x.com"),
        ('"app:Google Chrome"', "app:Google Chrome"),
    ],
)
def test_where_is_normalised(where: str, normal: str) -> None:
    (rule,) = parse_rules(rule_text(where=where), now=T0).rules
    assert rule.where == normal


@pytest.mark.parametrize("entry", ['"*"', '"https://x.com/path"', '"app:"', '""'])
def test_trusted_entries_obey_the_where_rules(entry: str) -> None:
    with pytest.raises(LayerError):
        parse_rules(f"trusted = [{entry}]\n" + rule_text(), now=T0)


@pytest.mark.parametrize("expires", ['"25h"', '"2d"', '"0s"', "", '"forever"'])
def test_expires_is_required_and_at_most_a_day(expires: str) -> None:
    head = f"expires = {expires}\n" if expires else ""
    body = rule_text().split("\n", 1)[1]
    with pytest.raises(LayerError) as caught:
        parse_rules(head + body, now=T0)
    assert "expires" in caught.value.message


def test_a_full_day_is_allowed() -> None:
    ruleset = parse_rules(rule_text().replace('"1h"', '"24h"', 1), now=T0)
    assert ruleset.expires_at == T0 + MAX_LIFETIME


def test_duplicate_ids_are_rejected() -> None:
    text = rule_text() + rule_text().split("\n", 1)[1]
    with pytest.raises(LayerError) as caught:
        parse_rules(text, now=T0)
    assert "twice" in caught.value.message


@pytest.mark.parametrize(
    ("fields", "problem"),
    [
        ({"action": '"click"'}, "unknown"),
        ({"action": '"adapter:"'}, "unknown"),
        ({"action": '"adapter:*"'}, "unknown"),
        ({"action": ""}, "missing"),
        ({"label": '"("'}, "regular expression"),
        ({"label": '""'}, "label"),
        ({"max": "0"}, "max"),
        ({"max": "true"}, "max"),
        ({"max": '"3"'}, "max"),
        ({"per": '"0m"'}, "per"),
        ({"per": ""}, "per"),
        ({"require_clean": '"no"'}, "require_clean"),
        ({"agent": '""'}, "agent"),
        ({"colour": '"red"'}, "unknown keys"),
    ],
)
def test_bad_rule_fields_are_rejected_naming_the_rule(fields: dict[str, str], problem: str) -> None:
    with pytest.raises(LayerError) as caught:
        parse_rules(rule_text(**fields), now=T0)
    assert problem in caught.value.message and "'r'" in caught.value.message


@pytest.mark.parametrize(
    "text",
    [
        "expires = \"1h\"\n",
        "expires = \"1h\"\nrules = 1\n",
        "not toml [",
        "expires = \"1h\"\ntrusted = \"https://x.com\"\n",
        "expires = \"1h\"\n[[rule]]\nwhere = \"https://x.com\"\n",
    ],
)
def test_malformed_files_are_rejected(text: str) -> None:
    with pytest.raises(LayerError) as caught:
        parse_rules(text, now=T0)
    assert caught.value.code == "INVALID_ARGS"


def test_where_of_gives_the_form_rules_use() -> None:
    assert where_of("web", "HTTPS://Boards.Greenhouse.io:443/jobs/1?x=2") == GH
    assert where_of("web", "http://localhost:8080/a") == "http://localhost:8080"
    assert where_of("web", "about:blank") == ""
    assert where_of("web", "file:///tmp/x.html") == ""
    assert where_of("mac", "Notes") == "app:Notes"
    assert where_of("mac", "") == ""
    assert where_of("other", "https://x.com") == ""


# the book


def attempt(**changes: object) -> Attempt:
    base: dict[str, object] = {
        "agent": "job-1", "where": GH, "action": "press", "label": "Submit application",
        "clean": True, "blind": False,
    }
    base.update(changes)
    return Attempt(**base)  # type: ignore[arg-type]


def book(text: str = RULES) -> RuleBook:
    made = RuleBook()
    made.load(parse_rules(text, now=T0), T0)
    return made


def test_match_has_no_side_effects_and_consume_uses_quota() -> None:
    rules = book()
    rule = rules.match(attempt(), T0)
    assert rule is not None and rules.match(attempt(), T0) is rule
    assert rules.status(T0)[0].used == 0
    rules.consume(rule, T0)
    rules.consume(rule, T0 + 1)
    assert rules.status(T0 + 1)[0].used == 2
    assert rules.match(attempt(), T0 + 2) is None


def test_quota_is_a_sliding_window() -> None:
    rules = book(RULES.replace('per = "1d"', 'per = "1h"'))
    rule = rules.match(attempt(), T0)
    assert rule is not None
    rules.consume(rule, T0)
    rules.consume(rule, T0 + 1800)
    assert rules.match(attempt(), T0 + 3599) is None
    assert rules.match(attempt(), T0 + 3600) is rule
    assert rules.status(T0 + 3600)[0].used == 1


def test_a_later_rule_matches_when_the_first_is_used_up() -> None:
    second = RULES.replace('id = "greenhouse-submit"', 'id = "spare"').split("\n", 3)[3]
    rules = book(RULES + second)
    first = rules.match(attempt(), T0)
    assert first is not None and first.id == "greenhouse-submit"
    rules.consume(first, T0)
    rules.consume(first, T0)
    spare = rules.match(attempt(), T0)
    assert spare is not None and spare.id == "spare"


@pytest.mark.parametrize(
    ("rule_action", "action", "blind", "matches"),
    [
        ("press", "press", False, True),
        ("press", "double", False, True),
        ("press", "key", False, False),
        ("press", "pointer:click@1,2", False, False),
        ("key", "key", False, True),
        ("key", "key:Enter", False, True),
        ("key", "press", False, False),
        ("pointer", "pointer:click@1,2", False, True),
        ("pointer", "pointer:click@1,2", True, False),
        ("pointer", "press", False, False),
        ("adapter:submit_app", "adapter:submit_app", False, True),
        ("adapter:submit_app", "adapter:other", False, False),
        ("press", "press", True, False),
    ],
)
def test_actions(rule_action: str, action: str, blind: bool, matches: bool) -> None:
    rules = book(rule_text(action=f'"{rule_action}"'))
    found = rules.match(attempt(action=action, blind=blind, label=""), T0)
    assert (found is not None) is matches


def test_label_is_searched_in_the_element_name() -> None:
    rules = book()
    assert rules.match(attempt(label="Please SUBMIT APPLICATION now"), T0) is not None
    assert rules.match(attempt(label="Submit"), T0) is None
    assert rules.match(attempt(label=""), T0) is None


def test_other_agents_and_places_cannot_use_the_rule() -> None:
    rules = book()
    assert rules.match(attempt(agent="mail-1"), T0) is None
    assert rules.match(attempt(where="https://evil.example"), T0) is None
    assert rules.match(attempt(where="http://boards.greenhouse.io"), T0) is None
    assert rules.match(attempt(where=""), T0) is None


def test_app_where_compares_case_insensitively_and_only_with_apps() -> None:
    rules = book(rule_text(where='"app:Notes"'))
    assert rules.match(attempt(where="app:notes", label=""), T0) is not None
    assert rules.match(attempt(where="app:Mail", label=""), T0) is None


def test_unclean_attempts_need_require_clean_false() -> None:
    assert book().match(attempt(clean=False), T0) is None
    lax = book(rule_text(require_clean="false"))
    assert lax.match(attempt(clean=False, label=""), T0) is not None


def test_expiry_and_clear_turn_the_book_off() -> None:
    rules = book()
    assert rules.active(T0) and rules.expires_at() == T0 + 8 * 3600
    assert rules.trusted(T0) == frozenset({"https://docs.example.com", "app:Notes"})
    late = T0 + 8 * 3600
    assert not rules.active(late) and rules.match(attempt(), late) is None
    assert rules.trusted(late) == frozenset()
    rules.clear()
    assert rules.expires_at() is None and rules.status(T0) == [] and not rules.active(T0)


def test_load_replaces_the_rules_and_resets_counts() -> None:
    rules = book()
    rule = rules.match(attempt(), T0)
    assert rule is not None
    rules.consume(rule, T0)
    rules.load(parse_rules(RULES, now=T0 + 10), T0 + 10)
    assert rules.status(T0 + 10)[0].used == 0


def test_load_refuses_rules_that_already_expired() -> None:
    with pytest.raises(LayerError):
        RuleBook().load(parse_rules(RULES, now=T0), T0 + 9 * 3600)


def test_consume_refuses_a_rule_that_is_not_loaded() -> None:
    rule = parse_rules(RULES, now=T0).rules[0]
    with pytest.raises(LayerError):
        RuleBook().consume(rule, T0)


# the gate with rules


def test_a_matching_commit_is_auto_approved_and_uses_quota() -> None:
    made = setup()
    press(made.gate, taint=FakeTaint(lines=("the input copies text from https://docs.example.com",)))
    (auto,) = made.autos
    assert auto.status is GateStatus.AUTO and auto.rule == "greenhouse-submit"
    assert auto.notes == ("the input copies text from https://docs.example.com",)
    assert made.gate.pending() == [] and made.gate.requests() == [auto]
    assert made.gate.rules.status(made.clock.now)[0].used == 1


def test_an_auto_approval_is_not_a_token_and_cannot_be_approved() -> None:
    made = setup()
    press(made.gate)
    gate_id = made.autos[0].id
    with pytest.raises(LayerError):
        made.gate.approve(gate_id)
    made.gate.rules.clear()
    gated(lambda: press(made.gate, token=gate_id))


def test_used_up_quota_files_a_gate() -> None:
    made = setup(RULES.replace('per = "1d"', 'per = "1h"'))
    press(made.gate)
    press(made.gate)
    error = gated(lambda: press(made.gate))
    assert len(made.autos) == 2 and len(made.gate.pending()) == 1
    assert "gate=g3" in error.message
    made.clock.now += 3600
    press(made.gate)
    assert len(made.autos) == 3


def test_expired_rules_file_a_gate() -> None:
    made = setup()
    made.clock.now += 8 * 3600
    gated(lambda: press(made.gate))
    assert made.autos == []


def test_deny_wins_over_rules() -> None:
    made = setup(policy=Policy.DENY)
    with pytest.raises(LayerError) as caught:
        press(made.gate)
    assert caught.value.code == "COMMIT_DENIED"
    assert made.autos == [] and made.gate.rules.status(T0)[0].used == 0


def test_allow_returns_before_rules() -> None:
    made = setup(policy=Policy.ALLOW)
    press(made.gate)
    assert made.autos == [] and made.gate.requests() == []
    assert made.gate.rules.status(T0)[0].used == 0


def test_an_unknown_taint_is_not_clean() -> None:
    made = setup()
    gated(
        lambda: made.gate.require(
            agent="job-1", surface=S, ref=Ref("e1"), action="press", what="x", token=None,
            where=GH, label="Submit application",
        )
    )
    assert made.autos == []


def test_an_unclean_agent_waits_and_the_notes_reach_the_message() -> None:
    made = setup()
    notes = (
        "the input copies text from https://evil.example",
        "this agent has read untrusted sources: https://evil.example",
    )
    error = gated(lambda: press(made.gate, taint=FakeTaint(clean=False, lines=notes)))
    assert made.autos == []
    assert error.message.endswith("; " + "; ".join(notes))
    assert made.gate.pending()[0].notes == notes


def test_require_clean_false_lets_an_unclean_agent_through() -> None:
    made = setup(RULES.replace('per = "1d"', 'per = "1d"\nrequire_clean = false'))
    press(made.gate, taint=FakeTaint(clean=False))
    assert len(made.autos) == 1


def test_another_agent_or_origin_cannot_borrow_the_rule() -> None:
    made = setup()
    gated(lambda: press(made.gate, agent="mail-1"))
    gated(lambda: press(made.gate, where="https://evil.example"))
    assert made.autos == [] and made.gate.rules.status(T0)[0].used == 0


def test_a_blind_pointer_is_never_auto_approved() -> None:
    made = setup(rule_text(action='"pointer"', agent='"*"', require_clean="false"))
    gated(lambda: press(made.gate, action="pointer:click@10,10", label="", blind=True))
    assert made.autos == []
    press(made.gate, action="pointer:click@10,10", label="")
    assert len(made.autos) == 1


def test_a_token_still_works_and_is_checked_before_rules() -> None:
    made = setup()
    gated(lambda: press(made.gate, agent="mail-1"))
    gate_id = made.gate.pending()[0].id
    made.gate.approve(gate_id)
    press(made.gate, agent="mail-1", token=gate_id)
    assert made.autos == []


def test_on_auto_is_optional() -> None:
    made = setup()
    made.gate.on_auto = None
    press(made.gate)
    assert made.gate.requests()[0].status is GateStatus.AUTO


def test_without_rules_the_gate_files_as_before() -> None:
    gate = Gate(Policy.ASK)
    error = gated(lambda: press(gate))
    assert error.message == "gate=g1 waits for a person: button Submit"
    assert gate.pending()[0].notes == ()


def test_gate_trusted_reads_the_gate_clock() -> None:
    made = setup()
    assert made.gate.trusted() == frozenset({"https://docs.example.com", "app:Notes"})
    made.clock.now += 25 * 3600
    assert made.gate.trusted() == frozenset()
