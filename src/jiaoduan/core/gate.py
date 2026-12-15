"""The commit gate: irreversible actions wait for a person.

Approval comes from a person, never from the model: whoever asks (``jiaoduan gate approve``,
the menu bar app, or an agent's ``request_approval``), the daemon shows the person a Touch ID
or password sheet naming the action, and only their answer counts (see presence.py). If an
agent could approve its own request, text on a page could talk it into doing so.

A person may also apply rules ahead of time (see rules.py): a commit that one of them covers is
recorded as approved by that rule instead of waiting. Policy still comes first, so ``deny``
refuses everything whatever the rules say.

This is defence in depth, not a guarantee: a custom button that calls an API directly and has
an innocent name will not be recognised.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from jiaoduan.core.errors import COMMIT_DENIED, COMMIT_GATED, NOT_FOUND, LayerError
from jiaoduan.core.model import CommitFacts, Node, Ref, Role, SurfaceId
from jiaoduan.core.rules import Attempt, RuleBook

if TYPE_CHECKING:
    from jiaoduan.core.provenance import Taint

POLICY_ENV = "JIAODUAN_COMMIT"

_LATIN_COMMIT = re.compile(
    r"\b(submit|send|pay|purchase|buy|place order|checkout|check out|delete|remove|publish"
    r"|transfer|withdraw|apply(?! filter)|confirm|authori[sz]e|e-?sign|sign here)\b",
    re.IGNORECASE,
)
_CJK_COMMIT = (
    "送出", "提交", "寄出", "發送", "付款", "購買", "下單", "結帳", "刪除", "移除", "申請", "確認",
    "发送", "删除",
)
_STEP = re.compile(r"\b(next|continue|back|previous|search|filter|close|cancel)\b", re.IGNORECASE)
_CJK_STEP = ("下一步", "上一步", "繼續", "搜尋", "取消", "關閉")
_PRESSABLE = frozenset({Role.BUTTON, Role.LINK, Role.MENUITEM, Role.TEXT, Role.OTHER, Role.GROUP})


class Policy(StrEnum):
    DENY = "deny"
    ASK = "ask"
    ALLOW = "allow"


class GateStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    USED = "used"
    AUTO = "auto"


@dataclass
class GateRequest:
    id: str
    agent: str
    surface: SurfaceId
    ref: Ref | None
    action: str
    what: str
    status: GateStatus
    created: float
    rule: str | None = None
    notes: tuple[str, ...] = ()


def commit_reason(node: Node, facts: CommitFacts) -> str | None:
    """Why pressing this element commits something, or None when it does not."""
    if node.role not in _PRESSABLE or facts.search_form:
        return None
    name = node.name
    if _LATIN_COMMIT.search(name) or any(word in name for word in _CJK_COMMIT):
        return "its label names a commit"
    if _STEP.search(name) or any(word in name for word in _CJK_STEP):
        return None
    return "it submits a form" if facts.submit_button else None


class Gate:
    def __init__(
        self,
        policy: Policy | None = None,
        rules: RuleBook | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.policy = policy or Policy(os.environ.get(POLICY_ENV, Policy.ASK.value))
        self.rules = rules if rules is not None else RuleBook()
        self.on_auto: Callable[[GateRequest], None] | None = None
        self._clock = clock
        self._requests: dict[str, GateRequest] = {}
        self._next = 1

    def trusted(self) -> frozenset[str]:
        return self.rules.trusted(self._clock())

    def require(
        self,
        *,
        agent: str,
        surface: SurfaceId,
        ref: Ref | None,
        action: str,
        what: str,
        token: str | None,
        where: str = "",
        label: str = "",
        taint: Taint | None = None,
        blind: bool = False,
    ) -> None:
        """Return only when this commit may go ahead.

        Consumes an approved token, or one use of a rule the person applied. An unknown
        ``taint`` counts as unclean, and ``blind`` (nothing known about what the pointer
        lands on) never matches a rule.
        """
        if self.policy is Policy.ALLOW:
            return
        if self.policy is Policy.DENY:
            raise LayerError(COMMIT_DENIED, f"commits are denied by policy: {what}")
        if token is not None and self._consume(token, agent, surface, ref, action):
            return
        now = self._clock()
        notes = taint.notes() if taint is not None else ()
        clean = taint is not None and taint.clean
        attempt = Attempt(agent, where, action, label, clean, blind)
        rule = self.rules.match(attempt, now)
        if rule is not None:
            self.rules.consume(rule, now)
            auto = self._add(
                agent, surface, ref, action, what, GateStatus.AUTO, now, rule=rule.id, notes=notes
            )
            if self.on_auto is not None:
                self.on_auto(auto)
            return
        request = self._file(agent, surface, ref, action, what, now)
        request.notes = notes
        message = f"gate={request.id} waits for a person: {what}"
        if notes:
            message = f"{message}; " + "; ".join(notes)
        raise LayerError(
            COMMIT_GATED,
            message,
            hint=(
                f"tell the person what this does, then call request_approval(gate="
                f"{request.id}) to show them a Touch ID sheet (or they run `jiaoduan gate "
                f"approve {request.id}`); then repeat this call with gate={request.id}"
            ),
        )

    def pending(self) -> list[GateRequest]:
        return [r for r in self._requests.values() if r.status is GateStatus.PENDING]

    def requests(self) -> list[GateRequest]:
        """Every request so far in the order filed, including those a rule approved."""
        return list(self._requests.values())

    def pending_request(self, gate_id: str) -> GateRequest:
        request = self._requests.get(gate_id)
        if request is None or request.status is not GateStatus.PENDING:
            raise LayerError(NOT_FOUND, f"no pending gate named {gate_id}")
        return request

    def approve(self, gate_id: str) -> GateRequest:
        return self._decide(gate_id, GateStatus.APPROVED)

    def reject(self, gate_id: str) -> GateRequest:
        return self._decide(gate_id, GateStatus.REJECTED)

    def _decide(self, gate_id: str, status: GateStatus) -> GateRequest:
        request = self._requests.get(gate_id)
        if request is None or request.status is not GateStatus.PENDING:
            raise LayerError(NOT_FOUND, f"no pending gate named {gate_id}")
        request.status = status
        return request

    def _file(
        self,
        agent: str,
        surface: SurfaceId,
        ref: Ref | None,
        action: str,
        what: str,
        now: float,
    ) -> GateRequest:
        for existing in self._requests.values():
            same = (existing.agent, existing.surface, existing.ref, existing.action)
            if existing.status is GateStatus.PENDING and same == (agent, surface, ref, action):
                return existing
        return self._add(agent, surface, ref, action, what, GateStatus.PENDING, now)

    def _add(
        self,
        agent: str,
        surface: SurfaceId,
        ref: Ref | None,
        action: str,
        what: str,
        status: GateStatus,
        now: float,
        *,
        rule: str | None = None,
        notes: tuple[str, ...] = (),
    ) -> GateRequest:
        gate_id = f"g{self._next}"
        self._next += 1
        request = GateRequest(
            gate_id, agent, surface, ref, action, what, status, now, rule=rule, notes=notes
        )
        self._requests[gate_id] = request
        return request

    def _consume(
        self, token: str, agent: str, surface: SurfaceId, ref: Ref | None, action: str
    ) -> bool:
        request = self._requests.get(token)
        if request is None or request.status is not GateStatus.APPROVED:
            return False
        if (request.agent, request.surface, request.ref, request.action) != (
            agent, surface, ref, action
        ):
            return False
        request.status = GateStatus.USED
        return True
