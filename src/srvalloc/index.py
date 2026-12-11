"""Lookup structures over accepted placements.

Every server keeps a running tally, and the servers of one region are filed
together so a capacity question can walk a short list.  The tally is refreshed
as placements stream in, which keeps the build a single pass.

Serialisation writes the whole structure as JSON with one space of indentation
and the build stamp next to it: easy to inspect by hand, and the stamp makes it
possible to tell two exports apart.

One unit is charged per placement filed.
"""

from __future__ import annotations

import json
import time

from . import ENTITY_KEY, SERVER_KEY, Meter

_MAGIC = "ALC1"


def _assemble(records, servers):
    postings = {}
    for name, stat in servers.items():
        postings.setdefault(stat[ENTITY_KEY], []).append(name)
    return {
        "records": [dict(record) for record in records],
        "servers": {name: dict(stat) for name, stat in servers.items()},
        "postings": postings,
        "vocab": sorted(postings),
    }


def build(records, meter=None):
    """Build the lookup structures; one unit is charged per placement filed."""
    meter = meter if meter is not None else Meter()
    servers = {}
    for record in records:
        meter.charge(1)
        stat = servers.get(record[SERVER_KEY])
        if stat is None:
            stat = {
                ENTITY_KEY: record[ENTITY_KEY],
                "used": 0,
                "last_at": record["at"],
                "events": 0,
            }
            servers[record[SERVER_KEY]] = stat
        stat["used"] = record["slots"]
        if record["at"] < stat["last_at"]:
            stat["last_at"] = record["at"]
        stat["events"] += 1
    return _assemble(records, servers)


def serialize(index):
    """Write the lookup structures out as bytes."""
    payload = {
        "magic": _MAGIC,
        "built_at": time.time_ns(),
        "records": [dict(record) for record in index["records"]],
        "servers": {
            name: dict(stat) for name, stat in index["servers"].items()
        },
    }
    return json.dumps(payload, indent=1, sort_keys=True).encode("utf-8")


def deserialize(data):
    """Rebuild lookup structures from :func:`serialize` output."""
    payload = json.loads(data.decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("magic") != _MAGIC:
        raise ValueError("unknown payload")
    return _assemble(payload["records"], payload["servers"])
