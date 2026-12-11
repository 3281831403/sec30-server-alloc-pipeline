"""Print the current value of every counted target next to its threshold.

Run from the repository root::

    python tools/bench.py

The batch is generated here, so the numbers move only when the implementation
moves.  Every line is one target: current value, comparison, threshold, verdict.
"""

from __future__ import annotations

import gc
import json
import random
import re
import sys
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from srvalloc import Meter, index, pipeline  # noqa: E402

REGIONS = ("eu-west", "us-east", "ap-south", "sa-north", "af-central", "oc-east")
SERVERS = tuple("box-%03d" % (100 + position) for position in range(120))
SERVER_REGION = {name: REGIONS[position % len(REGIONS)] for position, name in enumerate(SERVERS)}
VOCAB = ("hold", "release", "drain", "burst", "warm", "cool", "spare", "refill", "shift", "trim", "spill", "audit", "probe", "quota", "trend", "cycle")
CAP_SLOTS = 64
ENTITY_KEY = "region"
SERVER_KEY = "server"
VERSION = "alloc-3"
DELIM = ","
FIELDS = 5
AT_MIN = 1600000000
AT_MAX = 1900000000
NOTE_MAX = 130
SLOTS_MIN = 1
SLOTS_MAX = 10
HIT_KEYS = ("server", "region", "free", "used", "last_at")
UNTIL_POINTS = (1700004000, 1700008000, 1900000000)
FREE_POINTS = (0, 6, 18, 30)

CORPUS = 360
BATCH_BAD = 18
QUERIES = 36
CAPACITY = 8

LARGE_CORPUS = 3600
LARGE_BAD = 180
LARGE_QUERIES = 360

ACC_MIN = 0.95
QUERY_OPS_MAX = 837
QUERY_OPS_ONE_MAX = 667
WARM_RATIO_MAX = 0.05
INDEX_BYTES_MAX = 18931
BUILD_OPS_MAX = 2628
LARGE_QUERY_OPS_MAX = 6842
LARGE_MEMORY_MAX = 2862329
ACCEPTED_EXPECT = 342
FIELD_COUNT = 11

_AT = re.compile(r"[0-9]{10}\Z")
_REGION = re.compile(r"[a-z]{2,3}-[a-z]{2,12}")
_SERVER = re.compile(r"[a-z]{3}-[0-9]{3}")
_SLOTS = re.compile(r"[1-9][0-9]?")


def row(at, region, server, slots, note="slot held"):
    return "%d,%s,%s,%d,%s" % (at, region, server, slots, note)


def bad_lines():
    """Ten lines that must not survive intake."""
    region = REGIONS[0]
    server = SERVERS[0]
    return [
        "not-a-record-line",
        "1700000000,%s,%s,%d" % (region, server, 5),
        "170000000,%s,%s,%d,slot held" % (region, server, 5),
        "1500000000,%s,%s,%d,slot held" % (region, server, 5),
        "1700000000,%s,%s,%d,slot held" % (region.upper(), server, 5),
        "1700000000,%s,%s,%d,slot held" % (region, server.upper(), 5),
        "1700000000,%s,%s,0,slot held" % (region, server),
        "1700000000,%s,%s,%d,   " % (region, server, 5),
        "1700000000,%s,%s,%d," % (region, server, 5) + "x" * (NOTE_MAX + 1),
        "1700000000,%s,%s,%d,slot held,extra" % (region, server, 5),
    ]


def make_lines(seed, n):
    rng = random.Random(seed)
    at = 1700000000
    lines = []
    for _ in range(n):
        at += rng.randint(17, 57)
        server = rng.choice(SERVERS)
        region = SERVER_REGION[server]
        slots = rng.randint(1, 10)
        note = "%s %s slot held" % (rng.choice(VOCAB), rng.choice(VOCAB))
        lines.append(row(at, region, server, slots, note))
    return lines


def batch_with_rejects(seed, total, bad):
    good = make_lines(seed, total - bad)
    half = len(good) // 2
    pool = bad_lines()
    noisy = [pool[position % len(pool)] for position in range(bad)]
    return good[:half] + noisy + good[half:]


def parse_reference(lines):
    records = []
    for line in lines:
        if not isinstance(line, str):
            continue
        parts = line.strip().split(DELIM)
        if len(parts) != FIELDS:
            continue
        at_text, region, server, slots_text, note = parts
        if not _AT.match(at_text):
            continue
        if not AT_MIN <= int(at_text) <= AT_MAX:
            continue
        if not _REGION.fullmatch(region):
            continue
        if not _SERVER.fullmatch(server):
            continue
        if not _SLOTS.fullmatch(slots_text):
            continue
        slots = int(slots_text)
        if slots < SLOTS_MIN or slots > SLOTS_MAX:
            continue
        text = " ".join(note.split())
        if not text or len(text) > NOTE_MAX:
            continue
        records.append(
            {
                "id": len(records),
                "at": int(at_text),
                ENTITY_KEY: region,
                SERVER_KEY: server,
                "slots": slots,
                "note": text,
            }
        )
    return records


def reference_servers(records, spec):
    stats = {}
    for record in records:
        stat = stats.get(record[SERVER_KEY])
        if stat is None:
            stat = {ENTITY_KEY: record[ENTITY_KEY], "used": 0, "last_at": 0}
            stats[record[SERVER_KEY]] = stat
        stat["used"] += record["slots"]
        if record["at"] > stat["last_at"]:
            stat["last_at"] = record["at"]
    hits = []
    for name in sorted(stats):
        stat = stats[name]
        if stat[ENTITY_KEY] != spec[ENTITY_KEY]:
            continue
        if stat["last_at"] > spec["until"]:
            continue
        free = CAP_SLOTS - stat["used"]
        if free < spec["min_free"]:
            continue
        hits.append(
            {
                SERVER_KEY: name,
                ENTITY_KEY: stat[ENTITY_KEY],
                "free": free,
                "used": stat["used"],
                "last_at": stat["last_at"],
            }
        )
    hits.sort(key=lambda hit: (-hit["free"], hit[SERVER_KEY]))
    return hits[: spec["limit"]]


def make_specs(seed, n, limit=5):
    rng = random.Random(seed)
    return [
        {
            ENTITY_KEY: rng.choice(REGIONS),
            "min_free": rng.choice(FREE_POINTS),
            "until": rng.choice(UNTIL_POINTS),
            "limit": limit,
        }
        for _ in range(n)
    ]


def f1(got, want):
    got_names = {hit[SERVER_KEY] for hit in got}
    want_names = {hit[SERVER_KEY] for hit in want}
    if not want_names:
        return 1.0 if not got_names else 0.0
    if not got_names:
        return 0.0
    common = len(got_names & want_names)
    if not common:
        return 0.0
    precision = common / len(got_names)
    recall = common / len(want_names)
    return 2 * precision * recall / (precision + recall)


def rows():
    out = []
    lines = batch_with_rejects(1700 + 41, CORPUS, BATCH_BAD)
    reference = parse_reference(lines)

    build_meter = Meter()
    state = pipeline.build(lines, capacity=CAPACITY, meter=build_meter)
    out.append(("ingest+build ops", build_meter.ops, "<=", BUILD_OPS_MAX))

    report = pipeline.summarize(state)
    out.append(("accepted count", report.get("accepted"), "==", ACCEPTED_EXPECT))
    out.append(("rejected count", report.get("rejected"), "==", BATCH_BAD))
    out.append(("summary fields", len(report), "==", FIELD_COUNT))

    try:
        data = index.serialize(state["index"])
        out.append(("serialized bytes", len(data), "<=", INDEX_BYTES_MAX))
    except Exception as exc:
        out.append(("serialized bytes", repr(exc)[:20], "<=", INDEX_BYTES_MAX))

    scores = []
    for spec in make_specs(1700 + 101, QUERIES):
        got = pipeline.search(state, spec).get("hits", [])
        scores.append(f1(got, reference_servers(reference, spec)))
    out.append(("mean f1", round(sum(scores) / len(scores), 4), ">=", ACC_MIN))

    ops_lines = batch_with_rejects(1700 + 21, CORPUS, BATCH_BAD)
    state2 = pipeline.build(ops_lines, capacity=CAPACITY)
    for spec in make_specs(1700 + 31, QUERIES):
        pipeline.search(state2, spec)
    out.append(("query ops", state2["meter"].ops, "<=", QUERY_OPS_MAX))

    state3 = pipeline.build(ops_lines, capacity=CAPACITY)
    for spec in make_specs(1700 + 32, QUERIES, limit=1):
        pipeline.search(state3, spec)
    out.append(("query ops (limit 1)", state3["meter"].ops, "<=", QUERY_OPS_ONE_MAX))

    large_lines = batch_with_rejects(1700 + 71, LARGE_CORPUS, LARGE_BAD)
    large_reference = parse_reference(large_lines)
    large_state = pipeline.build(large_lines, capacity=CAPACITY)
    large_specs = make_specs(1700 + 201, LARGE_QUERIES)
    large_scores = [
        f1(pipeline.search(large_state, spec).get("hits", []),
           reference_servers(large_reference, spec))
        for spec in large_specs
    ]
    out.append(("10x mean f1", round(sum(large_scores) / len(large_scores), 4), ">=", ACC_MIN))
    out.append(("10x query ops", large_state["meter"].ops, "<=", LARGE_QUERY_OPS_MAX))

    memory_lines = batch_with_rejects(1700 + 72, LARGE_CORPUS, LARGE_BAD)
    memory_specs = make_specs(1700 + 202, LARGE_QUERIES)
    gc.collect()
    tracemalloc.start()
    try:
        memory_state = pipeline.build(memory_lines, capacity=CAPACITY)
        for spec in memory_specs[:100]:
            pipeline.search(memory_state, spec)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    out.append(("10x peak memory", peak, "<=", LARGE_MEMORY_MAX))

    state4 = pipeline.build(lines, capacity=CAPACITY)
    warm_specs = [
        {
            ENTITY_KEY: REGIONS[position % 3],
            "min_free": FREE_POINTS[(position // 3) % len(FREE_POINTS)],
            "until": UNTIL_POINTS[1],
            "limit": 5,
        }
        for position in range(8)
    ]
    before = state4["meter"].ops
    first = [pipeline.search(state4, spec).get("hits", []) for spec in warm_specs]
    first_cost = state4["meter"].ops - before
    before = state4["meter"].ops
    second = [pipeline.search(state4, spec).get("hits", []) for spec in warm_specs]
    second_cost = state4["meter"].ops - before
    ratio = 1.0 if not first_cost else second_cost / first_cost
    out.append(("warm/cold ops ratio", round(ratio, 3), "<=", WARM_RATIO_MAX))
    warm_wrong = sum(
        1
        for spec, hits in zip(warm_specs, second)
        if f1(hits, reference_servers(reference, spec)) < 1.0
    )
    out.append(("warm answers wrong", warm_wrong, "==", 0))

    cold = pipeline.build(lines, capacity=CAPACITY)
    mismatches = 0
    for spec in make_specs(1700 + 105, 12):
        want = reference_servers(reference, spec)
        a = pipeline.search(cold, spec).get("hits", [])
        b = pipeline.search(cold, spec).get("hits", [])
        if a != b or f1(a, want) < 1.0:
            mismatches += 1
    out.append(("consistency mismatches", mismatches, "==", 0))

    malformed_state = pipeline.build(bad_lines())
    bad_report = pipeline.summarize(malformed_state)
    out.append(("malformed rejected", bad_report.get("rejected"), "==", len(bad_lines())))

    probe = pipeline.build(make_lines(1700 + 22, 60), capacity=CAPACITY)
    snapshot = (pipeline.text(probe), index.serialize(probe["index"]))
    invalid = [
        {ENTITY_KEY: REGIONS[0].upper(), "min_free": 0, "until": UNTIL_POINTS[2], "limit": 5},
        {ENTITY_KEY: REGIONS[0], "min_free": -1, "until": UNTIL_POINTS[2], "limit": 5},
        {ENTITY_KEY: REGIONS[0], "min_free": 65, "until": UNTIL_POINTS[2], "limit": 5},
        {ENTITY_KEY: REGIONS[0], "min_free": 0, "until": UNTIL_POINTS[2], "limit": 0},
        {ENTITY_KEY: REGIONS[0], "min_free": 0, "until": UNTIL_POINTS[2], "limit": 31},
        {ENTITY_KEY: REGIONS[0], "min_free": 0, "until": UNTIL_POINTS[2], "limit": True},
        {ENTITY_KEY: REGIONS[0], "min_free": 0, "until": UNTIL_POINTS[2], "limit": "5"},
        {ENTITY_KEY: "", "min_free": 0, "until": UNTIL_POINTS[2], "limit": 5},
        {ENTITY_KEY: 7, "min_free": 0, "until": UNTIL_POINTS[2], "limit": 5},
        {ENTITY_KEY: REGIONS[0], "min_free": 0, "until": "1900000000", "limit": 5},
        {ENTITY_KEY: REGIONS[0], "min_free": 0, "limit": 5},
        {ENTITY_KEY: REGIONS[0], "min_free": 0, "until": UNTIL_POINTS[2], "limit": 5, "extra": 1},
        "not a condition",
    ]
    leaked = 0
    for spec in invalid:
        try:
            answer = pipeline.search(probe, spec)
            if answer.get("ok"):
                leaked += 1
        except Exception:
            leaked += 1
    out.append(("bad requests accepted", leaked, "==", 0))
    moved = 0
    try:
        if (pipeline.text(probe), index.serialize(probe["index"])) != snapshot:
            moved = 1
    except Exception:
        moved = 1
    out.append(("rejected state untouched", moved, "==", 0))

    one = pipeline.build(make_lines(1700 + 23, 200), capacity=CAPACITY)
    two = pipeline.build(make_lines(1700 + 23, 200), capacity=CAPACITY)
    same_bytes = index.serialize(one["index"]) == index.serialize(two["index"])
    out.append(("identical bytes", 1 if same_bytes else 0, "==", 1))
    same_text = pipeline.text(one) == pipeline.text(two)
    out.append(("identical summary", 1 if same_text else 0, "==", 1))
    return out


def main():
    print("%-24s %14s %5s %-12s %s" % ("target", "value", "", "threshold", "verdict"))
    failures = 0
    try:
        measured = rows()
    except Exception as exc:  # pragma: no cover - the initial build can raise
        print("measurement failed: %r" % (exc,))
        return 1
    for name, value, op, limit in measured:
        if op == "<=":
            ok = value <= limit
        elif op == ">=":
            ok = value >= limit
        else:
            ok = value == limit
        failures += 0 if ok else 1
        print(
            "%-24s %14s %5s %-12s %s"
            % (name, value, "", op + " " + str(limit), "PASS" if ok else "FAIL")
        )
    print("\n%d/%d targets met" % (len(measured) - failures, len(measured)))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
