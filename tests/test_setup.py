"""Tests for jiaoduan doctor, init, and packaging helpers."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from jiaoduan import cli
from jiaoduan.errors import INVALID_ARGS, LayerError
from jiaoduan.setup import format_doctor, format_init, init_mcp_clients, run_doctor


def test_init_preserves_existing_mcp_servers_and_keys(tmp_path: Path) -> None:
    cursor_cfg = tmp_path / ".cursor/mcp.json"
    cursor_cfg.parent.mkdir(parents=True)
    cursor_cfg.write_text(
        json.dumps(
            {
                "otherSetting": True,
                "mcpServers": {"github": {"command": "npx", "args": ["-y", "gh"]}},
            }
        ),
        encoding="utf-8",
    )

    results = init_mcp_clients(["cursor"], mode="uvx", home=tmp_path)
    assert len(results) == 1
    assert results[0].status == "configured"

    updated = json.loads(cursor_cfg.read_text(encoding="utf-8"))
    assert updated["otherSetting"] is True
    assert "github" in updated["mcpServers"]
    assert updated["mcpServers"]["jiaoduan"]["args"] == ["--from", "jiaoduan", "jiaoduan-mcp"]


def test_init_handles_empty_config_file(tmp_path: Path) -> None:
    agy_cfg = tmp_path / ".gemini/antigravity/mcp_config.json"
    agy_cfg.parent.mkdir(parents=True)
    agy_cfg.write_text("", encoding="utf-8")
    results = init_mcp_clients(["antigravity"], home=tmp_path)
    assert results[0].status == "configured"
    data = json.loads(agy_cfg.read_text(encoding="utf-8"))
    assert "jiaoduan" in data["mcpServers"]


def test_init_dry_run_does_not_write_file(tmp_path: Path) -> None:
    claude_cfg = tmp_path / ".claude.json"
    results = init_mcp_clients(["claude-code"], dry_run=True, home=tmp_path)
    assert len(results) == 1
    assert results[0].status == "would-configure"
    assert not claude_cfg.exists()


def test_init_unknown_client_raises_invalid_args(tmp_path: Path) -> None:
    with pytest.raises(LayerError) as exc_info:
        init_mcp_clients(["nonexistent"], home=tmp_path)
    assert exc_info.value.code == INVALID_ARGS


def test_doctor_runs_and_formats_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("JIAODUAN_HOME", str(tmp_path / "jh"))
    monkeypatch.setenv("JIAODUAN_MOCK_KEYCHAIN", "1")
    checks = run_doctor(home=tmp_path)
    names = {c.name for c in checks}
    assert {"python", "packages", "chrome", "daemon", "secrets", "mcp-clients"} <= names
    payload = json.loads(format_doctor(checks, as_json=True))
    assert payload["checks"]


def _file_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep CLI secret commands off the real login Keychain."""
    from jiaoduan.secrets.store import FileSecretStore

    path = tmp_path / "secrets.json"
    monkeypatch.setattr("jiaoduan.secrets.default_store", lambda: FileSecretStore(path))


def test_secret_add_stdin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("JIAODUAN_HOME", str(tmp_path / "jh"))
    _file_store(monkeypatch, tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO("s3cr3t-pass\n"))
    cli.main(["secret", "add", "demo_pass", "--origin", "https://example.com", "--stdin"])
    out = capsys.readouterr().out
    assert "stored secret demo_pass" in out


def test_secret_list_json_needs_no_daemon_and_never_shows_values(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("JIAODUAN_HOME", str(tmp_path / "jh"))
    _file_store(monkeypatch, tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO("s3cr3t-pass\n"))
    cli.main(["secret", "add", "demo_pass", "--origin", "https://example.com", "--stdin"])
    capsys.readouterr()
    cli.main(["secret", "list", "--json"])
    out = capsys.readouterr().out
    assert json.loads(out) == [
        {"name": "demo_pass", "kind": "text", "origins": ["https://example.com"]}
    ]
    assert "s3cr3t" not in out


def test_doctor_warns_when_any_operator_connection_may_approve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jiaoduan.setup import _check_approval

    monkeypatch.setenv("JIAODUAN_APPROVE", "none")
    check = _check_approval()
    assert check.status == "warn" and "approve" in check.detail
    monkeypatch.setenv("JIAODUAN_APPROVE", "faceid")
    assert _check_approval().status == "fail"


def test_init_without_targets_skips_clients_that_are_not_installed(tmp_path: Path) -> None:
    results = init_mcp_clients(home=tmp_path)
    assert results == []
    assert list(tmp_path.iterdir()) == []
    assert "nothing was changed" in format_init(results)


def test_init_finds_claude_code_by_its_folder_not_by_the_home_folder(tmp_path: Path) -> None:
    (tmp_path / ".claude").mkdir()
    results = init_mcp_clients(home=tmp_path, dry_run=True)
    assert [r.client for r in results] == ["claude-code"]


def test_init_registers_claude_code_through_its_own_cli(tmp_path: Path) -> None:
    import subprocess

    calls: list[list[str]] = []

    def runner(argv: object) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))  # type: ignore[call-overload]
        return subprocess.CompletedProcess(list(argv), 0, "", "")  # type: ignore[call-overload]

    results = init_mcp_clients(
        ["claude-code"], mode="uvx", home=tmp_path, claude_cli="/bin/claude", runner=runner
    )
    assert results[0].status == "configured"
    assert not (tmp_path / ".claude.json").exists()
    assert calls[0] == ["/bin/claude", "mcp", "remove", "--scope", "user", "jiaoduan"]
    assert calls[1][:6] == ["/bin/claude", "mcp", "add", "--scope", "user", "jiaoduan"]
    assert calls[1][6] == "--" and calls[1][8:] == ["--from", "jiaoduan", "jiaoduan-mcp"]


def test_init_keeps_the_config_file_permissions(tmp_path: Path) -> None:
    cfg = tmp_path / ".cursor/mcp.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("{}", encoding="utf-8")
    cfg.chmod(0o600)
    init_mcp_clients(["cursor"], home=tmp_path)
    assert cfg.stat().st_mode & 0o777 == 0o600
