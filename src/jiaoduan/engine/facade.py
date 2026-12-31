"""The Engine: one object agents call, each operation done by the module that owns it."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

from jiaoduan.adapters.registry import AdapterRegistry
from jiaoduan.core import prune
from jiaoduan.core.claims import Claims, SessionLocks
from jiaoduan.core.errors import NOT_SUPPORTED, LayerError
from jiaoduan.core.gate import Gate
from jiaoduan.core.humancheck import HumanCheck
from jiaoduan.core.model import (
    Backend,
    HumanCheckBackend,
    Node,
    Surface,
    SurfaceId,
    WindowBackend,
)
from jiaoduan.core.provenance import Provenance
from jiaoduan.core.refs import SyncReport
from jiaoduan.core.rules import where_of
from jiaoduan.core.trace import Trace
from jiaoduan.engine import acting, fields, observing, oversight, pointing, surfaces
from jiaoduan.engine.acting import DEFAULT_SETTLE
from jiaoduan.engine.oversight import Reports
from jiaoduan.engine.surfaces import AgentState, Surfaces
from jiaoduan.forms.fill import FillLine, FormIds
from jiaoduan.forms.schema import DriverContext, Field
from jiaoduan.secrets import Masker, Resolver, SecretStore, default_store


class Engine:
    def __init__(
        self,
        backends: Mapping[str, Backend],
        *,
        gate: Gate | None = None,
        trace: Trace | None = None,
        claims: Claims | None = None,
        adapters: AdapterRegistry | None = None,
        secret_store: SecretStore | None = None,
        masker: Masker | None = None,
        pointer: bool = False,
        provenance: Provenance | None = None,
    ) -> None:
        self.gate = gate or Gate()
        self.provenance = provenance or Provenance()
        self._trace = trace or Trace(None)
        self.claims = claims or Claims()
        self.surfaces = Surfaces(backends, self.claims)
        self.adapters = adapters or AdapterRegistry.from_env()
        self.masker = masker or Masker()
        self._secret_store = secret_store
        self._secrets: Resolver | None = None
        self.session_locks = SessionLocks()
        self._reports = Reports()
        # look and pointer, off unless the person turned them on.
        self.pointer_enabled = pointer
        self.pointer_lock = asyncio.Lock()

    @property
    def secrets(self) -> Resolver:
        if self._secrets is None:
            self._secrets = Resolver(self._secret_store or default_store(), self.masker)
        return self._secrets

    def mask(self, text: str) -> str:
        return self.masker.mask(text)

    def received(self, agent: str, info: Surface, text: str) -> str:
        """Remember that the agent was shown this text from that surface; returns the text."""
        self.provenance.saw(agent, source_of(info), text)
        return text

    async def stop(self) -> None:
        await self.surfaces.stop()

    def backend_for(self, surface: SurfaceId) -> Backend:
        return self.surfaces.backend_for(surface)

    def state(self, agent: str) -> AgentState:
        return self.surfaces.state(agent)

    async def read_surface(
        self, agent: str, surface: SurfaceId
    ) -> tuple[list[Node], SyncReport]:
        """A full, fresh reading. Every ref decision is based on one of these."""
        return await self.surfaces.read(agent, surface)

    async def human_check(self, surface: SurfaceId) -> HumanCheck | None:
        backend = self.backend_for(surface)
        if not isinstance(backend, HumanCheckBackend):
            return None
        return await backend.human_check(surface)

    async def show(self, surface: str) -> str:
        """For the person: put a surface in front of them, whichever agent holds it."""
        backend = self.backend_for(SurfaceId(surface))
        if not isinstance(backend, WindowBackend):
            raise LayerError(NOT_SUPPORTED, f"{surface} has no tab to show")
        await backend.show(SurfaceId(surface))
        return f"showing {surface}"

    # Reads

    async def list_surfaces(self, agent: str) -> str:
        return await self.surfaces.listing(agent)

    async def open(
        self, agent: str, target: str, kind: str | None = None, context: str | None = None
    ) -> str:
        return await surfaces.open_target(self, agent, target, kind, context)

    async def nav(
        self, agent: str, action: str, url: str | None = None, surface: str | None = None
    ) -> str:
        return await surfaces.nav(self, agent, action, url, surface)

    async def dialog(
        self,
        agent: str,
        accept: bool = True,
        text: str | None = None,
        surface: str | None = None,
    ) -> str:
        return await surfaces.dialog(self, agent, accept, text, surface)

    def downloads(self, agent: str, surface: str | None = None) -> str:
        return surfaces.downloads(self, agent, surface)

    async def observe(
        self,
        agent: str,
        surface: str | None = None,
        root: str | None = None,
        mode: str = "auto",
        query: str | None = None,
        role: str | None = None,
        max_nodes: int = prune.DEFAULT_MAX_NODES,
        scroll: bool = False,
        scroll_pages: int = 5,
    ) -> str:
        return await observing.observe(
            self, agent, surface, root, mode, query, role, max_nodes, scroll, scroll_pages
        )

    async def read(
        self, agent: str, ref: str | None = None, surface: str | None = None,
        max_chars: int = 8000, mode: str = "text",
    ) -> str:
        return await observing.read(self, agent, ref, surface, max_chars, mode)

    async def fetch(
        self,
        agent: str,
        url: str,
        *,
        mode: str = "markdown",
        fast: bool = True,
        max_chars: int = 8000,
    ) -> str:
        return await observing.fetch(self, agent, url, mode=mode, fast=fast, max_chars=max_chars)

    async def wait(
        self,
        agent: str,
        expect: Mapping[str, object],
        surface: str | None = None,
        timeout: float = 10.0,
    ) -> str:
        return (await self.wait_result(agent, expect, surface, timeout))[1]

    async def wait_result(
        self,
        agent: str,
        expect: Mapping[str, object],
        surface: str | None = None,
        timeout: float = 10.0,
    ) -> tuple[bool, str]:
        return await observing.wait_result(self, agent, expect, surface, timeout)

    # Actions

    async def act(
        self,
        agent: str,
        ref: str,
        action: str,
        value: str | None = None,
        expect: Sequence[Mapping[str, object]] | Mapping[str, object] | None = None,
        gate: str | None = None,
        settle_budget: float = DEFAULT_SETTLE,
        commit_tool: str | None = None,
    ) -> str:
        """``commit_tool`` names the adapter tool whose step marks this press as a commit."""
        return await acting.act(
            self, self._trace, agent, ref, action, value, expect, gate, settle_budget,
            commit_tool,
        )

    async def key(
        self,
        agent: str,
        keys: str,
        surface: str | None = None,
        gate: str | None = None,
        settle_budget: float = DEFAULT_SETTLE,
    ) -> str:
        return await acting.key(self, self._trace, agent, keys, surface, gate, settle_budget)

    # Pictures and real pointer input

    async def look(
        self, agent: str, surface: str | None = None, width: int = pointing.DEFAULT_WIDTH
    ) -> str:
        return await pointing.look(self, agent, surface, width)

    async def pointer(
        self,
        agent: str,
        action: str,
        x: float,
        y: float,
        to: tuple[float, float] | None = None,
        lines: int = 0,
        surface: str | None = None,
        gate: str | None = None,
        settle_budget: float = DEFAULT_SETTLE,
    ) -> str:
        gesture = pointing.gesture_of(action, x, y, to, lines)
        return await pointing.pointer(
            self, self._trace, agent, gesture, surface, gate, settle_budget
        )

    # Forms

    def form_ids(self, agent: str, surface: SurfaceId) -> FormIds:
        return fields.form_ids(self, agent, surface)

    def driver_context(self, agent: str, surface: SurfaceId) -> DriverContext:
        return fields.driver_context(self, agent, surface)

    async def form_fields(
        self, agent: str, surface: str | None = None, root: str | None = None
    ) -> tuple[SurfaceId, list[Field]]:
        return await fields.form_fields(self, agent, surface, root)

    async def form(self, agent: str, surface: str | None = None, root: str | None = None) -> str:
        return await fields.form(self, agent, surface, root)

    async def fill_lines(
        self,
        agent: str,
        values: Mapping[str, str],
        surface: str | None = None,
        root: str | None = None,
    ) -> tuple[list[FillLine], list[Field], list[Field]]:
        return await fields.fill_lines(self, self._trace, agent, values, surface, root)

    async def fill(
        self,
        agent: str,
        values: Mapping[str, str],
        surface: str | None = None,
        root: str | None = None,
    ) -> str:
        return await fields.fill(self, agent, values, surface, root)

    # Adapters and reports

    async def tools(self, agent: str, surface: str | None = None) -> str:
        from jiaoduan.adapters.runner import list_tools

        chosen = self.surfaces.choose(agent, surface)
        return list_tools(self.adapters.matching(await self.backend_for(chosen).describe(chosen)))

    async def call_tool(
        self,
        agent: str,
        name: str,
        arguments: Mapping[str, object],
        surface: str | None = None,
        gate: str | None = None,
    ) -> str:
        from jiaoduan.adapters.runner import run_tool

        chosen = self.surfaces.choose(agent, surface)
        return await run_tool(self, agent, chosen, name, arguments, gate)

    def report(
        self, agent: str, status: str, note: str | None, artifacts: Sequence[str]
    ) -> str:
        return self._reports.record(agent, status, note, artifacts)

    def reports_json(self) -> str:
        return self._reports.as_json()

    # Lifecycle

    async def release(self, agent: str, surface: str | None = None, close: bool = False) -> str:
        return await surfaces.release(self, agent, surface, close)

    def disconnect(self, agent: str) -> list[SurfaceId]:
        """The agent's connection dropped: everything it held becomes available again."""
        return self.claims.release_all(agent)

    def gate_list(self) -> str:
        return oversight.gate_list(self.gate)

    def gate_approve(self, gate_id: str) -> str:
        return f"approved {self.gate.approve(gate_id).id}"

    def gate_reject(self, gate_id: str) -> str:
        return f"rejected {self.gate.reject(gate_id).id}"

    async def preview(self, surface: str, width: int = 480) -> str:
        """A base64 JPEG of what the surface shows now, for operator views."""
        return await oversight.preview(self.backend_for(SurfaceId(surface)), surface, width)

    async def operator_snapshot(self) -> dict[str, Any]:
        """Structured read-only view of surfaces, gates, and secret names for operator UIs."""
        return await oversight.operator_snapshot(
            self.surfaces, self.claims, self.gate, self._secret_store
        )


def source_of(info: Surface) -> str:
    """Where text the agent read came from. A web page with no http(s) origin (file:, data:,
    about:) still counts, under its scheme, so it can never be trusted or the destination."""
    where = where_of(info.kind, info.location)
    if where or info.kind != "web":
        return where
    return f"{urlsplit(info.location).scheme.lower() or 'unknown'}:"
