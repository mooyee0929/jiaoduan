"""What a person sees and sets: activity lines, `jiaoduan watch`, rules, and settings."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import pytest

from jiaoduan import cli
from jiaoduan.cli.commands import _parser
from jiaoduan.cli.watch import Paint, Watcher, format_entry
from jiaoduan.core.errors import BACKEND_UNAVAILABLE, INVALID_ARGS, LayerError
from jiaoduan.core.rules import RuleBook, parse_rules
from jiaoduan.daemon import settings
from jiaoduan.daemon.activity import ActivityLog, describe
from jiaoduan.daemon.presence import REASON_LIMIT
from jiaoduan.daemon.rule_views import duration, sheet_reason, status_payload, status_text
from jiaoduan.daemon.server import show_browser


def test_typed_text_is_never_described_only_its_length() -> None:
    assert describe("act", {"ref": "e4", "action": "set", "value": "s3cret!"}) == (
        "set e4 (7 characters)"
    )
    assert describe("act", {"ref": "e9", "action": "select", "value": "Taiwan"}) == (
        "select e9 Taiwan"
    )
    assert describe("fill", {"values": {"a": "x", "b": "y"}}) == "fill 2 fields"
    assert describe("request_approval", {"gate": "g3"}) == "asked you to approve g3"


def test_the_log_keeps_the_newest_entries_and_finds_the_gate_an_outcome_names() -> None:
    log = ActivityLog(size=3)
    for n in range(4):
        log.add("w1", "open", {"target": f"https://x/{n}"}, "web:1", "ok", ok=True)
    gated = log.add(
        "w1", "act", {"ref": "e2", "action": "press"}, "web:1",
        "gate=g5 waits for a person: button Submit", ok=False, code="COMMIT_GATED",
    )
    assert gated.gate == "g5"
    assert [e["seq"] for e in log.since(0)] == [3, 4, 5]
    assert [e["seq"] for e in log.since(4)] == [5]


class FakeDaemon:
    """Answers the two reads a watcher makes, and records what it was asked to do."""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self.gates: list[dict[str, Any]] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.online = True

    async def call(self, op: str, **arguments: Any) -> str:
        if not self.online:
            raise LayerError(BACKEND_UNAVAILABLE, "the daemon is not running")
        self.calls.append((op, arguments))
        if op == "activity":
            newer = [e for e in self.entries if e["seq"] > arguments["since"]]
            return json.dumps({"seq": len(self.entries), "entries": newer})
        if op == "operator_snapshot":
            return json.dumps({"version": "0.1.0", "agents": ["w1"], "gates": self.gates})
        return f"{op.split('_')[1]}d {arguments['id']}"


def _entry(seq: int, **extra: Any) -> dict[str, Any]:
    return {
        "seq": seq, "time": 0.0, "agent": "w1", "surface": "web:1", "op": "act",
        "summary": f"press e{seq}", "outcome": "delivered", "ok": True, "code": None,
        "gate": None, **extra,
    }


def test_watch_prints_each_entry_once_and_offers_a_new_gate_once() -> None:
    daemon = FakeDaemon()
    lines: list[str] = []
    answers = iter(["a"])

    async def ask(_: str) -> str:
        return next(answers)

    async def scenario() -> None:
        watcher = Watcher(daemon, lines.append, ask=ask, color=False)
        daemon.entries = [_entry(1)]
        await watcher.step()
        daemon.entries.append(_entry(2, ok=False, code="COMMIT_GATED", gate="g1"))
        daemon.gates = [{"id": "g1", "agent": "w1", "surface": "web:1", "what": "Submit"}]
        await watcher.step()
        await watcher.step()

    asyncio.run(scenario())
    text = "\n".join(lines)
    assert text.count("press e1") == 1 and text.count("press e2") == 1
    assert text.count("g1 waits for you") == 1
    assert ("gate_approve", {"id": "g1"}) in daemon.calls
    assert "approved g1" in text


def test_watch_without_a_terminal_says_how_to_approve_and_waits_for_the_daemon() -> None:
    daemon = FakeDaemon()
    daemon.online = False
    lines: list[str] = []

    async def scenario() -> None:
        watcher = Watcher(daemon, lines.append, ask=None, color=False)
        await watcher.step()
        await watcher.step()
        daemon.online = True
        daemon.gates = [{"id": "g2", "agent": "w1", "surface": "web:1", "what": "Pay"}]
        await watcher.step()

    asyncio.run(scenario())
    text = "\n".join(lines)
    assert text.count("not running") == 1
    assert "connected to jiaoduand 0.1.0" in text
    assert "jiaoduan gate approve g2" in text
    assert not any(op.startswith("gate_") for op, _ in daemon.calls)


def test_entries_are_colored_only_when_asked() -> None:
    entry = _entry(1)
    assert "\x1b[" not in format_entry(entry, Paint(False))
    assert "\x1b[" in format_entry(entry, Paint(True))


def test_a_long_outcome_is_cut_to_one_terminal_line() -> None:
    line = format_entry(_entry(1, outcome="web:2 " + "x" * 300), Paint(False))
    assert line.endswith("…")
    assert len(line) < 140


def test_settings_default_off_and_change_by_name(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    assert settings.load(path).show_browser is False
    assert settings.update("show-browser", "on", path).show_browser is True
    assert settings.load(path).show_browser is True
    with pytest.raises(LayerError) as unknown:
        settings.update("dark-mode", "on", path)
    assert unknown.value.code == INVALID_ARGS
    with pytest.raises(LayerError):
        settings.update("show-browser", "maybe", path)


def test_a_broken_settings_file_is_reported_not_ignored(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(LayerError) as caught:
        settings.load(path)
    assert "fix or delete" in (caught.value.hint or "")


def test_the_environment_wins_over_the_saved_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JIAODUAN_HOME", str(tmp_path))
    monkeypatch.delenv("JIAODUAN_HEADED", raising=False)
    settings.update("show-browser", "on")
    assert show_browser() is True
    monkeypatch.setenv("JIAODUAN_HEADED", "0")
    assert show_browser() is False


def test_settings_and_init_speak_json_for_the_menu_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("JIAODUAN_HOME", str(tmp_path / "jh"))
    cli.main(["settings", "show-browser", "on", "--json"])
    assert json.loads(capsys.readouterr().out) == {
        "show_browser": True, "pointer": False, "own_chrome": False,
    }
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    cli.main(["init", "--client", "cursor", "--dry-run", "--json"])
    rows = json.loads(capsys.readouterr().out)
    assert [(r["client"], r["status"]) for r in rows] == [("cursor", "would-configure")]


RULES = """
expires = "8h"
trusted = ["https://jobs.example", "app:Notes"]

[[rule]]
id = "greenhouse-submit"
agent = "job-*"
where = "https://boards.example"
action = "press"
label = "(?i)submit"
max = 10
per = "1d"

[[rule]]
id = "notes-send"
where = "app:Notes"
action = "key"
max = 3
per = "90m"
require_clean = false
"""


def test_rules_subcommands_parse() -> None:
    parser = _parser()
    applied = parser.parse_args(["rules", "apply", "rules.toml"])
    assert (applied.command, applied.rules_command) == ("rules", "apply")
    assert applied.file == "rules.toml"
    status = parser.parse_args(["rules", "status", "--json"])
    assert (status.rules_command, status.json) == ("status", True)
    assert parser.parse_args(["rules", "clear"]).rules_command == "clear"
    with pytest.raises(SystemExit):
        parser.parse_args(["rules", "apply"])


def test_watch_shows_an_auto_approval_apart_from_one_a_person_gave() -> None:
    auto = _entry(
        3, op="auto", summary="auto-approved g12 by rule greenhouse-submit",
        outcome="press button Submit application", rule="greenhouse-submit",
    )
    line = format_entry(auto, Paint(False))
    assert "auto-approved g12 by rule greenhouse-submit" in line
    assert "press button Submit application" in line and "waits for you" not in line
    person = _entry(4, op="request_approval", summary="asked you to approve g13",
                    outcome="approved g13; now repeat the same call with gate=g13")
    assert format_entry(auto, Paint(True)) != format_entry(auto, Paint(False))
    assert "auto-approved" not in format_entry(person, Paint(False))


class RulesDaemon(FakeDaemon):
    async def call(self, op: str, **arguments: Any) -> str:
        if op == "operator_snapshot":
            return json.dumps({"version": "0.2.0", "agents": [], "gates": [],
                               "rules": {"active": True, "expires_at": 0.0, "rules": [{}, {}]}})
        return await super().call(op, **arguments)


def test_watch_says_when_rules_are_in_force() -> None:
    lines: list[str] = []
    asyncio.run(Watcher(RulesDaemon(), lines.append, ask=None, color=False).step())
    assert "rules: 2 active until" in lines[0]


def test_rule_status_lists_use_expiry_and_trusted_places() -> None:
    now = 1_000_000.0
    ruleset = parse_rules(RULES, now=now)
    book = RuleBook()
    book.load(ruleset, now)
    book.consume(ruleset.rules[0], now)
    payload = status_payload(book, ruleset, now + 1)
    assert payload["active"] is True and payload["trusted"] == ["app:Notes", "https://jobs.example"]
    text = status_text(payload)
    lines = text.splitlines()
    assert lines[0].startswith("2 rules active until ") and ruleset.digest[:12] in lines[0]
    assert "greenhouse-submit: used 1/10 per 1d; press by job-* at https://boards.example" in text
    assert "notes-send: used 0/3 per 90m; key by * at app:Notes even after untrusted reads" in text
    assert lines[-1] == "trusted: app:Notes, https://jobs.example"
    expired = status_payload(book, ruleset, now + 9 * 3600)
    assert expired["active"] is False and expired["rules"] == []
    assert status_text(expired).startswith("no rules are active (the last set expired at ")
    book.clear()
    assert status_text(status_payload(book, None, now)) == (
        "no rules are active; every commit waits for a person"
    )


def test_durations_read_back_as_a_rules_file_writes_them() -> None:
    assert [duration(s) for s in (86400, 8 * 3600, 5400, 90, 45)] == [
        "1d", "8h", "90m", "90s", "45s"
    ]


def test_the_apply_sheet_leads_with_what_the_person_must_check() -> None:
    ruleset = parse_rules(RULES, now=1_000_000.0)
    reason = sheet_reason(ruleset)
    assert reason.startswith("apply 2 auto-approval rules until ")
    assert len(reason) <= REASON_LIMIT
    assert reason.index(ruleset.digest[:12]) < reason.index("greenhouse-submit")
    assert "trusted: app:Notes, https://jobs.example" in reason


def test_rules_status_without_a_daemon_says_none_are_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = Path("/tmp") / f"rs-{os.getpid()}-{tmp_path.name[-6:]}"
    monkeypatch.setenv("JIAODUAN_HOME", str(home))
    try:
        cli.main(["rules", "status"])
        assert capsys.readouterr().out.startswith("no rules are active")
        cli.main(["rules", "status", "--json"])
        assert json.loads(capsys.readouterr().out)["active"] is False
        cli.main(["rules", "clear"])
        assert capsys.readouterr().out.startswith("no rules are active")
        assert list(home.iterdir()) == []
    finally:
        home.rmdir()


def test_a_bad_rules_file_is_refused_before_reaching_the_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("JIAODUAN_HOME", str(tmp_path / "home"))
    path = tmp_path / "rules.toml"
    path.write_text(RULES.replace("https://boards.example", "https://*.example"), encoding="utf-8")
    for args in (["rules", "apply", str(path)], ["rules", "apply", str(tmp_path / "none")]):
        with pytest.raises(SystemExit):
            cli.main(args)
        assert "INVALID_ARGS" in capsys.readouterr().err
    assert not (tmp_path / "home").exists()


def test_an_auto_approval_entry_carries_its_rule_and_no_gate() -> None:
    log = ActivityLog()
    entry = log.note("w1", "auto", "auto-approved g4 by rule r1", "press button Pay",
                     surface="web:1", rule="r1")
    assert (entry.gate, entry.rule, entry.ok, entry.surface) == (None, "r1", True, "web:1")
    assert log.since(0)[0]["summary"] == "auto-approved g4 by rule r1"


def test_watch_shows_what_the_agent_read_under_the_gate() -> None:
    daemon = FakeDaemon()
    lines: list[str] = []
    note = "this agent has read untrusted sources: https://evil.example"

    async def ask(_: str) -> str:
        return ""

    async def scenario() -> None:
        watcher = Watcher(daemon, lines.append, ask=ask, color=False)
        daemon.gates = [
            {"id": "g1", "agent": "w1", "surface": "web:1", "what": "Submit", "notes": [note]}
        ]
        await watcher.step()

    asyncio.run(scenario())
    assert note in "\n".join(lines)
