"""Decide when a page has finished reacting to an action."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from jiaoduan.core.model import DialogInfo, DownloadRecord, Mark, RequestRecord, Settle, Surface

JsonObject = dict[str, Any]

QUIET_SECONDS = 0.15
POLL_SECONDS = 0.02
_IGNORED_TYPES = frozenset({"WebSocket", "EventSource", "Media", "Ping"})
_REPORTED_TYPES = frozenset({"XHR", "Fetch", "Document"})
_MAX_REMEMBERED = 200
_MAX_ERRORS = 50


@dataclass
class _Request:
    sequence: int
    method: str
    path: str
    resource: str
    status: int | None = None
    finished: bool = False
    error: str = ""
    body: str = ""


def path_of(url: str) -> str:
    """The URL's path only: queries and fragments often carry tokens."""
    parts = urlsplit(url)
    return parts.path or "/"


class SettleTracker:
    """Counts activity on one page. Fed by CDP events, read by ``wait``."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._sequence = 0
        self._last_activity = clock()
        self._requests: dict[str, _Request] = {}
        self._loading = False
        self._navigations: list[tuple[int, str]] = []
        self._notes: list[tuple[int, str]] = []
        self._opened: list[tuple[int, Surface]] = []
        self._downloads: dict[str, tuple[int, DownloadRecord]] = {}
        self._errors: list[tuple[int, str]] = []
        self.pending_dialog: DialogInfo | None = None
        self.main_frame_id: str | None = None
        self.dom_generation: int = 0

    @property
    def loading(self) -> bool:
        return self._loading

    def mark(self) -> Mark:
        self._sequence += 1
        return Mark(self._sequence, self._clock())

    def touch(self, *, dom_changed: bool = False) -> None:
        self._last_activity = self._clock()
        if dom_changed:
            self.dom_generation += 1

    def note(self, text: str) -> None:
        self._notes.append((self._sequence, text))
        self.touch()

    def on_error(self, text: str) -> None:
        self._errors.append((self._sequence, text[:300]))
        if len(self._errors) > _MAX_ERRORS:
            self._errors = self._errors[-_MAX_ERRORS:]
        self.touch()

    def on_opened_surface(self, surface: Surface) -> None:
        self._opened.append((self._sequence, surface))
        self.touch()

    def on_download_begin(self, guid: str, filename: str, path: str) -> None:
        record = DownloadRecord(guid=guid, filename=filename, path=path, state="inProgress")
        self._downloads[guid] = (self._sequence, record)
        self.touch()

    def on_download_progress(
        self, guid: str, received: int, total: int, state: str
    ) -> None:
        existing = self._downloads.get(guid)
        if existing is None:
            return
        seq, rec = existing
        self._downloads[guid] = (
            max(seq, self._sequence),
            DownloadRecord(
                guid=guid,
                filename=rec.filename,
                path=rec.path,
                total_bytes=total,
                received_bytes=received,
                state=state,
            ),
        )
        self.touch()

    def all_downloads(self) -> tuple[DownloadRecord, ...]:
        return tuple(rec for _, rec in self._downloads.values())

    def set_dialog(self, dialog: DialogInfo) -> None:
        self.pending_dialog = dialog
        self.touch()

    def clear_dialog(self) -> None:
        self.pending_dialog = None
        self.touch()

    def on_request(self, params: JsonObject) -> None:
        resource = str(params.get("type", ""))
        if resource in _IGNORED_TYPES:
            return
        request = params["request"]
        self._requests[params["requestId"]] = _Request(
            self._sequence, str(request["method"]), path_of(str(request["url"])), resource
        )
        self.touch()
        self._trim()

    def on_response(self, params: JsonObject) -> None:
        request = self._requests.get(params["requestId"])
        if request is not None:
            request.status = int(params["response"]["status"])

    def record_error_body(self, request_id: str, body: str) -> None:
        request = self._requests.get(request_id)
        if request is not None and body:
            request.body = " ".join(body.split())[:200]

    def on_finished(self, params: JsonObject) -> None:
        request = self._requests.get(params["requestId"])
        if request is not None:
            request.finished = True
            self.touch()

    def on_failed(self, params: JsonObject) -> None:
        request = self._requests.get(params["requestId"])
        if request is not None:
            request.finished = True
            request.error = str(params.get("errorText") or "failed")[:120]
            self.touch()

    def on_frame_loading(self, params: JsonObject, loading: bool) -> None:
        if params.get("frameId") == self.main_frame_id:
            self._loading = loading
            self.touch(dom_changed=True)

    def on_navigated(self, params: JsonObject) -> None:
        frame = params["frame"]
        if frame["id"] == self.main_frame_id or "parentId" not in frame:
            self.main_frame_id = frame["id"]
            self._navigations.append((self._sequence, str(frame["url"])))
            self.touch(dom_changed=True)

    def _trim(self) -> None:
        if len(self._requests) <= _MAX_REMEMBERED:
            return
        for key in [k for k, r in self._requests.items() if r.finished][: _MAX_REMEMBERED // 2]:
            del self._requests[key]

    def _busy(self, mark: Mark) -> bool:
        if self.pending_dialog is not None:
            return False
        if self._loading:
            return True
        return any(r.sequence >= mark.sequence and not r.finished for r in self._requests.values())

    def poll(self, mark: Mark, quiet: float = QUIET_SECONDS) -> bool:
        if self.pending_dialog is not None:
            return True
        now = self._clock()
        return not self._busy(mark) and now - max(mark.at, self._last_activity) >= quiet

    def quiet_for(self, quiet_seconds: float) -> bool:
        if self._loading or self.pending_dialog is not None:
            return False
        if any(not r.finished for r in self._requests.values()):
            return False
        return self._clock() - self._last_activity >= quiet_seconds

    def result(self, mark: Mark, settled: bool) -> Settle:
        navigation = next(
            (url for sequence, url in reversed(self._navigations) if sequence >= mark.sequence),
            None,
        )
        reported = tuple(
            RequestRecord(r.method, r.path, r.status, r.error, r.body)
            for r in self._requests.values()
            if r.sequence >= mark.sequence
            and (r.resource in _REPORTED_TYPES or r.error)
            and (r.method != "GET" or r.resource != "Document" or r.error)
        )
        notes = tuple(text for sequence, text in self._notes if sequence >= mark.sequence)
        opened = tuple(s for sequence, s in self._opened if sequence >= mark.sequence)
        downloads = tuple(
            rec for sequence, rec in self._downloads.values() if sequence >= mark.sequence
        )
        errors = tuple(err for sequence, err in self._errors if sequence >= mark.sequence)
        elapsed = int((self._clock() - mark.at) * 1000)
        return Settle(
            settled,
            elapsed,
            navigation,
            reported,
            notes,
            opened_surfaces=opened,
            downloads=downloads,
            dialog=self.pending_dialog,
            errors=errors,
        )

    async def wait(self, mark: Mark, budget: float, quiet: float = QUIET_SECONDS) -> Settle:
        deadline = mark.at + budget
        while True:
            if self.poll(mark, quiet=quiet):
                return self.result(mark, True)
            if self._clock() >= deadline:
                return self.result(mark, False)
            await asyncio.sleep(POLL_SECONDS)
