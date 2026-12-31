"""Form fields: listing them, filling them, and choosing an option through a field's driver."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from jiaoduan.core import render
from jiaoduan.core.diff import diff
from jiaoduan.core.errors import AMBIGUOUS, NOT_FOUND, NOT_SUPPORTED, LayerError
from jiaoduan.core.model import Delivery, Evidence, Node, SurfaceId
from jiaoduan.core.trace import Trace, TraceRecord
from jiaoduan.engine.outcome import check_expects
from jiaoduan.forms.fill import FillLine, FormIds, render_fill, render_schema
from jiaoduan.forms.fill import fill as fill_form
from jiaoduan.forms.schema import DriverContext, Field, FieldKind, WriteStatus, collect
from jiaoduan.secrets import has_placeholder

if TYPE_CHECKING:
    from jiaoduan.engine.facade import Engine

_GOOD_WRITES = frozenset({WriteStatus.OK, WriteStatus.UNCHANGED})
_CHOICE_KINDS = frozenset({
    FieldKind.SELECT, FieldKind.COMBOBOX, FieldKind.LISTBOX, FieldKind.RADIO, FieldKind.BUTTONS,
})


def form_ids(engine: Engine, agent: str, surface: SurfaceId) -> FormIds:
    return engine.state(agent).forms.setdefault(surface, FormIds())


def driver_context(engine: Engine, agent: str, surface: SurfaceId) -> DriverContext:
    support = engine.backend_for(surface).form_support()
    if support is None:
        raise LayerError(NOT_SUPPORTED, f"{surface} has no form support")
    return DriverContext(engine, agent, surface, support)


async def form_fields(
    engine: Engine, agent: str, surface: str | None, root: str | None
) -> tuple[SurfaceId, list[Field]]:
    chosen = engine.surfaces.choose(agent, surface)
    async with engine.surfaces.lock(chosen):
        return chosen, await collect(engine.driver_context(agent, chosen), root)


async def form(engine: Engine, agent: str, surface: str | None, root: str | None) -> str:
    chosen, fields = await engine.form_fields(agent, surface, root)
    info = await engine.backend_for(chosen).describe(chosen)
    text = render_schema(chosen, info.title, fields)
    if (human := await engine.human_check(chosen)) is not None:
        text = f"{text}\n{human.line()}"
    return engine.received(agent, info, text)


async def fill_lines(
    engine: Engine,
    trace: Trace,
    agent: str,
    values: Mapping[str, str],
    surface: str | None,
    root: str | None,
) -> tuple[list[FillLine], list[Field], list[Field]]:
    chosen = engine.surfaces.choose(agent, surface)
    started = time.monotonic()
    async with engine.surfaces.lock(chosen):
        info = await engine.backend_for(chosen).describe(chosen)
        resolved_values = {
            k: (engine.secrets.resolve(v, info.location) if has_placeholder(v) else v)
            for k, v in values.items()
        }
        context = engine.driver_context(agent, chosen)
        for raw in values.values():
            engine.provenance.typed(agent, chosen, raw)
        result = await fill_form(context, resolved_values, root)
    elapsed = int((time.monotonic() - started) * 1000)
    for line in result[0]:
        outcome = line.outcome
        written = values.get(line.field_id) or values.get(line.label) or ""
        trace.write(TraceRecord(
            agent=agent, surface=chosen, op="fill", ok=outcome.status in _GOOD_WRITES,
            ms=elapsed, action=line.kind, locator=line.locator, text_len=len(written),
            evidence=outcome.evidence.label, code=outcome.status.value,
        ))
    return result


async def fill(
    engine: Engine,
    agent: str,
    values: Mapping[str, str],
    surface: str | None,
    root: str | None,
) -> str:
    return engine.mask(render_fill(*await engine.fill_lines(agent, values, surface, root)))


async def select(
    engine: Engine,
    agent: str,
    surface: SurfaceId,
    target: Node,
    before: list[Node],
    value: str,
    expect: Sequence[Mapping[str, object]] | Mapping[str, object] | None,
    settle_budget: float,
) -> tuple[str, Delivery, Evidence, str]:
    """Choosing an option is a widget's job: the same driver `fill` would use does it."""
    backend = engine.backend_for(surface)
    ctx = engine.driver_context(agent, surface)
    fields = await collect(ctx, None, with_values=False)
    field = next(
        (f for f in fields if f.handle == target.handle
         or any(m.handle == target.handle for m in f.members)),
        None,
    )
    if field is None or field.kind not in _CHOICE_KINDS:
        raise LayerError(
            NOT_SUPPORTED, f"{render.describe_node(target)} is not a field with options",
            hint="use set for text; for other menus press the control, then the option",
        )
    mark = backend.begin(surface)
    outcome = await field.driver.write(ctx, field, value)
    if outcome.status in {WriteStatus.AMBIGUOUS, WriteStatus.NOT_FOUND}:
        choices = " | ".join(outcome.candidates) or "none matched"
        raise LayerError(
            AMBIGUOUS if outcome.status is WriteStatus.AMBIGUOUS else NOT_FOUND,
            f"{value!r} is not one option of {render.describe_node(target)}: {choices}",
            delivery=Delivery.NOT_DELIVERED, hint="call form to see every option",
        )
    settle = await backend.settle(surface, mark, settle_budget)
    after, sync = await engine.read_surface(agent, surface)
    info = await backend.describe(surface)
    effect = diff(before, after, sync, settle)
    expects = check_expects(after, info, settle, target.ref, expect)
    good = outcome.status in _GOOD_WRITES
    warnings = [] if good else [
        f"{outcome.status.value}: shows {outcome.got!r}"
        + (f" ({outcome.note})" if outcome.note else "")
    ]
    if outcome.status is WriteStatus.UNCHANGED:
        warnings.append("already chosen; nothing was sent")
    delivery = (
        Delivery.NOT_DELIVERED if outcome.status is WriteStatus.UNCHANGED
        else Delivery.DELIVERED
    )
    evidence = outcome.evidence if good else Evidence.NONE
    if any(not e.ok for e in expects):
        evidence = Evidence.NONE
    text = render.action_text(
        "select", target, delivery, evidence, effect, expects, warnings
    )
    return engine.received(agent, info, text), delivery, evidence, info.location
