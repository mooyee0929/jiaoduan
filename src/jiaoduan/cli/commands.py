"""Command line for people: debugging, approving gates, signing in."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any, TextIO

from jiaoduan.core.errors import BACKEND_UNAVAILABLE, SURFACES_OPEN, LayerError
from jiaoduan.core.rules import RuleBook, parse_rules
from jiaoduan.daemon.client import Client
from jiaoduan.daemon.rule_views import sheet_reason, status_payload, status_text

CLI_AGENT = "cli"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jiaoduan")
    parser.add_argument("--agent", default=CLI_AGENT, help="act as this agent")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("surfaces", help="list open tabs and apps")
    opened = commands.add_parser("open", help="open a URL or an app")
    opened.add_argument("target")
    opened.add_argument("--kind", choices=["web", "chrome", "mac"],
                        help="chrome: a tab in your own running Chrome")
    opened.add_argument("--context", help="isolated or named browser context")

    nav = commands.add_parser("nav", help="navigate within the current surface")
    nav.add_argument("action", choices=["goto", "back", "forward", "reload"])
    nav.add_argument("url", nargs="?")
    nav.add_argument("--surface")

    observed = commands.add_parser("observe", help="read the UI")
    observed.add_argument("--surface")
    observed.add_argument("--root")
    observed.add_argument("--mode", default="auto")
    observed.add_argument("--query")
    observed.add_argument("--role")
    observed.add_argument("--scroll", action="store_true")

    acted = commands.add_parser("act", help="act on a ref")
    acted.add_argument("ref")
    acted.add_argument("action")
    acted.add_argument("value", nargs="?")
    acted.add_argument("--expect", help="JSON postcondition")
    acted.add_argument("--gate")

    keyed = commands.add_parser("key", help="send key chords")
    keyed.add_argument("keys")
    keyed.add_argument("--surface")
    keyed.add_argument("--gate")

    read = commands.add_parser("read", help="read text, markdown, tables, or records")
    read.add_argument("--ref")
    read.add_argument("--surface")
    read.add_argument("--mode", choices=["text", "markdown", "tables", "records"], default="text")
    read.add_argument("--max-chars", type=int, default=8000)

    fetched = commands.add_parser("fetch", help="fetch a URL or PDF fast over HTTP or Chrome")
    fetched.add_argument("url")
    fetched.add_argument(
        "--mode", choices=["markdown", "tables", "records"], default="markdown"
    )
    fetched.add_argument("--browser", action="store_true", help="skip direct HTTP and use Chrome")

    dlg = commands.add_parser("dialog", help="answer a pending alert/confirm/prompt dialog")
    dlg.add_argument("decision", choices=["accept", "dismiss"])
    dlg.add_argument("text", nargs="?")
    dlg.add_argument("--surface")

    shown = commands.add_parser("show", help="bring a tab and its Chrome to the front, for you")
    shown.add_argument("surface")

    dl = commands.add_parser("downloads", help="list downloads on the current surface")
    dl.add_argument("--surface")

    waited = commands.add_parser("wait", help="wait for a postcondition")
    waited.add_argument("expect", help="JSON postcondition")
    waited.add_argument("--surface")
    waited.add_argument("--timeout", type=float, default=10.0)

    formed = commands.add_parser("form", help="list form fields")
    formed.add_argument("--surface")
    formed.add_argument("--root")

    filled = commands.add_parser("fill", help="fill fields from a JSON object")
    filled.add_argument("values", help='JSON such as {"f1": "Ada"}')
    filled.add_argument("--surface")
    filled.add_argument("--root")

    tools = commands.add_parser("tools", help="adapter tools on a surface")
    tools.add_argument("--surface")
    called = commands.add_parser("call", help="run an adapter tool")
    called.add_argument("name")
    called.add_argument("args", nargs="?", default="{}", help="JSON arguments")
    called.add_argument("--surface")
    called.add_argument("--gate")

    released = commands.add_parser("release", help="give up a surface")
    released.add_argument("--surface")
    released.add_argument("--close", action="store_true")

    gate = commands.add_parser("gate", help="review commits waiting for a person")
    gate_commands = gate.add_subparsers(dest="gate_command", required=True)
    gate_commands.add_parser("list")
    for name in ("approve", "reject"):
        one = gate_commands.add_parser(name)
        one.add_argument("id")

    rules = commands.add_parser(
        "rules", help="let commits that match rules you approve go ahead without asking"
    )
    rules_commands = rules.add_subparsers(dest="rules_command", required=True)
    applied = rules_commands.add_parser(
        "apply", help="load a rules file into the daemon after Touch ID; replaces earlier rules"
    )
    applied.add_argument("file", help="a rules TOML file; later edits to it change nothing")
    rule_status = rules_commands.add_parser("status", help="show the rules in force and their use")
    rule_status.add_argument("--json", action="store_true", help="output machine-readable JSON")
    rules_commands.add_parser("clear", help="drop every rule at once; no Touch ID needed")

    daemon = commands.add_parser("daemon", help="daemon control")
    daemon_commands = daemon.add_subparsers(dest="daemon_command", required=True)
    daemon_commands.add_parser("status")
    daemon_commands.add_parser("stop")

    login = commands.add_parser("login", help="open a visible browser to sign in to a site")
    login.add_argument("url", nargs="?", default="about:blank")
    login.add_argument(
        "--force", action="store_true", help="sign in even though it closes the agents' open tabs"
    )

    adapter = commands.add_parser("adapter", help="adapter tools")
    adapter_commands = adapter.add_subparsers(dest="adapter_command", required=True)
    check = adapter_commands.add_parser("check", help="validate adapter files")
    check.add_argument("paths", nargs="*")
    draft = adapter_commands.add_parser("draft", help="draft an adapter from a trace")
    draft.add_argument("trace")
    draft.add_argument("--id", default="draft/adapter")
    draft.add_argument("--tool", default="recorded_flow")

    run = commands.add_parser("run", help="run a plan of agents")
    run.add_argument("plan")
    run.add_argument("--dry-run", action="store_true")

    secret = commands.add_parser("secret", help="manage origin-bound secrets for {{secret:NAME}}")
    secret_cmds = secret.add_subparsers(dest="secret_command", required=True)
    s_add = secret_cmds.add_parser("add", help="store a password or TOTP seed")
    s_add.add_argument("name")
    s_add.add_argument("--origin", action="append", required=True)
    s_add.add_argument("--kind", choices=["text", "totp"], default="text")
    s_add.add_argument("--stdin", action="store_true", help="read the secret value from stdin")
    s_list = secret_cmds.add_parser("list", help="list stored secret names and origins")
    s_list.add_argument("--json", action="store_true", help="output machine-readable JSON")
    s_rm = secret_cmds.add_parser("remove", help="delete a stored secret")
    s_rm.add_argument("name")

    doc = commands.add_parser("doctor", help="check Chrome, daemon, Keychain, and Accessibility")
    doc.add_argument("--json", action="store_true", help="output machine-readable JSON")

    init_cmd = commands.add_parser("init", help="register jiaoduan-mcp with local AI clients")
    init_cmd.add_argument(
        "--client",
        action="append",
        help="target client; repeat for several (default: those found on this machine)",
    )
    init_cmd.add_argument(
        "--mode",
        choices=["auto", "installed", "uvx"],
        default="auto",
        help="how the MCP host should launch jiaoduan-mcp",
    )
    init_cmd.add_argument("--dry-run", action="store_true", help="preview changes without writing")
    init_cmd.add_argument("--json", action="store_true", help="output machine-readable JSON")

    watch_cmd = commands.add_parser(
        "watch", help="follow what agents do and approve their commits in this terminal"
    )
    watch_cmd.add_argument("--no-color", action="store_true", help="plain text output")

    settings_cmd = commands.add_parser(
        "settings", help="show or change preferences: show-browser on, pointer on"
    )
    settings_cmd.add_argument("name", nargs="?", help="a setting to change: show-browser, pointer")
    settings_cmd.add_argument("value", nargs="?", help="on or off")
    settings_cmd.add_argument("--json", action="store_true", help="output machine-readable JSON")

    commands.add_parser("app", help="open the macOS JiaoduanMenu companion app")
    return parser


def _json(text: str | None) -> Any:
    return None if text is None else json.loads(text)


def _open_tty() -> TextIO:
    return open("/dev/tty", "r+", encoding="utf-8")  # noqa: SIM115


def confirm_at_terminal(question: str, opener: Callable[[], TextIO] = _open_tty) -> None:
    """Ask on the controlling terminal, not stdin, so a command run by an agent cannot answer.

    An agent's shell tool has no controlling terminal. This only raises the bar, since any
    process running as the same user can reach the daemon's socket; the wall is the daemon
    asking for Touch ID or the login password (presence.py) before it approves.
    """
    try:
        terminal = opener()
    except OSError as exc:
        raise LayerError(
            "PERMISSION_DENIED", "approving a commit needs a person at a terminal",
            hint="run `jiaoduan gate approve` in your own terminal window",
        ) from exc
    with terminal:
        terminal.write(f"{question} [y/N] ")
        terminal.flush()
        answer = terminal.readline().strip().lower()
    if answer not in {"y", "yes"}:
        raise LayerError("COMMIT_DENIED", "not approved")


async def _dispatch(options: argparse.Namespace) -> str:
    command = options.command
    role = "operator" if command in {"gate", "daemon", "show"} else "agent"
    spawn = command != "daemon"
    async with Client(options.agent, role=role, spawn=spawn) as client:
        if command == "surfaces":
            return await client.call("surfaces")
        if command == "open":
            return await client.call(
                "open", target=options.target, kind=options.kind, context=options.context
            )
        if command == "nav":
            return await client.call(
                "nav", action=options.action, url=options.url, surface=options.surface
            )
        if command == "observe":
            return await client.call(
                "observe", surface=options.surface, root=options.root, mode=options.mode,
                query=options.query, role=options.role, scroll=options.scroll,
            )
        if command == "act":
            return await client.call(
                "act", ref=options.ref, action=options.action, value=options.value,
                expect=_json(options.expect), gate=options.gate,
            )
        if command == "key":
            return await client.call(
                "key", keys=options.keys, surface=options.surface, gate=options.gate
            )
        if command == "read":
            return await client.call(
                "read", ref=options.ref, surface=options.surface, mode=options.mode,
                max_chars=options.max_chars,
            )
        if command == "fetch":
            return await client.call(
                "fetch", url=options.url, mode=options.mode, fast=not options.browser
            )
        if command == "dialog":
            return await client.call(
                "dialog", accept=options.decision == "accept", text=options.text,
                surface=options.surface,
            )
        if command == "show":
            return await client.call("show", surface=options.surface)
        if command == "downloads":
            return await client.call("downloads", surface=options.surface)
        if command == "wait":
            return await client.call(
                "wait", expect=_json(options.expect), surface=options.surface,
                timeout=options.timeout,
            )
        if command == "form":
            return await client.call("form", surface=options.surface, root=options.root)
        if command == "fill":
            return await client.call(
                "fill", values=_json(options.values), surface=options.surface, root=options.root
            )
        if command == "tools":
            return await client.call("tools", surface=options.surface)
        if command == "call":
            return await client.call(
                "call", name=options.name, args=_json(options.args), surface=options.surface,
                gate=options.gate,
            )
        if command == "release":
            return await client.call("release", surface=options.surface, close=options.close)
        if command == "gate":
            if options.gate_command == "list":
                return await client.call("gate_list")
            if options.gate_command == "approve":
                pending = await client.call("gate_list")
                line = next(
                    (row for row in pending.splitlines() if row.split(" ", 1)[0] == options.id),
                    None,
                )
                if line is None:
                    raise LayerError("NOT_FOUND", f"no pending gate {options.id}")
                snapshot = json.loads(await client.call("operator_snapshot"))
                if snapshot.get("approval_check") == "touchid":
                    print(f"approve {line}: confirm with Touch ID or your password",
                          file=sys.stderr)
                else:
                    confirm_at_terminal(f"approve {line}?")
            return await client.call(f"gate_{options.gate_command}", id=options.id)
        if command == "daemon":
            return await client.call(
                "status" if options.daemon_command == "status" else "shutdown"
            )
    raise LayerError("INVALID_ARGS", f"unknown command {command}")


def _read_rules(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise LayerError("INVALID_ARGS", f"cannot read rules file {path}: {exc}") from exc


async def _rules(options: argparse.Namespace) -> str:
    """Rules live in the daemon: apply may start one, status and clear only talk to one."""
    command = options.rules_command
    if command == "apply":
        text = _read_rules(options.file)
        ruleset = parse_rules(text, now=time.time())
        async with Client(options.agent, role="operator") as client:
            snapshot = json.loads(await client.call("operator_snapshot"))
            if snapshot.get("approval_check") == "touchid":
                print(f"apply {len(ruleset.rules)} rule(s) from {options.file}: confirm with "
                      "Touch ID or your password", file=sys.stderr)
            else:
                confirm_at_terminal(f"{sheet_reason(ruleset)}?")
            return await client.call("rules_apply", text=text)
    try:
        async with Client(options.agent, role="operator", spawn=False) as client:
            if command == "status":
                return await client.call("rules_status", json=options.json)
            return await client.call("rules_clear")
    except LayerError as exc:
        if exc.code != BACKEND_UNAVAILABLE:
            raise
    idle = status_payload(RuleBook(), None, time.time())
    return json.dumps(idle) if command == "status" and options.json else status_text(idle)


def tabs_lost(listing: str) -> list[str]:
    """The web tabs in a `surfaces` listing that a daemon shutdown would throw away."""
    return [
        line for line in listing.splitlines()
        if line.startswith("web:") and not line.rstrip().endswith("about:blank")
    ]


async def _login(url: str, force: bool) -> str:
    """An ordinary, uncontrolled browser on the agents' profile, so a person can sign in."""
    from jiaoduan.backends.web.launch import (
        ChromeNotFound,
        ProfileBusy,
        default_profile,
        run_chrome_for_person,
    )

    try:
        async with Client(CLI_AGENT, role="operator", spawn=False) as client:
            lost = tabs_lost(await client.call("surfaces"))
            if lost and not force:
                raise LayerError(
                    SURFACES_OPEN,
                    f"signing in restarts the browser and closes {len(lost)} open tab(s): "
                    + "; ".join(line[:80] for line in lost),
                    hint="finish or abandon those tabs first, or pass --force",
                )
            await client.call("shutdown")
    except LayerError as exc:
        if exc.code == SURFACES_OPEN:
            raise
        # no daemon was running, which is what login needs
    print("Sign in, then quit that Chrome (Cmd-Q on macOS; closing its window is not enough).")
    try:
        await run_chrome_for_person(default_profile(), url)
    except (ChromeNotFound, ProfileBusy) as exc:
        raise LayerError(BACKEND_UNAVAILABLE, str(exc)) from exc
    return "signed-in state saved to the agent profile"


def _tty_ask() -> tuple[Callable[[str], Any] | None, TextIO | None]:
    """A prompt on the controlling terminal, or none when there is no person at one."""
    try:
        terminal = _open_tty()
    except OSError:
        return None, None

    async def ask(question: str) -> str:
        def prompt() -> str:
            terminal.write(question)
            terminal.flush()
            return terminal.readline()

        return await asyncio.to_thread(prompt)

    return ask, terminal


def _watch(*, color: bool) -> str:
    from jiaoduan.cli.watch import Watcher

    ask, terminal = _tty_ask()
    paint = color and sys.stdout.isatty() and "NO_COLOR" not in os.environ

    def write(line: str) -> None:
        print(line, flush=True)

    async def run() -> None:
        client = Client(CLI_AGENT, role="operator", spawn=False)
        try:
            await Watcher(client, write, ask=ask, color=paint).run()
        finally:
            await client.close()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    finally:
        if terminal is not None:
            terminal.close()
    return "stopped watching"


def _settings(name: str | None, value: str | None, *, as_json: bool) -> str:
    from jiaoduan.daemon import settings

    if name is None:
        current = settings.load()
    elif value is None:
        raise LayerError("INVALID_ARGS", f"say on or off: `jiaoduan settings {name} on`")
    else:
        current = settings.update(name, value)
    if as_json:
        return json.dumps(asdict(current))
    lines = [f"{key.replace('_', '-')}: {'on' if on else 'off'}"
             for key, on in asdict(current).items()]
    if name == "pointer":
        lines.append("takes effect once jiaoduand (`jiaoduan daemon stop`) and your AI app "
                     "restart; the AI app lists its tools when it starts")
    elif name is not None:
        lines.append("takes effect the next time jiaoduand starts (`jiaoduan daemon stop`)")
    return "\n".join(lines)


def _run_special(options: argparse.Namespace) -> str | None:
    if options.command == "login":
        return asyncio.run(_login(options.url, options.force))
    if options.command == "rules":
        return asyncio.run(_rules(options))
    if options.command == "adapter":
        from jiaoduan.adapters.tools import check_paths, draft_from_trace

        if options.adapter_command == "check":
            return check_paths(options.paths)
        return draft_from_trace(options.trace, options.id, options.tool)
    if options.command == "run":
        from jiaoduan.orchestrator.run import run_plan

        return run_plan(options.plan, dry_run=options.dry_run)
    if options.command == "secret":
        from jiaoduan.secrets import Secret, default_store

        store = default_store()
        if options.secret_command == "add":
            value = (
                sys.stdin.readline().rstrip("\r\n")
                if options.stdin
                else getpass.getpass(f"Secret value for {options.name}: ")
            )
            store.put(Secret(options.name, value, tuple(options.origin), options.kind))
            return f"stored secret {options.name}"
        if options.secret_command == "list":
            rows = store.listing()
            if options.json:
                return json.dumps(
                    [{"name": n, "kind": k, "origins": list(o)} for n, k, o in rows],
                    ensure_ascii=False,
                )
            return "\n".join(f"{n} ({k}) {', '.join(o)}" for n, k, o in rows) or "no secrets"
        removed = store.delete(options.name)
        return f"removed {options.name}" if removed else f"no secret named {options.name}"
    if options.command == "doctor":
        from jiaoduan.cli.setup import format_doctor, run_doctor

        return format_doctor(run_doctor(), as_json=options.json)
    if options.command == "init":
        from jiaoduan.cli.setup import format_init, init_mcp_clients

        results = init_mcp_clients(
            options.client,
            mode=options.mode,
            dry_run=options.dry_run,
            claude_cli=shutil.which("claude"),
        )
        if options.json:
            return json.dumps(
                [{**asdict(r), "path": str(r.path)} for r in results], ensure_ascii=False
            )
        return format_init(results)
    if options.command == "watch":
        return _watch(color=not options.no_color)
    if options.command == "settings":
        return _settings(options.name, options.value, as_json=options.json)
    if options.command == "app":
        from jiaoduan.cli.setup import find_menu_app

        app_path = find_menu_app()
        if app_path is None:
            raise LayerError(
                "NOT_FOUND",
                "JiaoduanMenu.app is not installed yet",
                hint="download JiaoduanMenu-macOS.zip from the latest GitHub release, or build "
                "it with `./macos/scripts/build_app.sh`",
            )
        subprocess.Popen(["open", str(app_path)])
        return f"opened {app_path}"
    return None


def main(argv: Sequence[str] | None = None) -> None:
    options = _parser().parse_args(argv)
    try:
        special = _run_special(options)
        print(special if special is not None else asyncio.run(_dispatch(options)))
    except LayerError as exc:
        print(exc.render(), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
