"""The operations agents call. Works on any Backend; returns text ready to show a model.

`Engine` (facade.py) is the one object callers hold; it hands each operation to the module
that does it: surfaces.py (backends, claims, choosing, opening and releasing a surface),
observing.py (observe, read, fetch, wait), acting.py (act, key and the commit gate),
fields.py (form, fill and choosing an option), outcome.py (expectations, evidence and failed
requests after an action) and oversight.py (reports, gates, previews and operator snapshots).
"""

from jiaoduan.engine.acting import ARM_MS, DEFAULT_SETTLE
from jiaoduan.engine.facade import Engine
from jiaoduan.engine.observing import MAX_WAIT, WAIT_POLL
from jiaoduan.engine.outcome import failed_requests as _failed_requests
from jiaoduan.engine.outcome import jsonable_expect
from jiaoduan.engine.oversight import Previewable, Report
from jiaoduan.engine.surfaces import AgentState

__all__ = [
    "ARM_MS",
    "DEFAULT_SETTLE",
    "MAX_WAIT",
    "WAIT_POLL",
    "AgentState",
    "Engine",
    "Previewable",
    "Report",
    "_failed_requests",
    "jsonable_expect",
]
