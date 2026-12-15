"""Acting on a ref or pressing keys: the commit gate, the action itself, and what it changed."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from jiaoduan.core import render
from jiaoduan.core.diff import Effect, diff
from jiaoduan.core.errors import INVALID_ARGS, NOT_ACTIONABLE, NOT_SUPPORTED, LayerError
from jiaoduan.core.expect import ExpectResult
from jiaoduan.core.gate import Policy, commit_reason
from jiaoduan.core.model import (
    Action,
    ActionKind,
    BrowserBackend,
    Delivery,
    Evidence,
    Node,
    Ref,
    Role,
    Settle,
    State,
    SurfaceId,
)
from jiaoduan.core.refs import RefEntry, SyncReport
from jiaoduan.core.trace import Trace, TraceRecord
from jiaoduan.engine import fields
from jiaoduan.engine.outcome import check_expects, evidence_for, failed_requests, replaced_view
from jiaoduan.secrets import has_placeholder

if TYPE_CHECKING:
    from jiaoduan.engine.facade import Engine

DEFAULT_SETTLE = 2.0
ARM_MS = 2500
_ACTIONS = {kind.value: kind for kind in ActionKind}
_ALIASES = {"click": ActionKind.PRESS}


async def act(
    engine: Engine,
    trace: Trace,
    agent: str,
    ref: str,
    action: str,
    value: str | None,
    expect: Sequence[Mapping[str, object]] | Mapping[str, object] | None,
    gate: str | None,
    settle_budget: float,
    force_commit: bool,
    on_surface: str | None = None,
) -> str:
    state = engine.state(agent)
    entry = state.refs.lookup(ref)
    surface = entry.surface
    if on_surface is not None and SurfaceId(on_surface) != surface:
        raise LayerError(
            INVALID_ARGS, f"{ref} is on {surface}, not {on_surface}",
            hint=f"observe {on_surface} for its refs",
        )
    engine.claims.acquire(agent, surface)
    state.current = surface
    kind = _action_kind(action)
    started = time.monotonic()
    try:
        async with engine.surfaces.lock(surface):
            text, delivery, evidence, url = await _act_locked(
                engine, agent, entry.ref, kind, value, expect, gate, settle_budget, force_commit
            )
    except LayerError as exc:
        trace.write(TraceRecord(
            agent=agent, surface=surface, op="act", ok=False, action=kind.value,
            locator=entry.locator, ms=int((time.monotonic() - started) * 1000),
            delivery=exc.delivery.value, code=exc.code,
            text_len=len(value) if value is not None else None,
        ))
        raise
    trace.write(TraceRecord(
        agent=agent, surface=surface, op="act", ok=True, action=kind.value,
        locator=entry.locator, ms=int((time.monotonic() - started) * 1000),
        delivery=delivery.value, evidence=evidence.label, url=url,
        text_len=len(value) if value is not None else None,
    ))
    return text


async def _act_locked(
    engine: Engine,
    agent: str,
    ref: Ref,
    kind: ActionKind,
    value: str | None,
    expect: Sequence[Mapping[str, object]] | Mapping[str, object] | None,
    gate_token: str | None,
    settle_budget: float,
    force_commit: bool = False,
) -> tuple[str, Delivery, Evidence, str]:
    state = engine.state(agent)
    before, first = await engine.read_surface(agent, state.refs.lookup(ref).surface)
    entry = state.refs.lookup(ref)
    surface = entry.surface
    backend = engine.backend_for(surface)
    target = next((n for n in before if n.ref == ref), None)
    if target is None:
        raise LayerError(NOT_ACTIONABLE, f"{ref} is not on the surface any more")
    warnings: list[str] = []
    if ref in first.rebound:
        warnings.append(f"{ref} was re-rendered; acted on the same role, name and scope")

    if kind is ActionKind.TOGGLE and _already(target, value):
        return await _noop(engine, surface, target, before, kind, expect)
    # Typing into a dropdown that takes no text does nothing; choosing is what was meant.
    # A combobox that takes text keeps `set` as typing, so it can be used to filter.
    chooses = target.role in {Role.COMBOBOX, Role.LISTBOX} and State.EDITABLE not in (
        target.states
    )
    if kind is ActionKind.SELECT or (kind is ActionKind.SET and chooses):
        return await fields.select(
            engine, agent, surface, target, before, value or "", expect, settle_budget
        )

    if kind is ActionKind.DIALOG:
        accept = not (value or "").strip().lower().startswith(("dismiss", "cancel", "false"))
        prompt_text: str | None = None
        if value and ":" in value:
            head, tail = value.split(":", 1)
            if head.strip().lower() in {"accept", "prompt"}:
                accept = True
                prompt_text = tail
        if isinstance(backend, BrowserBackend):
            dlg = await backend.respond_dialog(surface, accept, prompt_text)
            verdict = "accepted" if accept else "dismissed"
            return (
                f"dialog {dlg.kind} {verdict}: {render.quote(dlg.message, 120)}",
                Delivery.DELIVERED,
                Evidence.TREE,
                (await backend.describe(surface)).location,
            )
        raise LayerError(NOT_SUPPORTED, f"{surface} has no JS dialogs")

    await _check_commit(engine, agent, surface, entry, target, kind, gate_token, force_commit)
    info_before = await backend.describe(surface)
    resolved_value = value
    if (
        kind in {ActionKind.SET, ActionKind.APPEND}
        and resolved_value is not None
        and has_placeholder(resolved_value)
    ):
        resolved_value = engine.secrets.resolve(resolved_value, info_before.location)
    action_obj = _build_action(engine, agent, kind, resolved_value)
    mark = backend.begin(surface)
    delivery = await backend.perform(surface, entry.handle, action_obj)
    settle = await backend.settle(surface, mark, settle_budget)
    engine.surfaces.claim_opened(agent, settle)
    if settle.dialog is not None:
        sync = SyncReport()
        after = list(before)
        info = info_before
        effect = diff(before, after, sync, settle)
        expects: tuple[ExpectResult, ...] = ()
        evidence = Evidence.DELIVERED if hasattr(Evidence, "DELIVERED") else Evidence.NONE
        warnings += failed_requests(settle)
        text = render.action_text(
            kind.value, target, delivery, evidence, effect, expects, warnings, None
        )
        return engine.mask(text), delivery, evidence, info.location
    after, sync = await engine.read_surface(agent, surface)
    info = await backend.describe(surface)
    effect = diff(before, after, sync, settle)
    expects = check_expects(after, info, settle, ref, expect)
    evidence, more = evidence_for(kind, resolved_value, ref, after, expects)
    warnings += more
    warnings += failed_requests(settle)
    view = replaced_view(after) if effect.page_replaced else None
    text = render.action_text(
        kind.value, target, delivery, evidence, effect, expects, warnings, view
    )
    return engine.mask(text), delivery, evidence, info.location


async def _noop(
    engine: Engine,
    surface: SurfaceId,
    target: Node,
    before: list[Node],
    kind: ActionKind,
    expect: Sequence[Mapping[str, object]] | Mapping[str, object] | None,
) -> tuple[str, Delivery, Evidence, str]:
    backend = engine.backend_for(surface)
    info = await backend.describe(surface)
    settle = Settle(True, 0)
    effect = Effect(settle=settle, after=tuple(before))
    expects = check_expects(before, info, settle, target.ref, expect)
    text = render.action_text(
        kind.value, target, Delivery.NOT_DELIVERED, Evidence.TREE, effect, expects,
        ["already in that state; nothing was sent"],
    )
    return text, Delivery.NOT_DELIVERED, Evidence.TREE, info.location


async def _check_commit(
    engine: Engine,
    agent: str,
    surface: SurfaceId,
    entry: RefEntry,
    target: Node,
    kind: ActionKind,
    token: str | None,
    forced: bool = False,
) -> None:
    if kind not in {ActionKind.PRESS, ActionKind.DOUBLE}:
        return
    backend = engine.backend_for(surface)
    reason = "the adapter marks it as a commit" if forced else commit_reason(
        target, await backend.commit_facts(surface, entry.handle)
    )
    if reason is not None:
        engine.gate.require(
            agent=agent, surface=surface, ref=entry.ref, action=kind.value,
            what=f"{render.describe_node(target)} ({reason})", token=token,
        )
    await backend.arm_commit(surface, ARM_MS)


def _action_kind(action: str) -> ActionKind:
    kind = _ACTIONS.get(action) or _ALIASES.get(action)
    if kind is None:
        raise LayerError(INVALID_ARGS, f"unknown action {action!r}; one of {sorted(_ACTIONS)}")
    return kind


def _build_action(engine: Engine, agent: str, kind: ActionKind, value: str | None) -> Action:
    if kind is ActionKind.DRAG:
        if not value:
            raise LayerError(INVALID_ARGS, "drag needs value=<target_ref> or <dx,dy>")
        if "," in value and not value.lstrip().startswith(("e", "[", "@")):
            parts = [p.strip() for p in value.split(",", 1)]
            try:
                return Action(kind, offset=(float(parts[0]), float(parts[1])))
            except ValueError as exc:
                raise LayerError(INVALID_ARGS, f"invalid drag offset {value!r}") from exc
        target_entry = engine.state(agent).refs.lookup(value)
        return Action(kind, target_handle=target_entry.handle)
    return _action(kind, value)


def _action(kind: ActionKind, value: str | None) -> Action:
    if kind in {ActionKind.SET, ActionKind.APPEND, ActionKind.SELECT} and value is None:
        raise LayerError(INVALID_ARGS, f"{kind.value} needs value=")
    if kind is ActionKind.UPLOAD:
        if not value:
            raise LayerError(INVALID_ARGS, "upload needs value=<path>")
        return Action(kind, paths=tuple(value.split("\n")))
    if kind is ActionKind.SCROLL:
        direction = value or "down"
        if direction not in {"up", "down", "left", "right"}:
            raise LayerError(INVALID_ARGS, "scroll value is one of up, down, left, right")
        return Action(kind, direction=direction)
    if kind is ActionKind.TOGGLE:
        return Action(ActionKind.PRESS)
    return Action(kind, text=value)


def _already(target: Node, value: str | None) -> bool:
    wanted = (value or "on").lower() not in {"off", "false", "0"}
    current = bool({State.CHECKED, State.PRESSED} & target.states)
    return current == wanted


async def key(
    engine: Engine,
    trace: Trace,
    agent: str,
    keys: str,
    surface: str | None,
    gate: str | None,
    settle_budget: float,
) -> str:
    chosen = engine.surfaces.choose(agent, surface)
    backend = engine.backend_for(chosen)
    started = time.monotonic()
    async with engine.surfaces.lock(chosen):
        before, _ = await engine.read_surface(agent, chosen)
        context = await backend.key_context(chosen, keys)
        if context.implicit_submit:
            engine.gate.require(
                agent=agent, surface=chosen, ref=None, action=f"key:{keys}",
                what=f"{keys} would submit the form ({context.detail})", token=gate,
            )
        if context.implicit_submit or engine.gate.policy is Policy.ALLOW:
            await backend.arm_commit(chosen, ARM_MS)
        mark = backend.begin(chosen)
        delivery = await backend.key(chosen, keys)
        settle = await backend.settle(chosen, mark, settle_budget)
        engine.surfaces.claim_opened(agent, settle)
        if settle.dialog is not None:
            effect = diff(before, before, SyncReport(), settle)
            info = await backend.describe(chosen)
            return engine.mask(
                render.action_text(
                    f"key {keys}", None, delivery, Evidence.NONE, effect, (),
                    failed_requests(settle), None,
                )
            )
        after, sync = await engine.read_surface(agent, chosen)
        info = await backend.describe(chosen)
    effect = diff(before, after, sync, settle)
    view = replaced_view(after) if effect.page_replaced else None
    trace.write(TraceRecord(
        agent=agent, surface=chosen, op="key", ok=True, action=keys,
        ms=int((time.monotonic() - started) * 1000), delivery=delivery.value, url=info.location,
    ))
    return engine.mask(
        render.action_text(
            f"key {keys}", None, delivery, Evidence.NONE, effect, (),
            failed_requests(settle), view,
        )
    )
