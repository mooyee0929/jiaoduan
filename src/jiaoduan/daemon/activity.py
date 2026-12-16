"""What the agents did, kept briefly so a person can watch it: `jiaoduan watch` and the menu app.

Only operations that change something are kept, with a one-line summary each, along with
commits a rule approved and rules being applied or cleared. Text an agent types is never
stored, only its length: it can be personal data or a password.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

from jiaoduan.core.errors import COMMIT_GATED

WATCHED_OPS = frozenset({
    "open", "nav", "act", "key", "fill", "call", "dialog", "release", "request_approval",
    "pointer",
})
_TYPED = frozenset({"set", "append"})
_MAX_SUMMARY = 160


@dataclass(frozen=True)
class Entry:
    seq: int
    time: float
    agent: str
    surface: str | None
    op: str
    summary: str
    outcome: str
    ok: bool
    code: str | None = None
    gate: str | None = None
    rule: str | None = None


def describe(op: str, args: dict[str, Any]) -> str:
    """A short, privacy-safe line for one call: never the text an agent typed."""
    if op == "open":
        return f"open {args.get('target', '')}"
    if op == "nav":
        return " ".join(str(part) for part in (args.get("action"), args.get("url")) if part)
    if op == "act":
        action = str(args.get("action", ""))
        ref = args.get("ref", "")
        value = args.get("value")
        if value is None:
            return f"{action} {ref}"
        if action in _TYPED:
            return f"{action} {ref} ({len(str(value))} characters)"
        return f"{action} {ref} {value}"
    if op == "key":
        return f"key {args.get('keys', '')}"
    if op == "pointer":
        where = f"({args.get('x', '')}, {args.get('y', '')})"
        return f"pointer {args.get('action', '')} at {where}"
    if op == "fill":
        values = args.get("values")
        count = len(values) if isinstance(values, dict) else 0
        return f"fill {count} field{'s' if count != 1 else ''}"
    if op == "call":
        return f"call {args.get('name', '')}"
    if op == "dialog":
        return "accept dialog" if args.get("accept", True) else "dismiss dialog"
    if op == "release":
        return "close tab" if args.get("close") else "release tab"
    if op == "request_approval":
        return f"asked you to approve {args.get('gate', '')}"
    return op


def first_line(text: str) -> str:
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line if len(line) <= _MAX_SUMMARY else line[: _MAX_SUMMARY - 1] + "…"


class ActivityLog:
    def __init__(self, size: int = 300) -> None:
        self._entries: deque[Entry] = deque(maxlen=size)
        self._seq = 0

    @property
    def seq(self) -> int:
        return self._seq

    def add(
        self,
        agent: str,
        op: str,
        args: dict[str, Any],
        surface: str | None,
        outcome: str,
        *,
        ok: bool,
        code: str | None = None,
        gate: str | None = None,
    ) -> Entry:
        self._seq += 1
        entry = Entry(
            seq=self._seq, time=time.time(), agent=agent, surface=surface, op=op,
            summary=first_line(describe(op, args)), outcome=first_line(outcome), ok=ok,
            code=code, gate=gate if gate is not None else _gate_id(code, outcome),
        )
        self._entries.append(entry)
        return entry

    def note(
        self,
        agent: str,
        op: str,
        summary: str,
        outcome: str = "",
        *,
        surface: str | None = None,
        rule: str | None = None,
        code: str | None = None,
    ) -> Entry:
        """An entry the daemon writes itself, not one an operation call describes."""
        self._seq += 1
        entry = Entry(
            seq=self._seq, time=time.time(), agent=agent, surface=surface, op=op,
            summary=first_line(summary), outcome=first_line(outcome), ok=code is None,
            code=code, rule=rule,
        )
        self._entries.append(entry)
        return entry

    def since(self, seq: int, limit: int = 200) -> list[dict[str, Any]]:
        newer = [asdict(e) for e in self._entries if e.seq > seq]
        return newer[-limit:]


def _gate_id(code: str | None, outcome: str) -> str | None:
    """The gate a COMMIT_GATED outcome names, as in "gate=g7 waits for a person: ..."."""
    if code != COMMIT_GATED or "gate=" not in outcome:
        return None
    return outcome.split("gate=", 1)[1].split()[0]
