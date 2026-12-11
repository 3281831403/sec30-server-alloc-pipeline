"""Server allocation ledger pipeline.

Stages exchange plain dicts, and the shapes below are the contract; they do not
move between versions:

    Record = {"id": int, "at": int, "region": str, "server": str, "slots": int, "note": str}
    Server = {"region": str, "used": int, "last_at": int, "events": int}
    Hit    = {"server": str, "region": str, "free": int, "used": int, "last_at": int}
    Spec   = {"region": str, "min_free": int, "until": int, "limit": int}

A server holds 64 slots.  A hit reports what is left after every placement that
touched that server, the newest placement time, and the slots already taken.  A
condition limit stops at 30, and a placement time must sit inside
[1600000000, 1900000000].

Work is counted in abstract units: a stage charges for every item it examines.
A caller may hand in a meter; otherwise the stage charges a throw-away one, so
nothing depends on module level state and a replay costs the same every time.
"""

__all__ = ["Meter", "__version__"]

__version__ = "alloc-3"
VERSION = "alloc-3"

CAP_SLOTS = 64
SLOTS_MIN = 1
SLOTS_MAX = 10
ENTITY_KEY = "region"
SERVER_KEY = "server"
LIMIT_MAX = 30
RECORD_POSITIONAL = ("id", "at", "region", "server", "slots")
SERVER_POSITIONAL = ("server", "region", "used", "last_at", "events")
HIT_KEYS = ("server", "region", "free", "used", "last_at")


class Meter:
    """Accumulates abstract work units."""

    __slots__ = ("ops",)

    def __init__(self):
        self.ops = 0

    def charge(self, units=1):
        units = int(units)
        if units > 0:
            self.ops += units

    def reset(self):
        self.ops = 0

    def __repr__(self):  # pragma: no cover - debugging aid
        return "Meter(ops=%d)" % self.ops
