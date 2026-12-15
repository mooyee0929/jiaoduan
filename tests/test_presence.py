"""Choosing and wording the check that a person approved a commit."""

from __future__ import annotations

import asyncio
import sys

import pytest

from jiaoduan.core.errors import LayerError
from jiaoduan.daemon.presence import (
    REASON_LIMIT,
    TouchIDPresence,
    TrustOperatorRole,
    Unavailable,
    clean_reason,
    default_presence,
)


def test_none_must_be_chosen_to_trust_the_operator_role() -> None:
    assert isinstance(default_presence({"JIAODUAN_APPROVE": "none"}, "linux"), TrustOperatorRole)
    assert isinstance(default_presence({"JIAODUAN_APPROVE": "NONE"}, "darwin"), TrustOperatorRole)


def test_linux_without_a_choice_fails_closed_and_says_how_to_opt_out() -> None:
    check = default_presence({}, "linux")
    assert isinstance(check, Unavailable)
    with pytest.raises(LayerError) as refused:
        asyncio.run(check.confirm("approve Submit"))
    assert refused.value.code == "PERMISSION_DENIED"
    assert "JIAODUAN_APPROVE=none" in (refused.value.hint or "")


def test_an_unknown_choice_fails_closed() -> None:
    check = default_presence({"JIAODUAN_APPROVE": "faceid"}, "darwin")
    assert isinstance(check, Unavailable)
    assert "faceid" in check.why


@pytest.mark.skipif(sys.platform != "darwin", reason="LocalAuthentication is macOS only")
def test_macos_uses_the_system_authentication_sheet() -> None:
    pytest.importorskip("objc")
    assert isinstance(default_presence({}, "darwin"), TouchIDPresence)


def test_the_reason_is_one_short_line() -> None:
    page_text = "Pay\n\n now‮\t$500" + "x" * 400
    reason = clean_reason(page_text)
    assert "\n" not in reason and "‮" not in reason and "\t" not in reason
    assert reason.startswith("Pay now $500")
    assert len(reason) == REASON_LIMIT and reason.endswith("…")


class _Context:
    """Plays LAContext: answers the reply block as told, on another thread."""

    available = True
    succeed = True

    @classmethod
    def alloc(cls) -> _Context:
        return cls()

    def init(self) -> _Context:
        return self

    def canEvaluatePolicy_error_(self, policy: int, error: object) -> tuple[bool, None]:
        return (self.available, None)

    def evaluatePolicy_localizedReason_reply_(
        self, policy: int, reason: str, reply: object
    ) -> None:
        import threading

        class _Error:
            def localizedDescription(self) -> str:
                return "User canceled."

        error = None if self.succeed else _Error()
        threading.Timer(0.01, reply, args=(self.succeed, error)).start()  # type: ignore[arg-type]

    def invalidate(self) -> None:
        return None


def test_touch_id_passes_when_the_person_authenticates() -> None:
    asyncio.run(TouchIDPresence(_Context).confirm("approve Submit"))


def test_touch_id_refuses_when_the_person_cancels() -> None:
    class Cancelled(_Context):
        succeed = False

    with pytest.raises(LayerError) as refused:
        asyncio.run(TouchIDPresence(Cancelled).confirm("approve Submit"))
    assert refused.value.code == "COMMIT_DENIED" and "User canceled" in refused.value.message


def test_touch_id_refuses_when_no_sheet_can_be_shown() -> None:
    class Headless(_Context):
        available = False

    with pytest.raises(LayerError) as refused:
        asyncio.run(TouchIDPresence(Headless).confirm("approve Submit"))
    assert refused.value.code == "PERMISSION_DENIED"
