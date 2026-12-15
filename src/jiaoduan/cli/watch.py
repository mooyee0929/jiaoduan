"""`jiaoduan watch`: follow what agents do, and approve their commits, in one terminal.

Each step reads new activity and pending gates from the daemon. A gate that appears is shown
with what it would do; at a terminal the person can approve it there (the daemon still asks for
Touch ID or the password) or reject it. A commit a rule approved is shown as such, never as
something a person approved. Waits quietly while no daemon runs.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from jiaoduan.core.errors import BACKEND_UNAVAILABLE, LayerError

Ask = Callable[[str], Awaitable[str]]
Write = Callable[[str], None]

_JADE = "\x1b[38;5;36m"
_GOLD = "\x1b[38;5;178m"
_RED = "\x1b[38;5;167m"
_DIM = "\x1b[2m"
_BOLD = "\x1b[1m"
_RESET = "\x1b[0m"
_OUTCOME_WIDTH = 72


class Caller(Protocol):
    async def call(self, op: str, **arguments: Any) -> str: ...


class Paint:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def __call__(self, style: str, text: str) -> str:
        return f"{style}{text}{_RESET}" if self.enabled else text


def _clip(text: str, width: int = _OUTCOME_WIDTH) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def format_entry(entry: dict[str, Any], paint: Paint) -> str:
    clock = time.strftime("%H:%M:%S", time.localtime(float(entry["time"])))
    surface = str(entry.get("surface") or "-")
    head = f"{paint(_DIM, clock)}  {paint(_JADE, str(entry['agent']))}  {paint(_DIM, surface)}"
    summary = str(entry["summary"])
    if entry.get("rule"):
        outcome = paint(_DIM, _clip(str(entry["outcome"])))
        return f"{head}  {paint(_JADE + _BOLD, summary)}  {outcome}"
    if entry.get("gate"):
        return f"{head}  {summary}  {paint(_GOLD + _BOLD, 'waits for you (' + entry['gate'] + ')')}"
    if not entry["ok"]:
        outcome = _clip(f"{entry.get('code')}: {entry['outcome']}")
        return f"{head}  {summary}  {paint(_RED, outcome)}"
    return f"{head}  {summary}  {paint(_DIM, _clip(str(entry['outcome'])))}"


def format_gate(gate: dict[str, Any], paint: Paint) -> str:
    title = paint(_GOLD + _BOLD, f"  {gate['id']} waits for you")
    return (
        f"\n{title}  {paint(_JADE, str(gate['agent']))} on {gate['surface']}\n"
        f"  {gate['what']}\n"
        + "".join(f"  {paint(_GOLD, note)}\n" for note in gate.get("notes") or ())
    )


def _rules_note(snapshot: dict[str, Any]) -> str:
    rules = snapshot.get("rules") or {}
    if not rules.get("active"):
        return ""
    until = time.strftime("%H:%M", time.localtime(float(rules["expires_at"])))
    count = len(rules.get("rules") or [])
    return f"  rules: {count} active until {until} (`jiaoduan rules status`)"


class Watcher:
    def __init__(
        self, client: Caller, write: Write, *, ask: Ask | None, color: bool, history: int = 10
    ) -> None:
        self.client = client
        self.write = write
        self.ask = ask
        self.paint = Paint(color)
        self.history = history
        self.seq: int | None = None
        self.shown_gates: set[str] = set()
        self.online: bool | None = None

    async def step(self) -> None:
        """One poll: print new activity, then offer every gate not offered yet."""
        try:
            activity = json.loads(await self.client.call("activity", since=self.seq or 0))
            snapshot = json.loads(await self.client.call("operator_snapshot"))
        except LayerError as exc:
            if exc.code != BACKEND_UNAVAILABLE:
                raise
            if self.online is not False:
                self.write(self.paint(_DIM, "jiaoduand is not running; waiting for an agent to "
                                      "start it (Ctrl-C to stop)"))
            self.online = False
            self.seq = None
            return
        if self.online is not True:
            agents = ", ".join(snapshot.get("agents") or []) or "none yet"
            self.write(self.paint(_JADE, f"connected to jiaoduand {snapshot.get('version')}") +
                       self.paint(_DIM, f"  agents: {agents}{_rules_note(snapshot)}"))
            self.online = True
        entries = activity["entries"]
        if self.seq is None:
            entries = entries[-self.history:]
        for entry in entries:
            self.write(format_entry(entry, self.paint))
        self.seq = int(activity["seq"])
        for gate in snapshot.get("gates") or []:
            if gate["id"] not in self.shown_gates:
                self.shown_gates.add(gate["id"])
                await self._offer(gate)

    async def _offer(self, gate: dict[str, Any]) -> None:
        self.write(format_gate(gate, self.paint))
        if self.ask is None:
            self.write(f"  approve with `jiaoduan gate approve {gate['id']}`\n")
            return
        answer = (await self.ask("  [a] approve  [r] reject  [Enter] later: ")).strip().lower()
        try:
            if answer in {"a", "approve", "y", "yes"}:
                self.write(self.paint(_DIM, "  confirm with Touch ID or your password..."))
                result = await self.client.call("gate_approve", id=gate["id"])
                self.write(self.paint(_JADE, f"  {result}; the agent can go on\n"))
            elif answer in {"r", "reject", "n", "no"}:
                result = await self.client.call("gate_reject", id=gate["id"])
                self.write(self.paint(_RED, f"  {result}\n"))
            else:
                self.write(self.paint(_DIM, f"  left for later: `jiaoduan gate approve "
                                      f"{gate['id']}`\n"))
        except LayerError as exc:
            self.write(self.paint(_RED, f"  {exc.code}: {exc.message}\n"))

    async def run(self, interval: float = 0.7) -> None:
        while True:
            await self.step()
            await asyncio.sleep(interval)
