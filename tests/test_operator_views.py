"""What a person sees and sets: activity lines, `jiaoduan watch`, and settings."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from jiaoduan import cli
from jiaoduan.cli.watch import Paint, Watcher, format_entry
from jiaoduan.core.errors import BACKEND_UNAVAILABLE, INVALID_ARGS, LayerError
from jiaoduan.daemon import settings
from jiaoduan.daemon.activity import ActivityLog, describe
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
    assert json.loads(capsys.readouterr().out) == {"show_browser": True, "pointer": False}
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    cli.main(["init", "--client", "cursor", "--dry-run", "--json"])
    rows = json.loads(capsys.readouterr().out)
    assert [(r["client"], r["status"]) for r in rows] == [("cursor", "would-configure")]
