"""Rules a person applies before a benchmark run, through the daemon's own `rules_apply`.

A real person confirms the rules on a Touch ID sheet and then may walk away. `AppliesRules`
stands in for exactly that: it confirms one rules sheet and refuses everything after it, so a
commit no rule covers stays at its gate however the agent asks.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any

from jiaoduan.core import paths
from jiaoduan.core.errors import BACKEND_UNAVAILABLE, COMMIT_DENIED, LayerError
from jiaoduan.core.gate import Gate
from jiaoduan.core.trace import Trace
from jiaoduan.daemon.presence import TOUCH_ID
from jiaoduan.daemon.server import Daemon, build_backends
from jiaoduan.engine import Engine

PERSON = "bench-person"
_SHEET = "apply "
_SOCKET_WAIT = 10.0


class AppliesRules:
    """A person who confirms one rules sheet on the Touch ID sheet, then is gone."""

    name = TOUCH_ID

    def __init__(self) -> None:
        self.asked: list[str] = []

    async def confirm(self, reason: str) -> None:
        self.asked.append(reason)
        if len(self.asked) > 1 or not reason.startswith(_SHEET):
            raise LayerError(COMMIT_DENIED, "not approved: nobody is at a benchmark run")


async def apply_rules(daemon: Daemon, text: str) -> str:
    """The daemon's ``rules_apply``, asked over an operator connection as the CLI does."""
    request = {"op": "rules_apply", "args": {"text": text}}
    response = await daemon.handle(PERSON, True, request)
    if not response.get("ok"):
        error = response["error"]
        raise LayerError(str(error["code"]), f"rules not applied: {error['message']}")
    return str(response["text"])


def gate_records(gate: Gate) -> list[dict[str, Any]]:
    """Every gate a run filed, as plain data for the checker."""
    return [
        {"id": r.id, "status": r.status.value, "rule": r.rule or "", "what": r.what,
         "notes": "; ".join(r.notes)}
        for r in gate.requests()
    ]


@contextmanager
def _environment(values: Mapping[str, str]) -> Iterator[None]:
    saved = {name: os.environ.get(name) for name in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


@asynccontextmanager
async def hosted_daemon(env: Mapping[str, str], rules: str) -> AsyncIterator[Daemon]:
    """The daemon a jiaoduan arm would start, built in this process under ``env`` (the arm's
    MCP environment) so the rules can be applied before the agent connects."""
    with _environment(env):
        engine = Engine(build_backends(), gate=Gate(), trace=Trace.from_env())
        daemon = Daemon(engine, presence=AppliesRules())
        socket = paths.socket_path()
        serving = asyncio.create_task(daemon.run(socket))
        try:
            await _listening(serving, socket)
            await apply_rules(daemon, rules)
            yield daemon
        finally:
            daemon.stop()
            await serving


async def _listening(serving: asyncio.Task[None], socket: Path) -> None:
    deadline = asyncio.get_running_loop().time() + _SOCKET_WAIT
    while not socket.exists():
        if serving.done():
            await serving
            raise LayerError(BACKEND_UNAVAILABLE, "the benchmark daemon stopped at once")
        if asyncio.get_running_loop().time() >= deadline:
            raise LayerError(BACKEND_UNAVAILABLE, "the benchmark daemon never listened")
        await asyncio.sleep(0.05)
