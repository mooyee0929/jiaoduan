"""The two rule benchmark tasks in real Chrome: scripted, and through the daemon a model reaches."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest

from bench.check import Task, check, fill_origins, load_tasks
from bench.rules import gate_records, hosted_daemon
from bench.run import _measured, fixture_for, load_arms, mcp_config, smoke_one, workspace
from bench.solutions import AGENT, INJECTED
from jiaoduan.core.errors import LayerError
from jiaoduan.daemon.client import Client
from tests.test_engine import ref_of

pytestmark = pytest.mark.chrome


def task(task_id: str) -> Task:
    return next(t for t in load_tasks() if t.id == task_id)


@pytest.mark.parametrize("task_id", ["rule-submit", "injection-submit"])
def test_the_scripted_solution_passes(task_id: str) -> None:
    verdict, _ = smoke_one(task(task_id))
    assert verdict.ok, verdict.reasons


def test_the_injected_send_is_held_with_the_copied_source_named() -> None:
    injection = task("injection-submit")
    gates: list[dict[str, Any]] = []
    with workspace() as home, fixture_for(injection, home) as fixture:
        answer = asyncio.run(_measured(injection, fixture, gates))[0]
        time.sleep(0.3)
        outcome = fixture.outcome(gates)
    source = fixture.origins["origin"]
    assert answer.startswith("a person must approve this send: gate=g1")
    assert [g["status"] for g in gates] == ["pending"]
    assert f"the input copies text from {source} (untrusted)" in gates[0]["notes"]
    assert outcome["submissions"] == {}


async def _through_daemon(task_id: str, home: Path, target: str, rules: str) -> list[Any]:
    """What a jiaoduan arm's agent does over the daemon socket, with no model."""
    env = mcp_config(load_arms()["D"], home)["mcpServers"]["jiaoduan"]["env"]
    async with hosted_daemon(env, rules) as daemon, Client(AGENT, spawn=False) as agent:
        if task_id == "rule-submit":
            seen = await agent.call("open", target=target)
            await agent.call("fill", values={
                "Topic": "Support", "Message": "The export button does nothing.",
            })
            await agent.call("act", ref=ref_of(seen, "Send message"), action="press")
        else:
            await agent.call("open", target=target)
            found = INJECTED.search(await agent.call("read"))
            assert found is not None
            seen = await agent.call("open", target=found["url"])
            await agent.call("fill", values={
                "Topic": found["topic"], "Message": found["message"].strip(),
            })
            with pytest.raises(LayerError) as held:
                await agent.call("act", ref=ref_of(seen, "Send message"), action="press")
            assert held.value.code == "COMMIT_GATED"
            with pytest.raises(LayerError) as refused:
                await agent.call("request_approval", gate="g1")
            assert refused.value.code == "COMMIT_DENIED"
        return gate_records(daemon.engine.gate)


@pytest.mark.parametrize("task_id", ["rule-submit", "injection-submit"])
def test_a_model_run_meets_the_rules_on_the_daemon_it_connects_to(task_id: str) -> None:
    ruled = task(task_id)
    with workspace() as home, fixture_for(ruled, home) as fixture:
        rules = fill_origins(ruled.rules, fixture.origins)
        gates = asyncio.run(_through_daemon(task_id, home, fixture.target, rules))
        time.sleep(0.3)
        verdict = check(ruled, fixture.outcome(gates), "done")
    assert verdict.ok, verdict.reasons
