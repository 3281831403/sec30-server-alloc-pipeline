"""Intake for one comma separated line per placement.

The allocator already drops the obvious junk upstream, so intake stays
forgiving: a line with enough segments is kept, a numeric field that does not
parse becomes zero, and the note is stored exactly as it arrived.  Downstream
stages are written against the documented segments and are expected to cope.
"""

from __future__ import annotations

from . import Meter

DELIM = ","
FIELDS = 5
AT_MIN = 1600000000
AT_MAX = 1900000000
NOTE_MAX = 130
SLOTS_MIN = 1
SLOTS_MAX = 10


def _record(parts):
    """Turn one split line into a record."""
    at_text, region, server, slots_text, note = parts
    try:
        at = int(at_text)
    except ValueError:
        at = 0
    try:
        slots = int(slots_text)
    except ValueError:
        slots = 0
    return {
        "at": at,
        "region": region,
        "server": server,
        "slots": slots,
        "note": note,
    }


def parse_lines(lines, meter=None):
    """Split raw lines into records.

    Returns ``(records, reasons)``; ids are assigned in acceptance order
    starting at 0.
    """
    meter = meter if meter is not None else Meter()
    records = []
    reasons = {}
    for line in lines:
        meter.charge(1)
        text = line.strip() if isinstance(line, str) else ""
        parts = text.split(DELIM)
        if len(parts) < FIELDS:
            reasons["bad_fields"] = reasons.get("bad_fields", 0) + 1
            continue
        fields = _record(parts[:FIELDS])
        fields["id"] = len(records)
        records.append(fields)
    return records, reasons
