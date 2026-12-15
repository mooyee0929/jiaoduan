"""What the people overseeing agents see: their reports, pending gates, previews, a snapshot."""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from jiaoduan.core.claims import Claims
from jiaoduan.core.errors import INVALID_ARGS, NOT_SUPPORTED, LayerError
from jiaoduan.core.gate import Gate
from jiaoduan.core.model import Backend, SurfaceId
from jiaoduan.engine.surfaces import Surfaces
from jiaoduan.secrets import SecretStore, default_store


@dataclass(frozen=True)
class Report:
    agent: str
    status: str
    note: str
    artifacts: tuple[str, ...]
    at: float


class Reports:
    """What each agent said about how its work ended, in the order they said it."""

    def __init__(self) -> None:
        self._reports: list[Report] = []

    def record(
        self, agent: str, status: str, note: str | None, artifacts: Sequence[str]
    ) -> str:
        if status not in {"done", "partial", "blocked"}:
            raise LayerError(INVALID_ARGS, "status is done, partial or blocked")
        self._reports.append(Report(agent, status, note or "", tuple(artifacts), time.time()))
        return f"recorded: {status}"

    def as_json(self) -> str:
        return json.dumps([
            {"agent": r.agent, "status": r.status, "note": r.note,
             "artifacts": list(r.artifacts), "at": r.at}
            for r in self._reports
        ])


@runtime_checkable
class Previewable(Protocol):
    """A backend that can show a person what a surface looks like."""

    async def preview(self, surface: SurfaceId, width: int) -> str: ...


def gate_list(gate: Gate) -> str:
    lines = [
        f"{r.id} {r.agent} {r.surface} {r.what}" + "".join(f"; {n}" for n in r.notes)
        for r in gate.pending()
    ]
    return "\n".join(lines) or "no pending gates"


async def preview(backend: Backend, surface: str, width: int) -> str:
    if not isinstance(backend, Previewable):
        raise LayerError(NOT_SUPPORTED, f"no preview for {surface}: only browser tabs have one")
    return await backend.preview(SurfaceId(surface), max(64, min(width, 1600)))


async def operator_snapshot(
    surfaces: Surfaces, claims: Claims, gate: Gate, secret_store: SecretStore | None
) -> dict[str, Any]:
    found: list[dict[str, Any]] = []
    for key, backend in surfaces.running():
        for surface in await backend.surfaces():
            found.append(
                {
                    "id": str(surface.id),
                    "kind": key,
                    "title": surface.title,
                    "location": surface.location,
                    "owner": claims.owner(surface.id),
                }
            )
    web = surfaces.configured("web")
    gates = [
        {
            "id": r.id,
            "agent": r.agent,
            "surface": str(r.surface),
            "ref": str(r.ref) if r.ref is not None else None,
            "action": r.action,
            "what": r.what,
            "notes": list(r.notes),
            "created": r.created,
        }
        for r in gate.pending()
    ]
    secrets: list[dict[str, Any]] = []
    try:
        store = secret_store or default_store()
        secrets = [
            {"name": name, "kind": kind, "origins": list(origins)}
            for name, kind, origins in store.listing()
        ]
    except LayerError:
        pass
    return {
        "surfaces": found, "gates": gates, "secrets": secrets,
        "browser_visible": getattr(web, "visible", False) is True,
    }
