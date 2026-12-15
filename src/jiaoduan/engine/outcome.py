"""Judging what an action did: expectations, evidence, failed requests, a replaced page."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from jiaoduan.core import prune, render
from jiaoduan.core.errors import INVALID_ARGS, LayerError
from jiaoduan.core.expect import ExpectResult, Scene, check
from jiaoduan.core.model import ActionKind, Evidence, Node, Ref, Settle, State, Surface


def check_expects(
    nodes: Sequence[Node],
    info: Surface,
    settle: Settle,
    ref: Ref | None,
    expect: Sequence[Mapping[str, object]] | Mapping[str, object] | None,
) -> tuple[ExpectResult, ...]:
    if expect is None:
        return ()
    specs = [expect] if isinstance(expect, Mapping) else list(expect)
    scene = Scene(nodes, info.location, settle, ref)
    return tuple(check(scene, spec) for spec in specs)


def evidence_for(
    kind: ActionKind,
    value: str | None,
    ref: Ref,
    after: Sequence[Node],
    expects: Sequence[ExpectResult],
) -> tuple[Evidence, list[str]]:
    best = Evidence.NONE
    warnings: list[str] = []
    if expects:
        best = (
            max(r.evidence for r in expects) if all(r.ok for r in expects) else Evidence.NONE
        )
    target = next((n for n in after if n.ref == ref), None)
    if kind in {ActionKind.SET, ActionKind.APPEND} and target is not None:
        wanted = " ".join((value or "").split())
        reads = " ".join((target.value or "").split())
        matches = reads == wanted if kind is ActionKind.SET else reads.endswith(wanted)
        if matches:
            best = max(best, Evidence.TREE)
        elif State.SECURE not in target.states:
            warnings.append(f'field reads "{reads[:80]}"; wanted "{wanted[:80]}"')
    if kind is ActionKind.TOGGLE and target is not None:
        best = max(best, Evidence.TREE)
    return best, warnings


def replaced_view(nodes: Sequence[Node]) -> str:
    shown, _, _ = prune.select(nodes, prune.Mode.AUTO)
    return render.nodes_text(shown)


def failed_requests(settle: Settle) -> list[str]:
    """Said in words: a page often shows "Saved" before the request behind it has failed."""
    failed = [
        r for r in settle.requests
        if (r.status is not None and r.status >= 400) or r.error
    ]
    if not failed:
        return []
    parts: list[str] = []
    for r in failed:
        label = f"{r.method} {r.path} {r.status if r.status is not None else r.error}"
        if r.body:
            label += f" ({r.body[:100]})"
        parts.append(label)
    listed = ", ".join(parts)
    return [f"the app's request failed ({listed}); what the page shows may not have been kept"]


def jsonable_expect(value: Any) -> Sequence[Mapping[str, object]] | Mapping[str, object] | None:
    """Validate an ``expect`` argument that crossed a process boundary as JSON."""
    if value is None or isinstance(value, Mapping):
        return value
    if isinstance(value, list) and all(isinstance(item, Mapping) for item in value):
        return value
    raise LayerError(INVALID_ARGS, "expect is an object or a list of objects")
