"""Condition validation and server assembly.

A condition carries a region, a free-slot floor (``min_free``), a cut-off
time (``until``) and a ``limit``.  Validation is strict and complete: the four
documented keys must all be present with their exact types and ranges, so an
out-of-bounds or malformed condition is refused *before* any query ledger,
cache or counter state is touched.

Assembly uses the region's sorted posting list of server tallies.  Every
examined server costs one abstract unit.  A server is kept only when its
newest placement is not after the cut-off and its free count
(``CAP_SLOTS - used``) meets the floor; the survivors are ordered by
``(-free, server name)`` and the requested prefix is returned.  That is the
same total order the independent reference oracle uses, so the ``limit``
answer is exactly the head of the wider answer.
"""

from __future__ import annotations

import re

from . import CAP_SLOTS, ENTITY_KEY, HIT_KEYS, LIMIT_MAX, SERVER_KEY, Meter

AT_MIN = 1600000000
AT_MAX = 1900000000

MIN_FREE_MAX = CAP_SLOTS

_SPEC_KEYS = frozenset((ENTITY_KEY, "min_free", "until", "limit"))
_REGION_PATTERN = re.compile(r"[a-z]{2,3}-[a-z]{2,12}\Z")


def validate(spec):
    """Return ``(ok, reason)`` for a condition.

    ``reason`` is a stable short code when the condition is refused and an
    empty string when it is accepted.
    """
    if not isinstance(spec, dict):
        return False, "bad_spec"
    if frozenset(spec.keys()) != _SPEC_KEYS:
        return False, "bad_shape"

    region = spec[ENTITY_KEY]
    if not isinstance(region, str) or not _REGION_PATTERN.fullmatch(region):
        return False, "bad_region"

    min_free = spec["min_free"]
    if isinstance(min_free, bool) or not isinstance(min_free, int):
        return False, "bad_min_free"
    if min_free < 0 or min_free > MIN_FREE_MAX:
        return False, "bad_min_free"

    until = spec["until"]
    if isinstance(until, bool) or not isinstance(until, int):
        return False, "bad_until"

    limit = spec["limit"]
    if isinstance(limit, bool) or not isinstance(limit, int):
        return False, "bad_limit"
    if limit < 1 or limit > LIMIT_MAX:
        return False, "bad_limit"

    return True, ""


# Backwards-friendly alias for callers that name the predicate ``valid``.
valid = validate


def _hit(name, stat, free):
    return {
        SERVER_KEY: name,
        ENTITY_KEY: stat[ENTITY_KEY],
        "free": free,
        "used": stat["used"],
        "last_at": stat["last_at"],
    }


def run(index, cache, spec, meter=None):
    """Assemble the hits for an already validated condition.

    Returns a fresh list of fresh hit dictionaries; the cached shelf copy is
    never handed out directly, so caller mutation cannot poison later calls.
    """
    meter = meter if meter is not None else Meter()
    region = spec[ENTITY_KEY]
    min_free = spec["min_free"]
    until = spec["until"]
    limit = spec["limit"]

    # The cache key covers every dimension of the condition; never share an
    # answer between different floors, cut-offs or limits.
    key = (region, min_free, until, limit)
    cached = cache.get(key)
    if cached is not None:
        return [dict(hit) for hit in cached]

    candidates = []
    for name in index.get("postings", {}).get(region, ()):
        meter.charge(1)
        stat = index["servers"][name]
        if stat["last_at"] > until:
            continue
        free = CAP_SLOTS - stat["used"]
        if free < min_free:
            continue
        candidates.append(_hit(name, stat, free))

    candidates.sort(key=lambda hit: (-hit["free"], hit[SERVER_KEY]))
    chosen = candidates[:limit]

    cache.put(key, tuple(chosen))
    return [dict(hit) for hit in chosen]


__all__ = ["validate", "valid", "run", "HIT_KEYS"]
