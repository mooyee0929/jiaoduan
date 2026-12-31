"""The long-lived owner of the browser and the claims; agents and the CLI connect to it.

A Chrome controlled over a pipe has exactly one owner, so several agents can only share a
browser through a single process. Claims live here too, which means a dropped connection
releases them with no cleanup step. So do the rules a person applied: they are never read from
a file again, and the daemon stays up while they are in force so they do not vanish.
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import logging
import os
import signal
import sys
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from jiaoduan import __version__
from jiaoduan.backends.web.attach import chrome_dir
from jiaoduan.backends.web.backend import WebBackend, WebOptions
from jiaoduan.backends.web.cdp import CdpDisconnected, CdpError, CdpTimeout
from jiaoduan.backends.web.launch import default_profile
from jiaoduan.backends.web.netgate import NET_GATE_ENV
from jiaoduan.core import paths
from jiaoduan.core.errors import (
    BACKEND_UNAVAILABLE,
    COMMIT_DENIED,
    INVALID_ARGS,
    PERMISSION_DENIED,
    LayerError,
)
from jiaoduan.core.gate import POLICY_ENV, Gate, GateRequest, Policy
from jiaoduan.core.model import Backend, Delivery
from jiaoduan.core.rules import RuleSet, parse_rules
from jiaoduan.core.trace import Trace
from jiaoduan.daemon.activity import WATCHED_OPS, ActivityLog
from jiaoduan.daemon.presence import TOUCH_ID, PresenceCheck, default_presence
from jiaoduan.daemon.rule_views import applied_line, sheet_reason, status_payload, status_text
from jiaoduan.daemon.settings import load as load_settings
from jiaoduan.daemon.settings import own_chrome_enabled, pointer_enabled
from jiaoduan.engine import Engine, jsonable_expect

log = logging.getLogger(__name__)

JsonObject = dict[str, Any]
Op = Callable[[str, JsonObject], Awaitable[str]]

_MAX_LINE = 1 << 24
_IDLE_SECONDS = 1800.0
_IDLE_CHECK = 15.0
HEADED_ENV = "JIAODUAN_HEADED"
PROFILE_ENV = "JIAODUAN_PROFILE"
MOCK_KEYCHAIN_ENV = "JIAODUAN_MOCK_KEYCHAIN"


def show_browser() -> bool:
    """JIAODUAN_HEADED wins when set; otherwise the person's saved setting decides."""
    configured = os.environ.get(HEADED_ENV)
    if configured is not None:
        return configured == "1"
    try:
        return load_settings().show_browser
    except LayerError as exc:
        log.warning("ignoring settings: %s", exc.message)
        return False


def web_options() -> WebOptions:
    profile = os.environ.get(PROFILE_ENV)
    policy = Policy(os.environ.get(POLICY_ENV, Policy.ASK.value))
    return WebOptions(
        profile=Path(profile) if profile else default_profile(),
        headless=not show_browser(),
        mock_keychain=os.environ.get(MOCK_KEYCHAIN_ENV) == "1",
        page_guard=policy is not Policy.ALLOW,
        net_gate=os.environ.get(NET_GATE_ENV) == "1",
        commit_policy=policy,
    )


def build_backends() -> dict[str, Backend]:
    options = web_options()
    backends: dict[str, Backend] = {"web": WebBackend(options)}
    if own_chrome_enabled():
        backends["chrome"] = WebBackend(replace(options, attach=chrome_dir(), headless=False))
    if sys.platform == "darwin":
        try:
            from jiaoduan.backends.mac.backend import MacBackend
        except ImportError as exc:
            log.info("macOS backend unavailable: %s", exc)
        else:
            backends["mac"] = MacBackend()
    return backends


class Daemon:
    def __init__(
        self,
        engine: Engine,
        idle_seconds: float = _IDLE_SECONDS,
        presence: PresenceCheck | None = None,
    ) -> None:
        self.engine = engine
        self.presence = presence or default_presence()
        self.activity = ActivityLog()
        self.engine.gate.on_auto = self._auto_approved
        self._ruleset: RuleSet | None = None
        self._approving = asyncio.Lock()
        self._idle_seconds = idle_seconds
        self._connections: dict[str, int] = defaultdict(int)
        self._operators: dict[str, int] = defaultdict(int)
        self._last_active = time.monotonic()
        self._stop = asyncio.Event()
        self._ops = self._operations()

    def stop(self) -> None:
        self._stop.set()

    async def _approve(self, gate_id: str) -> str:
        """Approve a pending gate once the person proves they are here, whoever asked."""
        async with self._approving:
            request = self.engine.gate.pending_request(gate_id)
            notes = "".join(f"; {note}" for note in request.notes)
            await self.presence.confirm(
                f"approve {request.what}{notes} ({request.agent} on {request.surface}, {gate_id})"
            )
            return self.engine.gate_approve(gate_id)

    async def _apply_rules(self, agent: str, text: str) -> str:
        """Load rules once the person confirms them on the same check that approves a gate."""
        try:
            ruleset = parse_rules(text, now=time.time())
            async with self._approving:
                await self.presence.confirm(sheet_reason(ruleset))
                self.engine.gate.rules.load(ruleset, time.time())
                self._ruleset = ruleset
        except LayerError as error:
            self.activity.note(
                agent, "rules_apply", "rules were not applied", error.message, code=error.code
            )
            raise
        line = applied_line(ruleset)
        self.activity.note(agent, "rules_apply", line)
        return line

    def _clear_rules(self, agent: str) -> str:
        had = self.engine.gate.rules.active(time.time())
        self.engine.gate.rules.clear()
        self._ruleset = None
        line = "cleared the rules; every commit waits for a person" if had else (
            "no rules were active; every commit waits for a person"
        )
        self.activity.note(agent, "rules_clear", line)
        return line

    def _rules_status(self) -> dict[str, Any]:
        return status_payload(self.engine.gate.rules, self._ruleset, time.time())

    def _auto_approved(self, request: GateRequest) -> None:
        """Runs inside Gate.require after the quota is used, so it only appends in memory."""
        self.activity.note(
            request.agent, "auto", f"auto-approved {request.id} by rule {request.rule}",
            request.what, surface=str(request.surface), rule=request.rule,
        )

    def _operations(self) -> dict[str, Op]:
        engine = self.engine

        async def surfaces(agent: str, _: JsonObject) -> str:
            return await engine.list_surfaces(agent)

        async def open_surface(agent: str, a: JsonObject) -> str:
            return await engine.open(agent, str(a["target"]), a.get("kind"), a.get("context"))

        async def nav(agent: str, a: JsonObject) -> str:
            return await engine.nav(
                agent, str(a["action"]), a.get("url"), a.get("surface")
            )

        async def dialog(agent: str, a: JsonObject) -> str:
            return await engine.dialog(
                agent, bool(a.get("accept", True)), a.get("text"), a.get("surface")
            )

        async def downloads(agent: str, a: JsonObject) -> str:
            return engine.downloads(agent, a.get("surface"))

        async def observe(agent: str, a: JsonObject) -> str:
            return await engine.observe(
                agent, a.get("surface"), a.get("root"), a.get("mode", "auto"), a.get("query"),
                a.get("role"), int(a.get("max_nodes", 300)), bool(a.get("scroll", False)),
            )

        async def act(agent: str, a: JsonObject) -> str:
            return await engine.act(
                agent, str(a["ref"]), str(a["action"]), a.get("value"),
                jsonable_expect(a.get("expect")), a.get("gate"),
            )

        async def key(agent: str, a: JsonObject) -> str:
            return await engine.key(agent, str(a["keys"]), a.get("surface"), a.get("gate"))

        async def look(agent: str, a: JsonObject) -> str:
            return await engine.look(agent, a.get("surface"), int(a.get("width", 1024)))

        async def pointer(agent: str, a: JsonObject) -> str:
            to = a.get("to")
            if to is not None and (not isinstance(to, list) or len(to) != 2):
                raise LayerError(INVALID_ARGS, "to is [x, y]")
            return await engine.pointer(
                agent, str(a["action"]), float(a["x"]), float(a["y"]),
                (float(to[0]), float(to[1])) if to is not None else None,
                int(a.get("lines", 0)), a.get("surface"), a.get("gate"),
            )

        async def read(agent: str, a: JsonObject) -> str:
            return await engine.read(
                agent, a.get("ref"), a.get("surface"), int(a.get("max_chars", 8000)),
                str(a.get("mode", "text")),
            )

        async def fetch(agent: str, a: JsonObject) -> str:
            return await engine.fetch(
                agent, str(a["url"]), mode=str(a.get("mode", "markdown")),
                fast=bool(a.get("fast", True)), max_chars=int(a.get("max_chars", 8000)),
            )

        async def wait(agent: str, a: JsonObject) -> str:
            expect = jsonable_expect(a.get("expect"))
            if not isinstance(expect, dict):
                raise LayerError(INVALID_ARGS, "wait needs expect={...}")
            return await engine.wait(agent, expect, a.get("surface"), float(a.get("timeout", 10)))

        async def release(agent: str, a: JsonObject) -> str:
            return await engine.release(agent, a.get("surface"), bool(a.get("close", False)))

        async def request_approval(agent: str, a: JsonObject) -> str:
            """Show the person the Touch ID sheet for this agent's own gate, and wait."""
            gate_id = str(a["gate"])
            request = engine.gate.pending_request(gate_id)
            if request.agent != agent:
                raise LayerError(PERMISSION_DENIED, f"{gate_id} belongs to another agent")
            if self.presence.name != TOUCH_ID:
                raise LayerError(
                    PERMISSION_DENIED,
                    "this machine has no Touch ID or password check, so the person must approve",
                    hint=f"ask them to run `jiaoduan gate approve {gate_id}`, then repeat the "
                    f"call with gate={gate_id}",
                )
            try:
                approved = await self._approve(gate_id)
            except LayerError as exc:
                if exc.code == COMMIT_DENIED:
                    # A cancelled sheet ends the request, so it cannot be shown again and again.
                    engine.gate_reject(gate_id)
                raise
            return f"{approved}; now repeat the same call with gate={gate_id}"

        async def status(_: str, __: JsonObject) -> str:
            agents = ", ".join(self._agent_names()) or "none"
            return f"jiaoduan {__version__} pid {os.getpid()} agents: {agents}"

        return {
            "surfaces": surfaces, "open": open_surface, "nav": nav, "dialog": dialog,
            "downloads": downloads, "observe": observe, "act": act, "key": key,
            "read": read, "fetch": fetch, "wait": wait, "release": release, "status": status,
            "request_approval": request_approval, "look": look, "pointer": pointer,
            **self._form_ops(), **self._adapter_ops(),
        }

    def _form_ops(self) -> dict[str, Op]:
        engine = self.engine

        async def form(agent: str, a: JsonObject) -> str:
            return await engine.form(agent, a.get("surface"), a.get("root"))

        async def fill(agent: str, a: JsonObject) -> str:
            values = a.get("values")
            if not isinstance(values, dict):
                raise LayerError(INVALID_ARGS, "fill needs values={field: value}")
            return await engine.fill(
                agent, {str(k): str(v) for k, v in values.items()}, a.get("surface"),
                a.get("root"),
            )

        return {"form": form, "fill": fill}

    def _adapter_ops(self) -> dict[str, Op]:
        engine = self.engine

        async def tools(agent: str, a: JsonObject) -> str:
            return await engine.tools(agent, a.get("surface"))

        async def call(agent: str, a: JsonObject) -> str:
            arguments = a.get("args") or {}
            if not isinstance(arguments, dict):
                raise LayerError(INVALID_ARGS, "call needs args={...}")
            return await engine.call_tool(
                agent, str(a["name"]), arguments, a.get("surface"), a.get("gate")
            )

        async def report(agent: str, a: JsonObject) -> str:
            return engine.report(
                agent, str(a["status"]), a.get("note"), list(a.get("artifacts") or [])
            )

        return {"tools": tools, "call": call, "report": report}

    def _operator_ops(self) -> dict[str, Op]:
        engine = self.engine

        async def show(_: str, a: JsonObject) -> str:
            return await engine.show(str(a["surface"]))

        async def gate_list(_: str, __: JsonObject) -> str:
            return engine.gate_list()

        async def gate_approve(_: str, a: JsonObject) -> str:
            return await self._approve(str(a["id"]))

        async def gate_reject(_: str, a: JsonObject) -> str:
            return engine.gate_reject(str(a["id"]))

        async def shutdown(_: str, __: JsonObject) -> str:
            self.stop()
            return "stopping"

        async def reports(_: str, __: JsonObject) -> str:
            return engine.reports_json()

        async def activity(_: str, a: JsonObject) -> str:
            since = int(a.get("since", 0))
            return json.dumps(
                {"seq": self.activity.seq, "entries": self.activity.since(since)},
                ensure_ascii=False,
            )

        async def preview(_: str, a: JsonObject) -> str:
            return await engine.preview(str(a["surface"]), int(a.get("width", 480)))

        async def operator_snapshot(_: str, __: JsonObject) -> str:
            snapshot = await engine.operator_snapshot()
            payload = {
                "version": __version__,
                "pid": os.getpid(),
                "policy": engine.gate.policy.value,
                "approval_check": self.presence.name,
                "agents": self._agent_names(),
                **snapshot,
                "rules": self._rules_status(),
            }
            return json.dumps(payload, ensure_ascii=False)

        async def rules_apply(agent: str, a: JsonObject) -> str:
            text = a["text"]
            if not isinstance(text, str):
                raise LayerError(INVALID_ARGS, "rules_apply needs text, the rules file's content")
            return await self._apply_rules(agent, text)

        async def rules_status(_: str, a: JsonObject) -> str:
            payload = self._rules_status()
            if a.get("json"):
                return json.dumps(payload, ensure_ascii=False)
            return status_text(payload)

        async def rules_clear(agent: str, __: JsonObject) -> str:
            return self._clear_rules(agent)

        return {
            "gate_list": gate_list, "gate_approve": gate_approve, "gate_reject": gate_reject,
            "shutdown": shutdown, "reports": reports, "operator_snapshot": operator_snapshot,
            "activity": activity, "preview": preview, "rules_apply": rules_apply,
            "rules_status": rules_status, "rules_clear": rules_clear,
            "show": show,
        }

    async def handle(self, agent: str, operator: bool, request: JsonObject) -> JsonObject:
        op_name = str(request.get("op", ""))
        response: JsonObject = {"id": request.get("id")}
        table = {**self._ops, **self._operator_ops()} if operator else self._ops
        op = table.get(op_name)
        try:
            if op is None:
                raise LayerError(INVALID_ARGS, f"unknown operation {op_name!r}")
            arguments = request.get("args") or {}
            text = self.engine.mask(await op(agent, arguments))
            response.update(ok=True, text=text)
            self._record(agent, operator, op_name, arguments, text, None)
        except LayerError as exc:
            exc.message = self.engine.mask(exc.message)
            response.update(ok=False, error=_encode(exc))
            self._record(agent, operator, op_name, request.get("args") or {}, exc.message, exc.code)
        except KeyError as exc:
            response.update(ok=False, error=_encode(
                LayerError(INVALID_ARGS, f"{op_name} is missing {exc}")
            ))
        except (CdpDisconnected, CdpTimeout, CdpError) as exc:
            log.warning("browser error during %s: %s", op_name, exc)
            response.update(ok=False, error=_encode(LayerError(
                BACKEND_UNAVAILABLE, f"the browser did not answer: {exc}",
                delivery=Delivery.UNCERTAIN,
            )))
        return response

    def _record(
        self, agent: str, operator: bool, op: str, args: JsonObject, outcome: str,
        code: str | None,
    ) -> None:
        if operator or op not in WATCHED_OPS:
            return
        current = self.engine.state(agent).current
        self.activity.add(
            agent, op, args, str(current) if current else None, outcome,
            ok=code is None, code=code,
        )

    async def _serve_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        agent: str | None = None
        operator = False
        try:
            hello = json.loads(await reader.readline())
            agent = str(hello["agent"])
            operator = hello.get("role") == "operator"
            # Operator connections (the CLI, a menu bar app polling) neither count as agents
            # nor keep an idle daemon, and the browser behind it, alive.
            (self._operators if operator else self._connections)[agent] += 1
            while line := await reader.readline():
                if not operator:
                    self._last_active = time.monotonic()
                response = await self.handle(agent, operator, json.loads(line))
                writer.write(json.dumps(response, ensure_ascii=False).encode("utf-8") + b"\n")
                await writer.drain()
        except (json.JSONDecodeError, KeyError) as exc:
            log.warning("bad client message: %s", exc)
        except ConnectionError as exc:
            log.info("client went away: %s", exc)
        finally:
            if agent is not None:
                (self._operators if operator else self._connections)[agent] -= 1
                if self._connections[agent] == 0 and self._operators[agent] == 0:
                    self.engine.disconnect(agent)
                if not operator:
                    self._last_active = time.monotonic()
            writer.close()

    def _agent_names(self) -> list[str]:
        return sorted(name for name, count in self._connections.items() if count)

    async def _watch_idle(self) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(min(_IDLE_CHECK, self._idle_seconds))
            if self.engine.gate.rules.active(time.time()):
                continue
            quiet = time.monotonic() - self._last_active
            if not any(self._connections.values()) and quiet >= self._idle_seconds:
                log.info("no clients for %.0fs; stopping", quiet)
                self.stop()

    async def run(self, socket: Path) -> None:
        loop = asyncio.get_running_loop()
        for number in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(number, self.stop)
        server = await asyncio.start_unix_server(
            self._serve_client, path=str(socket), limit=_MAX_LINE
        )
        os.chmod(socket, 0o600)
        watcher = asyncio.create_task(self._watch_idle())
        try:
            await self._stop.wait()
        finally:
            watcher.cancel()
            server.close()
            await self.engine.stop()
            socket.unlink(missing_ok=True)


def _encode(error: LayerError) -> JsonObject:
    return {
        "code": error.code, "message": error.message, "delivery": error.delivery.value,
        "hint": error.hint,
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="jiaoduand", description="jiaoduan daemon")
    parser.add_argument("--idle", type=float, default=_IDLE_SECONDS)
    options = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    lock = paths.lock_path().open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return  # another daemon got here first, and that is the one clients will reach
    socket = paths.socket_path()
    socket.unlink(missing_ok=True)

    async def run() -> None:
        engine = Engine(
            build_backends(), gate=Gate(), trace=Trace.from_env(), pointer=pointer_enabled()
        )
        await Daemon(engine, options.idle).run(socket)

    asyncio.run(run())


if __name__ == "__main__":
    main()
