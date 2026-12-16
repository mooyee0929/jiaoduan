"""The daemon over its real Unix socket, with scripted backends instead of a browser."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from jiaoduan import cli
from jiaoduan.adapters.registry import AdapterRegistry
from jiaoduan.cli.commands import confirm_at_terminal
from jiaoduan.core.errors import LayerError
from jiaoduan.core.gate import Gate
from jiaoduan.core.model import Surface, SurfaceId
from jiaoduan.core.provenance import Taint
from jiaoduan.daemon.client import Client
from jiaoduan.daemon.presence import PresenceCheck, default_presence
from jiaoduan.daemon.server import Daemon
from jiaoduan.engine import Engine
from tests.fakes import FakeBackend, button, form, textbox


class Windows(FakeBackend):
    """One fake page per open call, so several agents can each hold their own."""

    def __init__(self) -> None:
        super().__init__([])
        self.opened: list[SurfaceId] = []
        self.lock = asyncio.Lock()

    async def open(self, target: str, *, guard: bool = True) -> Surface:
        async with self.lock:
            surface = SurfaceId(f"fake:{len(self.opened) + 1}")
            self.opened.append(surface)
        return await self.describe(surface)

    async def surfaces(self) -> list[Surface]:
        return [await self.describe(s) for s in self.opened]

    async def read_tree(self, surface: SurfaceId) -> list:  # type: ignore[type-arg]
        number = int(surface.split(":")[1])
        return [form(number * 100, f"Form {number}", textbox(number * 100 + 1, "Name"),
                     button(number * 100 + 2, "Next"))]


class SubmitWindows(Windows):
    """Pages whose only button commits, so pressing it files a gate."""

    async def read_tree(self, surface: SurfaceId) -> list:  # type: ignore[type-arg]
        number = int(surface.split(":")[1])
        return [form(number * 100, f"Form {number}", button(number * 100 + 2, "Submit"))]


class Person:
    """Stands in for the authentication sheet: remembers what it was asked, answers as told."""

    name = "fake"

    def __init__(self, approves: bool) -> None:
        self.approves = approves
        self.asked: list[str] = []

    async def confirm(self, reason: str) -> None:
        self.asked.append(reason)
        if not self.approves:
            raise LayerError("COMMIT_DENIED", "not approved: cancelled")


@asynccontextmanager
async def running(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: Windows | None = None,
    presence: PresenceCheck | None = None,
    idle_seconds: float = 60,
) -> AsyncIterator[Daemon]:
    home = Path("/tmp") / f"al-{os.getpid()}-{tmp_path.name[-6:]}"
    home.mkdir(mode=0o700, exist_ok=True)
    monkeypatch.setenv("JIAODUAN_HOME", str(home))
    engine = Engine({"fake": backend or Windows()}, gate=Gate(), adapters=AdapterRegistry(()))
    server = Daemon(
        engine, idle_seconds=idle_seconds, presence=presence or Person(approves=False)
    )
    socket = home / "d.sock"
    task = asyncio.create_task(server.run(socket))
    for _ in range(100):
        if socket.exists():
            break
        await asyncio.sleep(0.01)
    try:
        yield server
    finally:
        server.stop()
        await task
        home.rmdir()


@asynccontextmanager
async def daemon(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: Windows | None = None,
    presence: PresenceCheck | None = None,
    idle_seconds: float = 60,
) -> AsyncIterator[Windows]:
    backend = backend or Windows()
    async with running(tmp_path, monkeypatch, backend, presence, idle_seconds):
        yield backend


def test_four_agents_work_in_parallel_without_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def worker(name: str) -> str:
        async with Client(name, spawn=False) as client:
            opened = await client.call("open", target="fake://x", kind="fake")
            surface = opened.split()[0]
            seen = await client.call("observe", surface=surface)
            ref = next(line for line in seen.splitlines() if '"Next"' in line)
            await client.call("act", ref=ref.split("[")[1].split("]")[0], action="press")
            return surface

    async def scenario() -> tuple[list[str], int]:
        async with daemon(tmp_path, monkeypatch) as backend:
            surfaces = await asyncio.gather(*(worker(f"w{i}") for i in range(4)))
            return list(surfaces), len(backend.performed)

    surfaces, presses = asyncio.run(scenario())
    assert len(set(surfaces)) == 4
    assert presses == 4


def test_a_dropped_connection_releases_its_claims(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> str:
        async with daemon(tmp_path, monkeypatch):
            async with Client("first", spawn=False) as first:
                surface = (await first.call("open", target="fake://x", kind="fake")).split()[0]
                async with Client("second", spawn=False) as second:
                    with pytest.raises(LayerError) as caught:
                        await second.call("observe", surface=surface)
                    assert caught.value.code == "SURFACE_CLAIMED"
            await asyncio.sleep(0.05)
            async with Client("second", spawn=False) as second:
                return await second.call("observe", surface=surface)

    assert 'textbox "Name"' in asyncio.run(scenario())


def test_an_agent_connection_cannot_use_operator_operations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        async with daemon(tmp_path, monkeypatch), Client("w1", spawn=False) as client:
            for op in ("gate_approve", "operator_snapshot"):
                with pytest.raises(LayerError) as caught:
                    await client.call(op, id="g1")
                assert "unknown operation" in caught.value.message

    asyncio.run(scenario())


def test_operator_snapshot_reports_surfaces_without_leaking_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    async def scenario() -> dict[str, object]:
        async with daemon(tmp_path, monkeypatch), Client("w1", spawn=False) as agent:
            await agent.call("open", target="fake://demo", kind="fake")
            async with Client("menu", role="operator", spawn=False) as op:
                return json.loads(await op.call("operator_snapshot"))  # type: ignore[no-any-return]

    snap = asyncio.run(scenario())
    assert snap["policy"] == "ask"
    assert snap["agents"] == ["w1"]
    surfaces = snap["surfaces"]
    assert isinstance(surfaces, list) and len(surfaces) == 1
    assert surfaces[0]["owner"] == "w1"


def test_a_polling_operator_does_not_keep_an_idle_daemon_alive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> bool:
        async with daemon(tmp_path, monkeypatch, idle_seconds=0.3):
            for _ in range(60):
                try:
                    async with Client("menu", role="operator", spawn=False) as menu:
                        await menu.call("gate_list")
                except LayerError:
                    return True
                await asyncio.sleep(0.05)
            return False

    assert asyncio.run(scenario()), "the daemon stayed up while only an operator polled"


def _ref(listing: str, name: str) -> str:
    line = next(line for line in listing.splitlines() if f'"{name}"' in line)
    return "e" + line.split("[e")[1].split("]")[0]


async def _press_submit(agent: Client) -> tuple[str, str]:
    """Open a page, press its Submit button, and return the ref and the gate it filed."""
    await agent.call("open", target="fake://form", kind="fake")
    ref = _ref(await agent.call("observe"), "Submit")
    with pytest.raises(LayerError) as gated:
        await agent.call("act", ref=ref, action="press")
    assert gated.value.code == "COMMIT_GATED"
    return ref, gated.value.message.split("gate=")[1].split(" ")[0]


def test_an_agent_that_claims_the_operator_role_still_needs_the_person(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = Person(approves=False)
    backend = SubmitWindows()

    async def scenario() -> None:
        async with daemon(tmp_path, monkeypatch, backend, person), Client(
            "w1", spawn=False
        ) as agent:
            ref, gate_id = await _press_submit(agent)
            async with Client("w1", role="operator", spawn=False) as impostor:
                with pytest.raises(LayerError) as refused:
                    await impostor.call("gate_approve", id=gate_id)
                assert refused.value.code == "COMMIT_DENIED"
                assert gate_id in await impostor.call("gate_list")
            with pytest.raises(LayerError) as still:
                await agent.call("act", ref=ref, action="press", gate=gate_id)
            assert still.value.code == "COMMIT_GATED"

    asyncio.run(scenario())
    assert len(person.asked) == 1 and "Submit" in person.asked[0]
    assert backend.performed == []


def test_the_person_approving_lets_the_agent_commit_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = Person(approves=True)
    backend = SubmitWindows()

    async def scenario() -> str:
        async with daemon(tmp_path, monkeypatch, backend, person), Client(
            "w1", spawn=False
        ) as agent:
            ref, gate_id = await _press_submit(agent)
            async with Client("menu", role="operator", spawn=False) as operator:
                assert await operator.call("gate_approve", id=gate_id) == f"approved {gate_id}"
            return await agent.call("act", ref=ref, action="press", gate=gate_id)

    assert "press button" in asyncio.run(scenario())
    assert person.asked and "g1" in person.asked[0]
    assert len(backend.performed) == 1


def test_approving_an_unknown_gate_never_asks_the_person(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = Person(approves=True)

    async def scenario() -> None:
        async with daemon(tmp_path, monkeypatch, presence=person), Client(
            "menu", role="operator", spawn=False
        ) as operator:
            with pytest.raises(LayerError) as missing:
                await operator.call("gate_approve", id="g9")
            assert missing.value.code == "NOT_FOUND"

    asyncio.run(scenario())
    assert person.asked == []


class Terminal(io.TextIOBase):
    """Separate input and output, like a real terminal."""

    def __init__(self, typed: str) -> None:
        self.typed = io.StringIO(typed)
        self.shown = io.StringIO()

    def readline(self, size: int | None = -1) -> str:  # type: ignore[override]
        return self.typed.readline()

    def write(self, text: str) -> int:
        return self.shown.write(text)


def test_approval_needs_a_yes_typed_at_a_terminal() -> None:
    terminal = Terminal("y\n")
    confirm_at_terminal("approve g1?", lambda: terminal)  # type: ignore[arg-type,return-value]
    assert terminal.shown.getvalue() == "approve g1? [y/N] "
    with pytest.raises(LayerError) as declined:
        confirm_at_terminal("approve g1?", lambda: Terminal("\n"))  # type: ignore[arg-type,return-value]
    assert declined.value.code == "COMMIT_DENIED"

    def no_terminal() -> Terminal:
        raise OSError(6, "Device not configured")

    with pytest.raises(LayerError) as refused:
        confirm_at_terminal("approve g1?", no_terminal)
    assert refused.value.code == "PERMISSION_DENIED"


class TouchPerson(Person):
    """A person behind the Touch ID sheet, so agents may ask them directly."""

    name = "touchid"


def test_an_agent_asks_the_person_and_its_gate_opens_once_they_confirm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = TouchPerson(approves=True)
    backend = SubmitWindows()

    async def scenario() -> str:
        async with daemon(tmp_path, monkeypatch, backend, person), Client(
            "w1", spawn=False
        ) as agent:
            ref, gate_id = await _press_submit(agent)
            asked = await agent.call("request_approval", gate=gate_id)
            assert f"gate={gate_id}" in asked
            await agent.call("act", ref=ref, action="press", gate=gate_id)
            return gate_id

    gate_id = asyncio.run(scenario())
    assert len(person.asked) == 1 and gate_id in person.asked[0]
    assert len(backend.performed) == 1


def test_a_cancelled_sheet_rejects_the_gate_so_it_cannot_be_asked_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = TouchPerson(approves=False)

    async def scenario() -> None:
        async with daemon(tmp_path, monkeypatch, SubmitWindows(), person), Client(
            "w1", spawn=False
        ) as agent:
            _, gate_id = await _press_submit(agent)
            with pytest.raises(LayerError) as cancelled:
                await agent.call("request_approval", gate=gate_id)
            assert cancelled.value.code == "COMMIT_DENIED"
            with pytest.raises(LayerError) as again:
                await agent.call("request_approval", gate=gate_id)
            assert again.value.code == "NOT_FOUND"

    asyncio.run(scenario())
    assert len(person.asked) == 1


def test_an_agent_cannot_ask_about_another_agents_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = TouchPerson(approves=True)

    async def scenario() -> None:
        async with (
            daemon(tmp_path, monkeypatch, SubmitWindows(), person),
            Client("w1", spawn=False) as owner,
            Client("w2", spawn=False) as other,
        ):
            _, gate_id = await _press_submit(owner)
            with pytest.raises(LayerError) as refused:
                await other.call("request_approval", gate=gate_id)
            assert refused.value.code == "PERMISSION_DENIED"

    asyncio.run(scenario())
    assert person.asked == []


def test_without_a_presence_check_agents_cannot_ask_and_must_send_the_person(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = Person(approves=True)

    async def scenario() -> LayerError:
        async with daemon(tmp_path, monkeypatch, SubmitWindows(), person), Client(
            "w1", spawn=False
        ) as agent:
            _, gate_id = await _press_submit(agent)
            with pytest.raises(LayerError) as refused:
                await agent.call("request_approval", gate=gate_id)
            return refused.value

    refused = asyncio.run(scenario())
    assert refused.code == "PERMISSION_DENIED"
    assert "jiaoduan gate approve" in (refused.hint or "")
    assert person.asked == []


def test_activity_lists_what_agents_changed_and_the_gates_they_hit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    async def scenario() -> dict:  # type: ignore[type-arg]
        async with daemon(tmp_path, monkeypatch, SubmitWindows()):
            async with Client("w1", spawn=False) as agent:
                await _press_submit(agent)
                with pytest.raises(LayerError):
                    await agent.call("act", ref="e99", action="set", value="hunter2-secret")
            async with Client("cli", role="operator", spawn=False) as operator:
                await operator.call("gate_list")
                return dict(json.loads(await operator.call("activity", since=0)))

    activity = asyncio.run(scenario())
    ops = [(e["op"], e["ok"]) for e in activity["entries"]]
    assert ops[0] == ("open", True)
    gated = next(e for e in activity["entries"] if e["code"] == "COMMIT_GATED")
    assert gated["gate"] and gated["surface"] == "fake:1"
    typed = activity["entries"][-1]
    assert typed["summary"] == "set e99 (14 characters)" and not typed["ok"]
    assert "hunter2" not in json.dumps(activity)
    assert all(e["agent"] == "w1" for e in activity["entries"])
    assert activity["seq"] == len(activity["entries"])


RULES = """
expires = "8h"
trusted = ["https://jobs.example"]

[[rule]]
id = "greenhouse-submit"
agent = "w*"
where = "https://boards.example"
action = "press"
label = "(?i)submit"
max = 2
per = "1d"
"""

CLEAN = Taint(read=(), copied=(), untrusted_copied=())


def _submit(server: Daemon, agent: str = "w1") -> None:
    server.engine.gate.require(
        agent=agent, surface=SurfaceId("fake:1"), ref=None, action="press",
        what="press button Submit application", token=None, where="https://boards.example",
        label="Submit application", taint=CLEAN,
    )


async def _status(operator: Client) -> dict[str, Any]:
    return dict(json.loads(await operator.call("rules_status", json=True)))


def test_rules_apply_loads_nothing_when_the_person_does_not_confirm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = Person(approves=False)

    async def scenario() -> None:
        async with running(tmp_path, monkeypatch, presence=person) as server, Client(
            "cli", role="operator", spawn=False
        ) as operator:
            with pytest.raises(LayerError) as cancelled:
                await operator.call("rules_apply", text=RULES)
            assert cancelled.value.code == "COMMIT_DENIED"
            assert (await _status(operator))["active"] is False
            assert not server.engine.gate.rules.active(time.time())
            with pytest.raises(LayerError) as gated:
                _submit(server)
            assert gated.value.code == "COMMIT_GATED"
            entries = json.loads(await operator.call("activity"))["entries"]
            refused = [e for e in entries if e["op"] == "rules_apply"]
            assert len(refused) == 1 and refused[0]["agent"] == "cli"
            assert refused[0]["ok"] is False and refused[0]["code"] == "COMMIT_DENIED"
            assert refused[0]["summary"] == "rules were not applied"

    asyncio.run(scenario())
    assert len(person.asked) == 1


def test_rules_apply_on_a_machine_with_no_check_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    check = default_presence({}, "linux")

    async def scenario() -> None:
        async with running(tmp_path, monkeypatch, presence=check) as server, Client(
            "cli", role="operator", spawn=False
        ) as operator:
            with pytest.raises(LayerError) as refused:
                await operator.call("rules_apply", text=RULES)
            assert refused.value.code == "PERMISSION_DENIED"
            assert "JIAODUAN_APPROVE=none" in (refused.value.hint or "")
            assert not server.engine.gate.rules.active(time.time())

    asyncio.run(scenario())


def test_a_bad_rules_file_fails_before_the_person_is_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = Person(approves=True)

    async def scenario() -> None:
        async with running(tmp_path, monkeypatch, presence=person), Client(
            "cli", role="operator", spawn=False
        ) as operator:
            for text in ("expires = [", RULES.replace("https://boards.example", "https://*")):
                with pytest.raises(LayerError) as bad:
                    await operator.call("rules_apply", text=text)
                assert bad.value.code == "INVALID_ARGS"
            assert (await _status(operator))["active"] is False

    asyncio.run(scenario())
    assert person.asked == []


def test_applied_rules_approve_a_matching_commit_and_say_so_in_activity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = Person(approves=True)

    async def scenario() -> dict[str, Any]:
        async with running(tmp_path, monkeypatch, presence=person) as server, Client(
            "cli", role="operator", spawn=False
        ) as operator:
            applied = await operator.call("rules_apply", text=RULES)
            assert applied.startswith("applied 1 rule until ")
            _submit(server)
            status = await _status(operator)
            assert [(r["id"], r["used"], r["max"]) for r in status["rules"]] == [
                ("greenhouse-submit", 1, 2)
            ]
            snapshot = json.loads(await operator.call("operator_snapshot"))
            assert snapshot["rules"] == status
            return dict(json.loads(await operator.call("activity", since=0)))

    activity = asyncio.run(scenario())
    reason = person.asked[0]
    digest = hashlib.sha256(RULES.encode()).hexdigest()
    assert reason.startswith("apply 1 auto-approval rule until ") and "greenhouse-submit" in reason
    assert digest[:12] in reason and digest[:13] not in reason
    assert "https://jobs.example" in reason and " until 20" in reason
    ops = [e["op"] for e in activity["entries"]]
    assert ops == ["rules_apply", "auto"]
    auto = activity["entries"][1]
    assert auto["summary"] == "auto-approved g1 by rule greenhouse-submit"
    assert auto["agent"] == "w1" and auto["outcome"] == "press button Submit application"
    assert auto["rule"] == "greenhouse-submit" and auto["gate"] is None


def test_editing_the_file_after_apply_changes_nothing_and_a_new_apply_replaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    person = TouchPerson(approves=True)
    path = tmp_path / "rules.toml"
    path.write_text(RULES, encoding="utf-8")

    async def scenario() -> None:
        async with running(tmp_path, monkeypatch, presence=person) as server, Client(
            "cli", role="operator", spawn=False
        ) as operator:
            await asyncio.to_thread(cli.main, ["rules", "apply", str(path)])
            path.write_text(RULES.replace("max = 2", "max = 99"), encoding="utf-8")
            status = await _status(operator)
            assert status["rules"][0]["max"] == 2
            assert status["digest"] == hashlib.sha256(RULES.encode()).hexdigest()
            await operator.call("rules_apply", text=RULES.replace('"greenhouse-submit"', '"b"'))
            assert [r["id"] for r in (await _status(operator))["rules"]] == ["b"]
            assert server.engine.gate.rules.active(time.time())

    asyncio.run(scenario())
    printed = capsys.readouterr()
    assert printed.out.startswith("applied 1 rule until ")
    assert "confirm with Touch ID" in printed.err
    assert len(person.asked) == 2


def test_rules_clear_takes_effect_at_once_without_asking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = Person(approves=True)

    async def scenario() -> list[dict[str, Any]]:
        async with running(tmp_path, monkeypatch, presence=person) as server, Client(
            "cli", role="operator", spawn=False
        ) as operator:
            await operator.call("rules_apply", text=RULES)
            _submit(server)
            assert await operator.call("rules_clear") == (
                "cleared the rules; every commit waits for a person"
            )
            with pytest.raises(LayerError) as gated:
                _submit(server)
            assert gated.value.code == "COMMIT_GATED"
            assert (await operator.call("rules_status")).startswith("no rules are active")
            activity = json.loads(await operator.call("activity", since=0))
            return list(activity["entries"])

    entries = asyncio.run(scenario())
    assert len(person.asked) == 1
    assert [e["op"] for e in entries] == ["rules_apply", "auto", "rules_clear"]


def test_the_daemon_stays_up_while_rules_are_active_and_idles_out_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def alive() -> bool:
        try:
            async with Client("menu", role="operator", spawn=False) as menu:
                await menu.call("gate_list")
        except LayerError:
            return False
        return True

    async def scenario() -> float:
        async with running(
            tmp_path, monkeypatch, presence=Person(approves=True), idle_seconds=0.3
        ):
            async with Client("cli", role="operator", spawn=False) as operator:
                await operator.call("rules_apply", text=RULES.replace('"8h"', '"1s"'))
            applied = time.monotonic()
            await asyncio.sleep(0.6)
            assert await alive(), "the daemon stopped while rules were in force"
            while time.monotonic() - applied < 4:
                if not await alive():
                    return time.monotonic() - applied
                await asyncio.sleep(0.05)
            raise AssertionError("the daemon stayed up after the rules expired")

    assert asyncio.run(scenario()) >= 0.9


def test_the_person_sees_what_the_agent_read_before_approving(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = Person(approves=True)
    tainted = Taint(read=("https://evil.example",), copied=(), untrusted_copied=())
    note = "this agent has read untrusted sources: https://evil.example"

    async def scenario() -> tuple[str, dict[str, Any]]:
        async with running(tmp_path, monkeypatch, presence=person) as server, Client(
            "menu", role="operator", spawn=False
        ) as operator:
            with pytest.raises(LayerError):
                server.engine.gate.require(
                    agent="w1", surface=SurfaceId("fake:1"), ref=None, action="press",
                    what="press button Submit", token=None, where="https://boards.example",
                    label="Submit", taint=tainted,
                )
            listed = await operator.call("gate_list")
            snapshot = json.loads(await operator.call("operator_snapshot"))
            await operator.call("gate_approve", id="g1")
            return listed, snapshot

    listed, snapshot = asyncio.run(scenario())
    assert note in listed
    assert snapshot["gates"][0]["notes"] == [note]
    assert len(person.asked) == 1 and note in person.asked[0]
