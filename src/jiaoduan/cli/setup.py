"""Environment diagnostics (`doctor`) and one-command MCP client wiring (`init`)."""

from __future__ import annotations

import asyncio
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, Literal

from jiaoduan import __version__
from jiaoduan.backends.web.launch import ChromeNotFound, find_chrome
from jiaoduan.core import paths
from jiaoduan.core.errors import INVALID_ARGS, LayerError
from jiaoduan.daemon.client import Client
from jiaoduan.daemon.presence import TrustOperatorRole, Unavailable, default_presence
from jiaoduan.secrets.store import atomic_write, default_store

Status = Literal["ok", "warn", "fail"]
CommandMode = Literal["auto", "installed", "uvx"]
ConfigFormat = Literal["json", "toml"]


@dataclass(frozen=True)
class DiagnosticCheck:
    name: str
    status: Status
    detail: str
    hint: str = ""


@dataclass(frozen=True)
class ClientSpec:
    id: str
    label: str
    config_path: Path
    detect: tuple[Path, ...] = ()
    servers_key: str = "mcpServers"
    config_format: ConfigFormat = "json"
    stdio_type: bool = False


@dataclass(frozen=True)
class InitResult:
    client: str
    label: str
    path: Path
    status: Literal["configured", "would-configure", "skipped"]
    command: list[str]


def _bundles(folders: tuple[Path, ...], name: str) -> tuple[Path, ...]:
    return tuple(folder / name for folder in folders)


def client_specs(home: Path | None = None) -> tuple[ClientSpec, ...]:
    """Known MCP host configuration files on macOS and Linux."""
    root = home or Path.home()
    apps: tuple[Path, ...]
    if sys.platform == "darwin":
        claude_desktop = root / "Library/Application Support/Claude/claude_desktop_config.json"
        vscode = root / "Library/Application Support/Code/User/mcp.json"
        apps = (Path("/Applications"), root / "Applications")
    else:
        claude_desktop = root / ".config/Claude/claude_desktop_config.json"
        vscode = root / ".config/Code/User/mcp.json"
        apps = ()

    codex_home = os.environ.get("CODEX_HOME") if home is None else None
    codex = Path(codex_home) if codex_home else root / ".codex"
    return (
        ClientSpec("claude-code", "Claude Code", root / ".claude.json", (root / ".claude",)),
        ClientSpec(
            "claude-desktop",
            "Claude Desktop",
            claude_desktop,
            (claude_desktop.parent, *_bundles(apps, "Claude.app")),
        ),
        ClientSpec(
            "cursor",
            "Cursor",
            root / ".cursor/mcp.json",
            (root / ".cursor", *_bundles(apps, "Cursor.app")),
        ),
        ClientSpec(
            "antigravity",
            "Antigravity",
            root / ".gemini/antigravity/mcp_config.json",
            (root / ".gemini/antigravity", *_bundles(apps, "Antigravity.app")),
        ),
        # Only the settings file marks Gemini CLI: Antigravity also lives under ~/.gemini.
        ClientSpec("gemini-cli", "Gemini CLI", root / ".gemini/settings.json"),
        ClientSpec(
            "codex",
            "Codex CLI",
            codex / "config.toml",
            (codex,),
            servers_key="mcp_servers",
            config_format="toml",
        ),
        ClientSpec(
            "vscode",
            "VS Code",
            vscode,
            (vscode.parent,),
            servers_key="servers",
            stdio_type=True,
        ),
    )


CLIENT_IDS = ", ".join(spec.id for spec in client_specs())


def find_menu_app(search_roots: tuple[Path, ...] | None = None) -> Path | None:
    """Locate the native macOS JiaoduanMenu.app bundle if installed or built locally."""
    if sys.platform != "darwin":
        return None
    candidates = list(
        search_roots
        or (
            Path("/Applications/JiaoduanMenu.app"),
            Path.home() / "Applications/JiaoduanMenu.app",
            Path(__file__).resolve().parents[2] / "macos/build/JiaoduanMenu.app",
        )
    )
    return next((path for path in candidates if path.exists()), None)


def resolve_mcp_command(mode: CommandMode = "auto") -> list[str]:
    """Choose a reliable MCP command line usable from GUI apps (minimal PATH)."""
    if mode == "uvx":
        uvx = shutil.which("uvx") or "uvx"
        return [uvx, "--from", "jiaoduan", "jiaoduan-mcp"]
    sibling = Path(sys.executable).with_name("jiaoduan-mcp")
    if sibling.exists():
        return [str(sibling)]
    found = shutil.which("jiaoduan-mcp")
    if found:
        return [found]
    return [sys.executable, "-m", "jiaoduan.mcp"]


def _check_python() -> DiagnosticCheck:
    ver = platform.python_version()
    return DiagnosticCheck("python", "ok", f"Python {ver} ({sys.executable})")


def _check_chrome() -> DiagnosticCheck:
    try:
        chrome = find_chrome()
    except ChromeNotFound as exc:
        hint = (
            "install Google Chrome (`brew install --cask google-chrome`) or set JIAODUAN_CHROME"
            if sys.platform == "darwin"
            else "install google-chrome/chromium or set JIAODUAN_CHROME"
        )
        return DiagnosticCheck("chrome", "fail", str(exc), hint)
    detail = chrome
    try:
        out = subprocess.run(
            [chrome, "--version"], capture_output=True, text=True, timeout=3.0, check=False
        )
        if out.returncode == 0 and out.stdout.strip():
            detail = f"{out.stdout.strip()} ({chrome})"
    except subprocess.TimeoutExpired:
        detail = f"{chrome} (version unknown: `--version` took over 3 s)"
    except OSError as exc:
        detail = f"{chrome} (version unknown: {exc.strerror or exc})"
    return DiagnosticCheck("chrome", "ok", detail)


def _check_daemon() -> DiagnosticCheck:
    try:
        sock = paths.socket_path()
    except RuntimeError as exc:
        return DiagnosticCheck("daemon", "fail", str(exc), "set a shorter JIAODUAN_HOME path")

    async def _probe() -> str:
        async with Client("doctor", role="operator", spawn=False) as client:
            return await client.call("status")

    try:
        status_text = asyncio.run(_probe())
        return DiagnosticCheck("daemon", "ok", f"running ({status_text}) at {sock}")
    except LayerError:
        return DiagnosticCheck(
            "daemon",
            "warn",
            f"not running yet (starts automatically on first tool call; socket {sock})",
        )


def _check_secrets() -> DiagnosticCheck:
    try:
        rows = default_store().listing()
        backend = (
            "macOS Keychain"
            if sys.platform == "darwin"
            else f"0600 file ({paths.secrets_file_path()})"
        )
        return DiagnosticCheck("secrets", "ok", f"{len(rows)} secret(s) via {backend}")
    except LayerError as exc:
        return DiagnosticCheck("secrets", "warn", exc.message, exc.hint or "")


def _check_approval() -> DiagnosticCheck:
    check = default_presence()
    if isinstance(check, TrustOperatorRole):
        return DiagnosticCheck(
            "approval",
            "warn",
            "JIAODUAN_APPROVE=none: any process running as you can approve a commit gate "
            "or apply rules that approve commits without a person",
            "an agent with a shell can approve its own gates and apply its own rules; "
            "unset JIAODUAN_APPROVE on macOS",
        )
    if isinstance(check, Unavailable):
        return DiagnosticCheck("approval", "fail", check.why, check.hint)
    return DiagnosticCheck(
        "approval", "ok",
        "commit gates and `jiaoduan rules apply` ask for Touch ID or your login password"
    )


def _check_mac() -> list[DiagnosticCheck]:
    if sys.platform != "darwin":
        return []
    checks: list[DiagnosticCheck] = []
    try:
        import ApplicationServices
    except ImportError:
        checks.append(
            DiagnosticCheck(
                "macos-ax",
                "warn",
                "PyObjC not installed (web works; native macOS app driving disabled)",
                "reinstall jiaoduan (`pipx reinstall jiaoduan` or `uv sync`); "
                "PyObjC ships with it on macOS",
            )
        )
    else:
        trusted = bool(ApplicationServices.AXIsProcessTrusted())
        if trusted:
            checks.append(DiagnosticCheck("macos-ax", "ok", "Accessibility permission granted"))
        else:
            checks.append(
                DiagnosticCheck(
                    "macos-ax",
                    "warn",
                    "Accessibility permission not yet granted to this terminal/runtime",
                    (
                        "enable in System Settings -> Privacy & Security -> "
                        "Accessibility for native macOS app control"
                    ),
                )
            )
    checks.extend(_check_pointer())
    app_path = find_menu_app()
    if app_path:
        checks.append(DiagnosticCheck("menu-app", "ok", f"JiaoduanMenu.app found at {app_path}"))
    else:
        checks.append(
            DiagnosticCheck(
                "menu-app",
                "warn",
                "JiaoduanMenu.app not installed yet",
                "build with `./macos/scripts/build_app.sh` or open the macOS release app",
            )
        )
    return checks


def _check_pointer() -> list[DiagnosticCheck]:
    """look needs Screen Recording, but only once the person turned look and pointer on."""
    from jiaoduan.daemon.settings import pointer_enabled

    if not pointer_enabled():
        return []
    import Quartz

    if Quartz.CGPreflightScreenCaptureAccess():
        return [DiagnosticCheck("pointer", "ok", "look and pointer on; Screen Recording granted")]
    return [DiagnosticCheck(
        "pointer", "warn", "look and pointer are on, but Screen Recording is not granted",
        "enable in System Settings -> Privacy & Security -> Screen Recording for the "
        "terminal or app that runs jiaoduan, or turn them off: `jiaoduan settings pointer off`",
    )]


def _check_extras() -> DiagnosticCheck:
    parts: list[str] = []
    for pkg in ("mcp", "pypdf"):
        try:
            parts.append(f"{pkg}=={metadata.version(pkg)}")
        except metadata.PackageNotFoundError:
            if pkg == "mcp":
                return DiagnosticCheck("packages", "fail", "mcp package missing")
            parts.append(f"{pkg}=not installed (optional)")
    return DiagnosticCheck("packages", "ok", ", ".join(parts))


def _registered(spec: ClientSpec) -> bool:
    """Whether the client's config already names jiaoduan; unreadable configs count as no."""
    try:
        text = spec.config_path.read_text(encoding="utf-8")
        data = tomllib.loads(text) if spec.config_format == "toml" else json.loads(text)
    except (OSError, ValueError):
        return False
    servers = data.get(spec.servers_key) if isinstance(data, dict) else None
    return isinstance(servers, dict) and "jiaoduan" in servers


def _check_clients(home: Path | None = None) -> DiagnosticCheck:
    configured = [spec.id for spec in client_specs(home) if _registered(spec)]
    if configured:
        return DiagnosticCheck("mcp-clients", "ok", f"configured: {', '.join(configured)}")
    return DiagnosticCheck(
        "mcp-clients",
        "warn",
        "no MCP clients configured for jiaoduan yet",
        "run `jiaoduan init` to register jiaoduan-mcp automatically",
    )


def run_doctor(home: Path | None = None) -> list[DiagnosticCheck]:
    """Run all local readiness checks without mutating system state."""
    checks = [
        _check_python(),
        _check_extras(),
        _check_chrome(),
        _check_daemon(),
        _check_secrets(),
        _check_approval(),
        *_check_mac(),
        _check_clients(home),
    ]
    return checks


def format_doctor(checks: list[DiagnosticCheck], *, as_json: bool = False) -> str:
    if as_json:
        return json.dumps(
            {"version": __version__, "checks": [asdict(c) for c in checks]},
            ensure_ascii=False,
            indent=2,
        )
    badge = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL"}
    lines = [f"jiaoduan {__version__} environment check", ""]
    for item in checks:
        lines.append(f"[{badge[item.status]}] {item.name}: {item.detail}")
        if item.hint:
            lines.append(f"       -> {item.hint}")
    fails = sum(1 for c in checks if c.status == "fail")
    warns = sum(1 for c in checks if c.status == "warn")
    lines.append("")
    lines.append(f"summary: {len(checks) - fails - warns} ok, {warns} warn, {fails} fail")
    return "\n".join(lines)


def _client_detected(spec: ClientSpec) -> bool:
    return spec.config_path.exists() or any(path.exists() for path in spec.detect)


Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


def _run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(argv), capture_output=True, text=True, timeout=30, check=False)


def _register_with_claude_cli(claude_cli: str, cmd: list[str], runner: Runner) -> None:
    """Claude Code rewrites ~/.claude.json while it runs, so let its own CLI make the change."""
    runner([claude_cli, "mcp", "remove", "--scope", "user", "jiaoduan"])
    added = runner([claude_cli, "mcp", "add", "--scope", "user", "jiaoduan", "--", *cmd])
    if added.returncode != 0:
        raise LayerError(
            INVALID_ARGS,
            f"`claude mcp add` failed: {(added.stderr or added.stdout).strip()}",
            hint="run `claude mcp add --scope user jiaoduan -- " + " ".join(cmd) + "` yourself",
        )


def _server_entry(spec: ClientSpec, cmd: list[str]) -> dict[str, Any]:
    entry: dict[str, Any] = {"type": "stdio"} if spec.stdio_type else {}
    entry.update(command=cmd[0], args=cmd[1:])
    return entry


def _existing_mode(path: Path) -> int:
    return path.stat().st_mode & 0o777 if path.exists() else 0o644


def _write_json_config(spec: ClientSpec, entry: dict[str, Any], *, dry_run: bool) -> None:
    path = spec.config_path
    file_mode = _existing_mode(path)
    raw: Any = {}
    if path.exists():
        try:
            content = path.read_text(encoding="utf-8")
            raw = json.loads(content) if content.strip() else {}
        except (OSError, json.JSONDecodeError) as exc:
            raise LayerError(
                INVALID_ARGS,
                f"could not parse {path}: {exc}",
                hint="fix invalid JSON (comments included) in that file before `jiaoduan init`",
            ) from exc
        if not isinstance(raw, dict):
            raise LayerError(INVALID_ARGS, f"expected a JSON object in {path}")
    servers = raw.get(spec.servers_key)
    if servers is None:
        servers = raw[spec.servers_key] = {}
    elif not isinstance(servers, dict):
        raise LayerError(INVALID_ARGS, f"{spec.servers_key} in {path} is not a JSON object")
    servers["jiaoduan"] = entry
    if not dry_run:
        atomic_write(path, json.dumps(raw, indent=2) + "\n", mode=file_mode)


_TOML_TABLE = re.compile(r"^\s*\[\[?([^\[\]]+)\]\]?\s*(#.*)?$")


def upsert_toml_table(text: str, table: str, values: dict[str, Any]) -> str:
    """``text`` with ``[table]`` and its subtables replaced by ``values``; the rest kept as is.

    Values are written as JSON literals, which TOML reads the same for strings and lists.
    """
    kept: list[str] = []
    inside = False
    for line in text.splitlines(keepends=True):
        header = _TOML_TABLE.match(line)
        if header:
            name = re.sub(r'[\s"]', "", header.group(1))
            inside = name == table or name.startswith(table + ".")
        if not inside:
            kept.append(line)
    body = "".join(kept).rstrip("\n")
    lines = [f"[{table}]"] + [
        f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in values.items()
    ]
    return (body + "\n\n" if body else "") + "\n".join(lines) + "\n"


def _write_toml_config(spec: ClientSpec, entry: dict[str, Any], *, dry_run: bool) -> None:
    path = spec.config_path
    file_mode = _existing_mode(path)
    hint = f"add a [{spec.servers_key}.jiaoduan] table to {path} by hand"
    try:
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        tomllib.loads(current)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise LayerError(INVALID_ARGS, f"could not parse {path}: {exc}", hint=hint) from exc
    updated = upsert_toml_table(current, f"{spec.servers_key}.jiaoduan", entry)
    try:
        written = tomllib.loads(updated).get(spec.servers_key, {}).get("jiaoduan")
    except tomllib.TOMLDecodeError as exc:
        raise LayerError(
            INVALID_ARGS, f"could not add jiaoduan to {path}: {exc}", hint=hint
        ) from exc
    if written != entry:
        raise LayerError(INVALID_ARGS, f"could not add jiaoduan to {path}", hint=hint)
    if not dry_run:
        atomic_write(path, updated, mode=file_mode)


def init_mcp_clients(
    targets: list[str] | None = None,
    *,
    mode: CommandMode = "auto",
    dry_run: bool = False,
    home: Path | None = None,
    claude_cli: str | None = None,
    runner: Runner = _run,
) -> list[InitResult]:
    """Write or preview the `jiaoduan` MCP server entry for each chosen client.

    With no targets, only clients found on this machine are configured; none found means
    nothing is written. Claude Code goes through ``claude_cli`` when one is given.
    """
    specs = {spec.id: spec for spec in client_specs(home)}
    if targets:
        unknown = [name for name in targets if name not in specs and name != "all"]
        if unknown:
            raise LayerError(
                INVALID_ARGS,
                f"unknown MCP client(s): {', '.join(unknown)}",
                hint=f"valid clients: {', '.join(specs)}, all",
            )
        chosen = list(specs.values()) if "all" in targets else [specs[name] for name in targets]
    else:
        chosen = [spec for spec in specs.values() if _client_detected(spec)]

    cmd = resolve_mcp_command(mode)
    status: Literal["configured", "would-configure"] = (
        "would-configure" if dry_run else "configured"
    )
    results: list[InitResult] = []
    for spec in chosen:
        if spec.id == "claude-code" and claude_cli is not None:
            if not dry_run:
                _register_with_claude_cli(claude_cli, cmd, runner)
        elif spec.config_format == "toml":
            _write_toml_config(spec, _server_entry(spec, cmd), dry_run=dry_run)
        else:
            _write_json_config(spec, _server_entry(spec, cmd), dry_run=dry_run)
        results.append(InitResult(spec.id, spec.label, spec.config_path, status, cmd))
    return results


def format_init(results: list[InitResult]) -> str:
    if not results:
        return (
            "No MCP clients found on this machine, so nothing was changed.\n"
            f"Name one with --client ({CLIENT_IDS}, all)."
        )
    lines = []
    for res in results:
        cmd_str = " ".join(res.command)
        lines.append(f"[{res.status}] {res.label} -> {res.path} ({cmd_str})")
    lines.append("")
    lines.append("Next step: run `jiaoduan doctor` to verify Chrome and Accessibility permissions.")
    return "\n".join(lines)
