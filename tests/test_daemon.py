"""The daemon over its real Unix socket, with scripted backends instead of a browser."""

from __future__ import annotations

import asyncio
import io
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from jiaoduan.adapters.registry import AdapterRegistry
from jiaoduan.cli.commands import confirm_at_terminal
from jiaoduan.core.errors import LayerError
from jiaoduan.core.gate import Gate
from jiaoduan.core.model import Surface, SurfaceId
from jiaoduan.daemon.client import Client
from jiaoduan.daemon.presence import PresenceCheck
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
async def daemon(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: Windows | None = None,
    presence: PresenceCheck | None = None,
    idle_seconds: float = 60,
) -> AsyncIterator[Windows]:
    home = Path("/tmp") / f"al-{os.getpid()}-{tmp_path.name[-6:]}"
    home.mkdir(mode=0o700, exist_ok=True)
    monkeypatch.setenv("JIAODUAN_HOME", str(home))
    backend = backend or Windows()
    engine = Engine({"fake": backend}, gate=Gate(), adapters=AdapterRegistry(()))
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
        yield backend
    finally:
        server.stop()
        await task
        home.rmdir()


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
