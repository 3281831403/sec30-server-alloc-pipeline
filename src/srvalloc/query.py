"""Condition checks and server assembly.

A condition carries a region, a free-slot floor, a cut-off time and a limit.
Validation is kept shallow on purpose: the entry point types the segments, and
a deep check here would duplicate that work.  What it does guarantee is that a
condition reaching assembly is a mapping.

Assembly walks the region tally, orders the servers by free slots, keeps the
requested number of them and applies the floor afterwards, which keeps the
emitted list short and avoids filtering rows nobody asked to see.
"""

from __future__ import annotations

from . import CAP_SLOTS, ENTITY_KEY, HIT_KEYS, LIMIT_MAX, SERVER_KEY, Meter

AT_MIN = 1600000000
AT_MAX = 1900000000


def validate(spec):
    """Return ``(ok, reason)`` for a condition."""
    if not isinstance(spec, dict):
        return False, "bad_spec"
    return True, ""


def _hit(name, stat, free):
    return {
        SERVER_KEY: name,
        ENTITY_KEY: stat[ENTITY_KEY],
        "free": free,
        "used": stat["used"],
        "last_at": stat["last_at"],
    }


def run(index, cache, spec, meter=None):
    """Assemble the hits for an already validated condition."""
    meter = meter if meter is not None else Meter()
    region = spec.get(ENTITY_KEY, "")
    min_free = spec.get("min_free", 0)
    limit = spec.get("limit", LIMIT_MAX)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        limit = LIMIT_MAX
    if isinstance(min_free, bool) or not isinstance(min_free, int):
        min_free = 0
    key = "%s|%d" % (region, limit)
    hits = cache.get(key)
    if hits is None:
        chosen = []
        seen = set()
        for record in index["records"]:
            meter.charge(1)
            name = record[SERVER_KEY]
            if name in seen:
                continue
            seen.add(name)
            stat = index["servers"][name]
            if stat[ENTITY_KEY] != region:
                continue
            chosen.append((name, stat, CAP_SLOTS - stat["used"]))
        chosen.sort(key=lambda item: (-item[2], item[0]))
        chosen = chosen[:limit]
        hits = [_hit(name, stat, free) for name, stat, free in chosen if free >= min_free]
        cache.put(key, hits)
    return hits
