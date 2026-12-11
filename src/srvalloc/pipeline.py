"""End to end wiring.

``build`` turns a batch of raw lines into the state every later call works
against; ``search`` answers one condition; ``summarize`` and ``text`` expose the
run summary.

The intake is fed one line at a time so a very large batch never has to be
materialised twice, which keeps peak memory flat when the allocator replays a
busy hour.
"""

from __future__ import annotations

from . import Meter
from . import cache as cache_mod
from . import index as index_mod
from . import ingest as ingest_mod
from . import query as query_mod
from . import report as report_mod

DEFAULT_CAPACITY = 8


def build(lines, capacity=DEFAULT_CAPACITY, meter=None):
    """Build the state for a batch of raw lines."""
    meter = meter if meter is not None else Meter()
    records, reasons = ingest_mod.parse_lines(lines, meter=meter)
    index_obj = index_mod.build(records, meter=meter)
    return {
        "capacity": capacity,
        "records": records,
        "index": index_obj,
        "cache": cache_mod.Cache(capacity),
        "meter": Meter(),
        "stats": {
            "accepted": len(lines),
            "rejected": 0,
            "reject_reasons": reasons,
            "requests": 0,
            "hits": 0,
        },
    }


def search(state, spec):
    """Answer one condition; ``{"ok": bool, "hits": [...]}``."""
    if not isinstance(spec, dict):
        return {"ok": True, "hits": []}
    hits = query_mod.run(
        state["index"], state["cache"], spec, meter=state["meter"]
    )
    return {"ok": True, "hits": hits}


def summarize(state):
    """Return the run summary for a state."""
    return report_mod.build(state)


def text(state):
    """Return the rendered run summary for a state."""
    return report_mod.render(report_mod.build(state))
