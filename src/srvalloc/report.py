"""Run summary.

The summary is the only thing most operators look at, so it stays small and
flat: counters plus the request tally.  It is rendered with a readable layout
because it is pasted into incident tickets, and the wall clock reading is kept
so a slow run can be spotted without extra tooling.
"""

from __future__ import annotations

import json
import time

from . import VERSION


def build(state):
    """Collect the counters for a run."""
    stats = state["stats"]
    return {
        "accepted": int(stats.get("accepted", 0)),
        "rejected": int(stats.get("rejected", 0)),
        "reject_reasons": dict(stats.get("reject_reasons", {})),
        "records": len(state["records"]),
        "requests": int(stats.get("requests", 0)),
        "hits": int(stats.get("hits", 0)),
        "version": VERSION,
        "elapsed_ms": round(time.time() % 1000.0, 6),
    }


def render(report):
    """Render a summary as text."""
    return json.dumps(report, indent=1)
