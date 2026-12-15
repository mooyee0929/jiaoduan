"""Where text came from: which sources an agent read, and whether its input copies them.

A page can carry instructions that talk an agent into carrying data somewhere else. Two signals
tell a commit apart from one the agent was steered into:

- ``read``: the agent has read a source that is neither trusted nor the commit's destination.
  This lasts for the whole session, so evicting text from the index never makes an agent clean.
- ``copied``: a run of ``WINDOW`` normalised characters in what the agent typed also appears in
  text it read from a source other than the destination. Only verbatim copies are caught;
  rewritten text is not.

Typed values stay in this object's memory until the surface commits or is released. They are
never logged, and ``repr`` shows counts only. Secret and TOTP placeholders are cut out before
anything is indexed, so a resolved secret can never match.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import OrderedDict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from jiaoduan.core.model import SurfaceId
from jiaoduan.core.render import one_line

WINDOW = 40

# Must match jiaoduan.secrets.resolve.PLACEHOLDER, which core may not import.
PLACEHOLDER = re.compile(r"\{\{(secret|totp):([A-Za-z0-9][A-Za-z0-9_.-]{0,63})\}\}")

_NOTE_ORIGINS = 5
_ORIGIN_CHARS = 80


def normalise(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(folded.split())


def _hash(window: str) -> bytes:
    return hashlib.blake2b(window.encode("utf-8"), digest_size=8).digest()


def _windows(normalised: str) -> Iterator[bytes]:
    for start in range(len(normalised) - WINDOW + 1):
        yield _hash(normalised[start : start + WINDOW])


def _origin_list(origins: Iterable[str], mark: frozenset[str] = frozenset()) -> str:
    shown: list[str] = []
    extra = 0
    for origin in origins:
        if len(shown) == _NOTE_ORIGINS:
            extra += 1
            continue
        label = one_line(origin, _ORIGIN_CHARS)
        shown.append(f"{label} (untrusted)" if origin in mark else label)
    text = ", ".join(shown)
    return f"{text} and {extra} more" if extra else text


@dataclass(frozen=True)
class Taint:
    read: tuple[str, ...]
    copied: tuple[str, ...]
    untrusted_copied: tuple[str, ...]

    @property
    def clean(self) -> bool:
        return not self.read and not self.untrusted_copied

    def notes(self) -> tuple[str, ...]:
        lines: list[str] = []
        if self.copied:
            marked = frozenset(self.untrusted_copied)
            lines.append("the input copies text from " + _origin_list(self.copied, marked))
        if self.read:
            lines.append("this agent has read untrusted sources: " + _origin_list(self.read))
        return tuple(lines)


@dataclass
class _Agent:
    seen: dict[str, None] = field(default_factory=dict)
    index: OrderedDict[str, set[bytes]] = field(default_factory=OrderedDict)
    windows: int = 0


class Provenance:
    def __init__(self, max_sources: int = 64, max_windows: int = 200_000) -> None:
        if max_sources < 1 or max_windows < 1:
            raise ValueError("max_sources and max_windows must be at least 1")
        self._max_sources = max_sources
        self._max_windows = max_windows
        self._agents: dict[str, _Agent] = {}
        self._pending: dict[tuple[str, SurfaceId], list[str]] = {}

    def __repr__(self) -> str:
        sources = sum(len(a.index) for a in self._agents.values())
        windows = sum(a.windows for a in self._agents.values())
        values = sum(len(v) for v in self._pending.values())
        return (
            f"Provenance(agents={len(self._agents)}, sources={sources}, windows={windows}, "
            f"pending_surfaces={len(self._pending)}, pending_values={values})"
        )

    def saw(self, agent: str, origin: str, text: str) -> None:
        if not origin:
            return
        state = self._agents.setdefault(agent, _Agent())
        state.seen.setdefault(origin, None)
        hashes = state.index.pop(origin, None)
        if hashes is None:
            hashes = set()
        state.index[origin] = hashes
        fresh = self._fresh(text, hashes)
        others = state.windows - len(hashes)
        while others + len(hashes) + len(fresh) > self._max_windows and len(state.index) > 1:
            others -= self._evict_oldest(state)
        hashes.update(fresh)
        state.windows = others + len(hashes)
        while len(state.index) > self._max_sources:
            self._evict_oldest(state)

    def _fresh(self, text: str, known: set[bytes]) -> list[bytes]:
        found: dict[bytes, None] = {}
        limit = self._max_windows - len(known)
        if limit <= 0:
            return []
        for digest in _windows(normalise(text)):
            if digest not in known:
                found[digest] = None
                if len(found) >= limit:
                    break
        return list(found)

    @staticmethod
    def _evict_oldest(state: _Agent) -> int:
        _, hashes = state.index.popitem(last=False)
        state.windows -= len(hashes)
        return len(hashes)

    def typed(self, agent: str, surface: SurfaceId, value: str) -> None:
        segments = [normalise(part) for part in PLACEHOLDER.split(value)[::3]]
        kept = [s for s in segments if len(s) >= WINDOW]
        if kept:
            self._pending.setdefault((agent, surface), []).extend(kept)

    def committed(self, agent: str, surface: SurfaceId) -> None:
        self._pending.pop((agent, surface), None)

    def released(self, agent: str, surface: SurfaceId) -> None:
        self._pending.pop((agent, surface), None)

    def forget(self, agent: str) -> None:
        self._agents.pop(agent, None)
        for key in [k for k in self._pending if k[0] == agent]:
            del self._pending[key]

    def taint(
        self, agent: str, surface: SurfaceId, where: str, trusted: frozenset[str]
    ) -> Taint:
        state = self._agents.get(agent)
        if state is None:
            return Taint((), (), ())
        safe = {t.casefold() for t in trusted}
        if where:
            safe.add(where.casefold())

        def untrusted(origin: str) -> bool:
            return origin.casefold() not in safe

        read = tuple(o for o in state.seen if untrusted(o))
        typed: set[bytes] = set()
        for segment in self._pending.get((agent, surface), ()):
            typed.update(_windows(segment))
        destination = where.casefold()
        copied = tuple(
            o for o in state.seen
            if o.casefold() != destination
            and o in state.index
            and not typed.isdisjoint(state.index[o])
        )
        return Taint(read, copied, tuple(o for o in copied if untrusted(o)))
