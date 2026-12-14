"""Tests for starting Chrome's process apart from the daemon's terminal."""

from __future__ import annotations

import os
import signal
from collections.abc import Iterator
from typing import Any

import pytest

from jiaoduan.backends.web import launch
from jiaoduan.backends.web.launch import spawn_detached

_SLEEP = ["/bin/sh", "-c", "sleep 30"]


@pytest.fixture
def children() -> Iterator[list[int]]:
    pids: list[int] = []
    yield pids
    for pid in pids:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)


def test_the_child_leads_its_own_process_group(children: list[int]) -> None:
    """A new session where the platform offers one, else a new group in this session."""
    pid = spawn_detached(_SLEEP[0], _SLEEP, [])
    children.append(pid)
    assert os.getpgid(pid) == pid
    assert os.getsid(pid) in (pid, os.getsid(0))


def test_without_setsid_the_child_still_gets_its_own_process_group(
    children: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    real_spawn = os.posix_spawn
    calls: list[dict[str, Any]] = []

    def spawn_without_setsid(*args: Any, **kwargs: Any) -> int:
        calls.append(kwargs)
        if kwargs.get("setsid"):
            raise NotImplementedError("posix_spawn: setsid unavailable on this platform")
        return real_spawn(*args, **kwargs)

    monkeypatch.setattr(launch.os, "posix_spawn", spawn_without_setsid)
    pid = spawn_detached(_SLEEP[0], _SLEEP, [])
    children.append(pid)
    assert [call.get("setpgroup") for call in calls] == [None, 0]
    assert os.getpgid(pid) == pid
    assert os.getpgid(pid) != os.getpgid(0)
    assert os.getsid(pid) == os.getsid(0)
