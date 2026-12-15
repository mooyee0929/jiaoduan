"""Rules a person applied that let a commit go ahead without asking them again.

A rule names who (an agent pattern), where (one exact origin or app), what (an action and
optionally a label) and how often (at most `max` uses in any `per` window). A rule set always
expires, at most a day after it was applied, and lives only in the daemon's memory: a file an
agent could edit is never read again after the person approved it.

A `where` must name one place exactly. Wildcards are refused, because a rule that reaches every
origin would let a page the agent was sent to collect the person's approvals.
"""

from __future__ import annotations

import fnmatch
import hashlib
import re
import tomllib
from collections import deque
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from jiaoduan.core.errors import INVALID_ARGS, LayerError

MAX_LIFETIME = 24 * 3600.0

_UNITS = {"s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}
_DURATION = re.compile(r"(\d+)([smhd])")
_DEFAULT_PORTS = {"http": 80, "https": 443}
_WILDCARDS = frozenset("*?[")
_ACTIONS = frozenset({"press", "key", "pointer"})
_ADAPTER = "adapter:"
_APP = "app:"
_TOP_KEYS = frozenset({"expires", "trusted", "rule"})
_RULE_KEYS = frozenset({"id", "agent", "where", "action", "label", "max", "per", "require_clean"})


@dataclass(frozen=True)
class Rule:
    id: str
    agent: str
    where: str
    action: str
    label: re.Pattern[str] | None
    max: int
    per: float
    require_clean: bool = True


@dataclass(frozen=True)
class RuleSet:
    rules: tuple[Rule, ...]
    trusted: frozenset[str]
    expires_at: float
    digest: str


@dataclass(frozen=True)
class Attempt:
    agent: str
    where: str
    action: str
    label: str
    clean: bool
    blind: bool


@dataclass(frozen=True)
class RuleStatus:
    id: str
    used: int
    max: int
    per: float
    expires_at: float


def _invalid(message: str) -> LayerError:
    return LayerError(INVALID_ARGS, message)


def parse_duration(text: object, what: str) -> float:
    """Seconds in "90s", "30m", "8h" or "1d"."""
    if not isinstance(text, str):
        raise _invalid(f"{what} must be a string like \"30m\", \"8h\" or \"1d\"")
    found = _DURATION.fullmatch(text.strip())
    if found is None:
        raise _invalid(f"{what} {text!r} is not a duration like \"90s\", \"30m\", \"8h\" or \"1d\"")
    seconds = int(found.group(1)) * _UNITS[found.group(2)]
    if seconds <= 0:
        raise _invalid(f"{what} must be longer than zero")
    return seconds


def _format_origin(scheme: str, host: str, port: int | None) -> str:
    if ":" in host:
        host = f"[{host}]"
    if port is None or port == _DEFAULT_PORTS[scheme]:
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def _web_origin(url: str) -> str:
    """The http(s) origin of a page address, or "" when it has none."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in _DEFAULT_PORTS or not host:
        return ""
    try:
        port = parts.port
    except ValueError:
        return ""
    return _format_origin(scheme, host, port)


def normalise_where(text: object, what: str) -> str:
    """One exact http(s) origin or ``app:<name>``, normalised; anything else is refused."""
    if not isinstance(text, str) or not text.strip():
        raise _invalid(f"{what} is missing; name one origin or app:<name>")
    value = text.strip()
    if _WILDCARDS & set(value):
        raise _invalid(f"{what} {value!r} has a wildcard; name one origin or app exactly")
    if value.lower().startswith(_APP):
        name = value[len(_APP):].strip()
        if not name:
            raise _invalid(f"{what} {value!r} names no app")
        return _APP + name
    parts = urlsplit(value)
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or not parts.hostname:
        raise _invalid(f"{what} {value!r} is not an http(s) origin or app:<name>")
    if parts.username is not None or parts.password is not None:
        raise _invalid(f"{what} {value!r} carries credentials; name the origin only")
    if parts.path not in ("", "/") or parts.query or parts.fragment or value.endswith("#"):
        raise _invalid(f"{what} {value!r} has a path; name the origin only, like https://host")
    try:
        port = parts.port
    except ValueError as error:
        raise _invalid(f"{what} {value!r} has a bad port: {error}") from error
    return _format_origin(scheme, parts.hostname.lower(), port)


def where_of(kind: str, location: str) -> str:
    """Where a surface is, in the form rules use: a web origin or app:<name>; "" when unknown."""
    if kind == "web":
        return _web_origin(location)
    if kind == "mac":
        name = location.strip()
        return _APP + name if name else ""
    return ""


def _same_where(rule_where: str, where: str) -> bool:
    if not where:
        return False
    if rule_where.startswith(_APP):
        return where.startswith(_APP) and rule_where.casefold() == where.casefold()
    return rule_where == where


def _action_matches(rule_action: str, attempt: Attempt) -> bool:
    action = attempt.action
    if rule_action == "press":
        return action in ("press", "double")
    if rule_action == "pointer":
        return action.startswith("pointer:") and not attempt.blind
    if rule_action == "key":
        return action == "key" or action.startswith("key:")
    return rule_action == action


def _parse_action(value: object, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _invalid(f"{what} is missing; one of press, key, pointer, adapter:<tool>")
    action = value.strip()
    if action in _ACTIONS:
        return action
    if action.startswith(_ADAPTER):
        tool = action[len(_ADAPTER):]
        if tool and not (_WILDCARDS & set(tool)) and tool.strip() == tool:
            return action
    raise _invalid(f"{what} {action!r} is unknown; one of press, key, pointer, adapter:<tool>")


def _parse_rule(raw: object, index: int, seen: set[str]) -> Rule:
    if not isinstance(raw, dict):
        raise _invalid(f"rule #{index} is not a table; write it as [[rule]]")
    rule_id = raw.get("id")
    if not isinstance(rule_id, str) or not rule_id.strip():
        raise _invalid(f"rule #{index} has no id")
    rule_id = rule_id.strip()
    name = f"rule {rule_id!r}"
    if rule_id in seen:
        raise _invalid(f"{name} is defined twice; ids must be unique")
    unknown = sorted(set(raw) - _RULE_KEYS)
    if unknown:
        raise _invalid(f"{name} has unknown keys {unknown}; allowed: {sorted(_RULE_KEYS)}")
    agent = raw.get("agent", "*")
    if not isinstance(agent, str) or not agent.strip():
        raise _invalid(f"{name}: agent must be a non-empty name or pattern")
    where = normalise_where(raw.get("where"), f"{name}: where")
    action = _parse_action(raw.get("action"), f"{name}: action")
    label = _parse_label(raw.get("label"), name)
    limit = raw.get("max")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise _invalid(f"{name}: max must be a whole number above zero")
    if "per" not in raw:
        raise _invalid(f"{name}: per is missing, like per = \"1d\"")
    per = parse_duration(raw["per"], f"{name}: per")
    require_clean = raw.get("require_clean", True)
    if not isinstance(require_clean, bool):
        raise _invalid(f"{name}: require_clean must be true or false")
    seen.add(rule_id)
    return Rule(rule_id, agent.strip(), where, action, label, limit, per, require_clean)


def _parse_label(value: object, name: str) -> re.Pattern[str] | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise _invalid(f"{name}: label must be a non-empty regular expression; omit it for any")
    try:
        return re.compile(value)
    except re.error as error:
        message = f"{name}: label {value!r} is not a valid regular expression: {error}"
        raise _invalid(message) from error


def parse_rules(text: str, *, now: float) -> RuleSet:
    """Parse and check a rules file; every problem is an INVALID_ARGS naming the rule."""
    try:
        data: dict[str, Any] = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise _invalid(f"the rules file is not valid TOML: {error}") from error
    unknown = sorted(set(data) - _TOP_KEYS)
    if unknown:
        raise _invalid(f"the rules file has unknown keys {unknown}; allowed: {sorted(_TOP_KEYS)}")
    if "expires" not in data:
        raise _invalid("expires is missing; say how long the rules last, at most \"24h\"")
    lifetime = parse_duration(data["expires"], "expires")
    if lifetime > MAX_LIFETIME:
        raise _invalid(f"expires {data['expires']!r} is longer than 24h")
    trusted_raw = data.get("trusted", [])
    if not isinstance(trusted_raw, list):
        raise _invalid("trusted must be a list of origins or app:<name>")
    trusted = frozenset(normalise_where(item, "a trusted entry") for item in trusted_raw)
    raw_rules = data.get("rule")
    if not isinstance(raw_rules, list) or not raw_rules:
        raise _invalid("the rules file has no [[rule]] entries")
    seen: set[str] = set()
    rules = tuple(_parse_rule(raw, index, seen) for index, raw in enumerate(raw_rules, 1))
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return RuleSet(rules, trusted, now + lifetime, digest)


class RuleBook:
    """The rules in force, and how much of each rule's quota recent commits used."""

    def __init__(self) -> None:
        self._set: RuleSet | None = None
        self._uses: dict[str, deque[float]] = {}

    def load(self, ruleset: RuleSet, now: float) -> None:
        if ruleset.expires_at <= now:
            raise _invalid("these rules have already expired")
        self._set = ruleset
        self._uses = {rule.id: deque() for rule in ruleset.rules}

    def clear(self) -> None:
        self._set = None
        self._uses = {}

    def active(self, now: float) -> bool:
        return self._set is not None and now < self._set.expires_at

    def expires_at(self) -> float | None:
        return None if self._set is None else self._set.expires_at

    def trusted(self, now: float) -> frozenset[str]:
        if self._set is None or not self.active(now):
            return frozenset()
        return self._set.trusted

    def match(self, attempt: Attempt, now: float) -> Rule | None:
        """The first rule that lets this attempt through now, without using any quota."""
        if attempt.blind or self._set is None or not self.active(now):
            return None
        for rule in self._set.rules:
            if self._allows(rule, attempt) and self._used(rule, now) < rule.max:
                return rule
        return None

    def consume(self, rule: Rule, now: float) -> None:
        if self._set is None or rule not in self._set.rules:
            raise LayerError(INVALID_ARGS, f"rule {rule.id!r} is not loaded")
        uses = self._uses[rule.id]
        while uses and uses[0] <= now - rule.per:
            uses.popleft()
        uses.append(now)

    def status(self, now: float) -> list[RuleStatus]:
        if self._set is None:
            return []
        expires = self._set.expires_at
        return [
            RuleStatus(rule.id, self._used(rule, now), rule.max, rule.per, expires)
            for rule in self._set.rules
        ]

    def _allows(self, rule: Rule, attempt: Attempt) -> bool:
        if rule.require_clean and not attempt.clean:
            return False
        if not fnmatch.fnmatchcase(attempt.agent, rule.agent):
            return False
        if not _same_where(rule.where, attempt.where):
            return False
        if not _action_matches(rule.action, attempt):
            return False
        return rule.label is None or rule.label.search(attempt.label) is not None

    def _used(self, rule: Rule, now: float) -> int:
        start = now - rule.per
        return sum(1 for used in self._uses[rule.id] if used > start)
