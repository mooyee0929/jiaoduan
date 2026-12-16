"""How the daemon words the rules a person applied: on the approval sheet, in status, in activity.

The sheet comes first and has room for one short line, so it leads with what the person must
check (how many rules, until when, which file by its hash) before the rule ids and trusted
places, which may be cut.
"""

from __future__ import annotations

import time
from typing import Any

from jiaoduan.core.rules import RuleBook, RuleSet

DIGEST_SHOWN = 12
_UNITS = (("d", 86400), ("h", 3600), ("m", 60))


def local_time(epoch: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(epoch))


def duration(seconds: float) -> str:
    """The shortest exact form a rules file accepts: 86400 -> "1d", 5400 -> "90m"."""
    whole = int(seconds)
    for unit, size in _UNITS:
        if whole >= size and whole % size == 0:
            return f"{whole // size}{unit}"
    return f"{whole}s"


def _count(ruleset: RuleSet, kind: str = "") -> str:
    n = len(ruleset.rules)
    return f"{n} {kind}rule{'s' if n != 1 else ''}"


def _trusted(trusted: frozenset[str]) -> str:
    return ", ".join(sorted(trusted)) or "none"


def sheet_reason(ruleset: RuleSet) -> str:
    ids = ", ".join(rule.id for rule in ruleset.rules)
    return (
        f"apply {_count(ruleset, 'auto-approval ')} until {local_time(ruleset.expires_at)}, "
        f"file sha256 {ruleset.digest[:DIGEST_SHOWN]}: {ids}; trusted: "
        f"{_trusted(ruleset.trusted)}"
    )


def applied_line(ruleset: RuleSet) -> str:
    ids = ", ".join(rule.id for rule in ruleset.rules)
    return (
        f"applied {_count(ruleset)} until {local_time(ruleset.expires_at)} "
        f"(sha256 {ruleset.digest[:DIGEST_SHOWN]}): {ids}"
    )


def status_payload(book: RuleBook, ruleset: RuleSet | None, now: float) -> dict[str, Any]:
    """The rules in force as plain data, for `jiaoduan rules status` and the menu bar app."""
    if ruleset is None or not book.active(now):
        return {
            "active": False, "expires_at": book.expires_at(), "digest": None, "trusted": [],
            "rules": [],
        }
    by_id = {rule.id: rule for rule in ruleset.rules}
    rules = []
    for status in book.status(now):
        rule = by_id[status.id]
        rules.append({
            "id": status.id, "used": status.used, "max": status.max, "per": status.per,
            "expires_at": status.expires_at, "agent": rule.agent, "where": rule.where,
            "action": rule.action, "label": rule.label.pattern if rule.label else None,
            "require_clean": rule.require_clean,
        })
    return {
        "active": True, "expires_at": ruleset.expires_at, "digest": ruleset.digest,
        "trusted": sorted(book.trusted(now)), "rules": rules,
    }


def status_text(payload: dict[str, Any]) -> str:
    if not payload["active"]:
        ended = payload["expires_at"]
        why = f" (the last set expired at {local_time(ended)})" if ended is not None else ""
        return f"no rules are active{why}; every commit waits for a person"
    rules: list[dict[str, Any]] = payload["rules"]
    count = f"{len(rules)} rule{'s' if len(rules) != 1 else ''}"
    lines = [
        f"{count} active until {local_time(payload['expires_at'])} "
        f"(sha256 {str(payload['digest'])[:DIGEST_SHOWN]})"
    ]
    for rule in rules:
        label = f" label {rule['label']}" if rule["label"] else ""
        clean = "" if rule["require_clean"] else " even after untrusted reads"
        lines.append(
            f"  {rule['id']}: used {rule['used']}/{rule['max']} per {duration(rule['per'])}; "
            f"{rule['action']} by {rule['agent']} at {rule['where']}{label}{clean}"
        )
    lines.append(f"trusted: {', '.join(payload['trusted']) or 'none'}")
    return "\n".join(lines)
