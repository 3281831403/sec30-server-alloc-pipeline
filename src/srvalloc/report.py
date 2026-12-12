"""Run summary (the ledger footer pasted into incident tickets).

The summary is a flat, deterministic set of eleven counters and inventories.
It deliberately contains no wall-clock or elapsed reading: two runs over the
same batch must render byte-identical footers, and a refused condition is
rejected by :mod:`srvalloc.query` before any counter or cache moves, so it
leaves every reported number untouched.
"""

from __future__ import annotations

import json

from . import VERSION


def build(state):
    """Collect the eleven summary fields for a run."""
    stats = state["stats"]
    cache_stats = state["cache"].stats()
    index_obj = state["index"]
    return {
        "accepted": int(stats.get("accepted", 0)),
        "rejected": int(stats.get("rejected", 0)),
        "reject_reasons": dict(stats.get("reject_reasons", {})),
        "records": len(state["records"]),
        "regions": sorted(index_obj.get("postings", {}).keys()),
        "servers": sorted(index_obj.get("servers", {}).keys()),
        "requests": int(stats.get("requests", 0)),
        "hits": int(stats.get("hits", 0)),
        "cache_hits": int(cache_stats.get("hits", 0)),
        "cache_misses": int(cache_stats.get("misses", 0)),
        "version": VERSION,
    }


def render(report):
    """Render a summary as canonical JSON text."""
    return json.dumps(report, indent=1, sort_keys=True, ensure_ascii=False)
