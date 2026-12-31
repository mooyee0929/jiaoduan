from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from jiaoduan.backends.web.launch import ProfileBusy, profile_owner, run_chrome_for_person


def _fake_chrome(tmp_path: Path, body: str) -> str:
    script = tmp_path / "chrome"
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o755)
    return str(script)


def _lock(profile: Path, pid: int) -> None:
    profile.mkdir(parents=True, exist_ok=True)
    (profile / "SingletonLock").symlink_to(f"some-host.local-{pid}")


def test_person_chrome_has_no_debugging_connection(tmp_path: Path) -> None:
    async def run() -> None:
        seen = tmp_path / "args"
        chrome = _fake_chrome(tmp_path, f'printf "%s\\n" "$@" > "{seen}"')
        profile = tmp_path / "profile"
        await run_chrome_for_person(profile, "https://x.test/", chrome=chrome)
        args = seen.read_text().splitlines()
        assert f"--user-data-dir={profile}" in args
        assert args[-1] == "https://x.test/"
        assert not [arg for arg in args if "debugging" in arg or "automation" in arg]

    asyncio.run(run())


def test_refuses_while_another_chrome_has_the_profile(tmp_path: Path) -> None:
    async def run() -> None:
        started = tmp_path / "started"
        chrome = _fake_chrome(tmp_path, f'touch "{started}"')
        profile = tmp_path / "profile"
        _lock(profile, os.getpid())
        with pytest.raises(ProfileBusy, match=str(os.getpid())):
            await run_chrome_for_person(profile, "https://x.test/", chrome=chrome, free_within=0.2)
        assert not started.exists()

    asyncio.run(run())


def test_waits_for_the_profile_to_be_free(tmp_path: Path) -> None:
    async def run() -> None:
        started = tmp_path / "started"
        chrome = _fake_chrome(tmp_path, f'touch "{started}"')
        profile = tmp_path / "profile"
        _lock(profile, os.getpid())
        login = asyncio.create_task(
            run_chrome_for_person(profile, "https://x.test/", chrome=chrome)
        )
        await asyncio.sleep(0.2)
        assert not started.exists()
        (profile / "SingletonLock").unlink()
        await asyncio.wait_for(login, 5)
        assert started.exists()

    asyncio.run(run())


def test_interrupting_login_quits_the_browser(tmp_path: Path) -> None:
    async def run() -> None:
        pid_file = tmp_path / "pid"
        chrome = _fake_chrome(tmp_path, f'echo $$ > "{pid_file}"\nexec sleep 60')
        login = asyncio.create_task(
            run_chrome_for_person(tmp_path / "profile", "https://x.test/", chrome=chrome)
        )
        for _ in range(100):
            if pid_file.exists() and pid_file.read_text().strip():
                break
            await asyncio.sleep(0.05)
        login.cancel()
        with pytest.raises(asyncio.CancelledError):
            await login
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)

    asyncio.run(run())


def test_profile_owner_ignores_missing_and_malformed_locks(tmp_path: Path) -> None:
    assert profile_owner(tmp_path) is None
    (tmp_path / "SingletonLock").symlink_to("not-a-pid")
    assert profile_owner(tmp_path) is None
