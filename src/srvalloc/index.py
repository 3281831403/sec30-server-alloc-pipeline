"""Lookup structures over accepted placements.

Every server keeps a running tally.  A placement adds its ``slots`` to the
server's used total and the newest placement time becomes the server's
``last_at`` (the reference caliber is a sum and a maximum, never an overwrite
or a minimum).  Servers are filed together under their region so a capacity
question walks exactly one short posting list.

Serialisation is a deterministic, compact, lossless columnar JSON envelope
(``magic`` ``ALC1``): repeated region/server/note names are dictionary coded
and timestamps are delta encoded from the batch minimum.  There is no clock
reading and no randomness in the bytes, so rebuilding the same batch twice,
or rewriting a payload restored with :func:`deserialize`, yields exactly the
same bytes.

One unit is charged per placement filed.
"""

from __future__ import annotations

import json

from . import ENTITY_KEY, SERVER_KEY, Meter

_MAGIC = "ALC1"
_FORMAT_VERSION = 1


def _assemble(records, servers):
    """File server names under their region; every posting list is sorted."""
    postings = {}
    for name, stat in servers.items():
        postings.setdefault(stat[ENTITY_KEY], []).append(name)
    for names in postings.values():
        names.sort()
    return {
        "records": records,
        "servers": servers,
        "postings": postings,
        "vocab": sorted(postings),
    }


def build(records, meter=None):
    """Build the lookup structures; one unit is charged per record filed."""
    meter = meter if meter is not None else Meter()
    servers = {}
    for record in records:
        meter.charge(1)
        name = record[SERVER_KEY]
        stat = servers.get(name)
        if stat is None:
            stat = {
                ENTITY_KEY: record[ENTITY_KEY],
                "used": 0,
                "last_at": record["at"],
                "events": 0,
            }
            servers[name] = stat
        stat["used"] += int(record["slots"])
        if int(record["at"]) > stat["last_at"]:
            stat["last_at"] = int(record["at"])
        stat["events"] += 1
    return _assemble(list(records), servers)


def serialize(index):
    """Write the whole ledger out as deterministic compact bytes.

    The envelope encodes every accepted record losslessly in columnar form;
    the server tallies are rebuilt by :func:`deserialize`, so the export is
    self-contained and a restored index answers exactly as the live one.
    """
    records = index["records"]

    regions = sorted({record[ENTITY_KEY] for record in records})
    servers = sorted({record[SERVER_KEY] for record in records})
    notes = sorted({record["note"] for record in records})
    region_code = {name: position for position, name in enumerate(regions)}
    server_code = {name: position for position, name in enumerate(servers)}
    note_code = {note: position for position, note in enumerate(notes)}

    base = min((int(record["at"]) for record in records), default=0)

    rows = [
        [
            int(record["at"]) - base,
            region_code[record[ENTITY_KEY]],
            server_code[record[SERVER_KEY]],
            int(record["slots"]),
            note_code[record["note"]],
        ]
        for record in records
    ]

    payload = {
        "magic": _MAGIC,
        "format": _FORMAT_VERSION,
        "base": base,
        "regions": regions,
        "servers": servers,
        "notes": notes,
        "rows": rows,
    }
    return json.dumps(
        payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False
    ).encode("utf-8")


def deserialize(data):
    """Rebuild lookup structures from :func:`serialize` output."""
    payload = json.loads(bytes(data).decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("magic") != _MAGIC:
        raise ValueError("unknown payload")

    regions = list(payload["regions"])
    servers = list(payload["servers"])
    notes = list(payload["notes"])
    base = int(payload.get("base", 0))

    records = []
    for position, row in enumerate(payload["rows"]):
        delta, region_pos, server_pos, slots, note_pos = row
        records.append(
            {
                "id": position,
                "at": base + int(delta),
                ENTITY_KEY: regions[int(region_pos)],
                SERVER_KEY: servers[int(server_pos)],
                "slots": int(slots),
                "note": notes[int(note_pos)],
            }
        )
    return build(records)
