"""Intake for one comma separated line per placement.

Every line is validated against the same contract the independent reference
oracle uses: exactly five segments, a ten digit timestamp inside the lease
window, a lower-case ``region-group`` name, a ``box-NNN`` server name, a
slot count of 1..10 and a non-empty note whose whitespace is folded to single
spaces and which is at most ``NOTE_MAX`` characters long.

A line that fails any check is refused and counted under exactly one stable
reason code (the first check it fails, in segment order); it never becomes a
record and can therefore never influence a tally or an answer.

Each input line costs one abstract unit on the supplied meter: the stage
examines every line it is handed.  Validation predicates themselves are not
metered separately.
"""

from __future__ import annotations

import re

from . import Meter

DELIM = ","
FIELDS = 5
AT_MIN = 1600000000
AT_MAX = 1900000000
NOTE_MAX = 130
SLOTS_MIN = 1
SLOTS_MAX = 10

# Stable refusal codes.  Each refused line contributes to exactly one code.
REASON_FIELDS = "bad_fields"
REASON_AT = "bad_at"
REASON_REGION = "bad_region"
REASON_SERVER = "bad_server"
REASON_SLOTS = "bad_slots"
REASON_NOTE = "bad_note"

AT_PATTERN = re.compile(r"[0-9]{10}\Z")
REGION_PATTERN = re.compile(r"[a-z]{2,3}-[a-z]{2,12}\Z")
SERVER_PATTERN = re.compile(r"[a-z]{3}-[0-9]{3}\Z")
SLOTS_PATTERN = re.compile(r"[1-9][0-9]?\Z")


def fold_note(note):
    """Collapse every run of whitespace to one space and trim the ends."""
    return " ".join(note.split())


def parse_lines(lines, meter=None):
    """Split and validate raw lines into records.

    Returns ``(records, reasons)``; ids are assigned to accepted records in
    acceptance order starting at 0, so a record's id is its position in the
    returned list.
    """
    meter = meter if meter is not None else Meter()
    records = []
    reasons = {}

    def refuse(code):
        reasons[code] = reasons.get(code, 0) + 1

    for line in lines:
        meter.charge(1)
        if not isinstance(line, str):
            refuse(REASON_FIELDS)
            continue

        text = line.strip()
        parts = text.split(DELIM)
        if len(parts) != FIELDS:
            refuse(REASON_FIELDS)
            continue

        at_text, region, server, slots_text, raw_note = parts

        if not AT_PATTERN.match(at_text):
            refuse(REASON_AT)
            continue
        at = int(at_text)
        if at < AT_MIN or at > AT_MAX:
            refuse(REASON_AT)
            continue

        if not REGION_PATTERN.fullmatch(region):
            refuse(REASON_REGION)
            continue

        if not SERVER_PATTERN.fullmatch(server):
            refuse(REASON_SERVER)
            continue

        if not SLOTS_PATTERN.fullmatch(slots_text):
            refuse(REASON_SLOTS)
            continue
        slots = int(slots_text)
        if slots < SLOTS_MIN or slots > SLOTS_MAX:
            refuse(REASON_SLOTS)
            continue

        note = fold_note(raw_note)
        if not note or len(note) > NOTE_MAX:
            refuse(REASON_NOTE)
            continue

        records.append(
            {
                "id": len(records),
                "at": at,
                "region": region,
                "server": server,
                "slots": slots,
                "note": note,
            }
        )

    return records, reasons
