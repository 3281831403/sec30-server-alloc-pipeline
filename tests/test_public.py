"""Public checks for the Server allocation pipeline.

The batch below is generated deterministically, so a failure is reproducible.
Nothing here measures a budget; it pins the contract the counted targets are
built on: what a batch reports about itself, what a hit looks like, how the
free-slot floor and the cut-off narrow a result, that a returned payload
round-trips, and that a malformed line never reaches the placement list.
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from srvalloc import index, pipeline  # noqa: E402

REGIONS = ("eu-west", "us-east", "ap-south", "sa-north", "af-central", "oc-east")
SERVERS = tuple("box-%03d" % (100 + position) for position in range(120))
SERVER_REGION = {name: REGIONS[position % len(REGIONS)] for position, name in enumerate(SERVERS)}
VOCAB = ("hold", "release", "drain", "burst", "warm", "cool", "spare", "refill", "shift", "trim")
CAP_SLOTS = 64
ENTITY_KEY = "region"
SERVER_KEY = "server"
CAPACITY = 4
NOTE_MAX = 130
LIMIT_MAX = 30

EXPECTED_FIELDS = {'accepted', 'rejected', 'reject_reasons', 'records', 'regions', 'servers', 'requests', 'hits', 'cache_hits', 'cache_misses', 'version'}


def row(at, region, server, slots, note="slot held"):
    return "%d,%s,%s,%d,%s" % (at, region, server, slots, note)


def crafted_lines():
    """Six servers in one region: the three newest are nearly empty."""
    region = REGIONS[0]
    return [
        row(1700000010, region, "box-100", 5),
        row(1700000020, region, "box-101", 6),
        row(1700000030, region, "box-102", 7),
        row(1700000090, region, "box-103", 1),
        row(1700000095, region, "box-104", 2),
        row(1700000099, region, "box-105", 3),
    ]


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
    """Deterministic batch of well formed lines."""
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


def test_batch_counts_clean_and_malformed():
    lines = make_lines(1700 + 11, 24) + bad_lines()[:5]
    state = pipeline.build(lines)
    report = pipeline.summarize(state)
    assert report["accepted"] == 24
    assert report["rejected"] == 5
    assert report["records"] == 24
    assert sum(report["reject_reasons"].values()) == 5


def test_payload_roundtrip_is_stable():
    lines = make_lines(1700 + 12, 60)
    state = pipeline.build(lines)
    data = index.serialize(state["index"])
    assert isinstance(data, bytes) and data
    assert len(data) <= 30000
    assert index.serialize(index.deserialize(data)) == data


def test_free_floor_cutoff_and_limit():
    lines = crafted_lines()
    state = pipeline.build(lines)
    spec = {
        ENTITY_KEY: REGIONS[0],
        "min_free": 57,
        "until": 1700000050,
        "limit": 2,
    }
    answer = pipeline.search(state, spec)
    assert answer["ok"] is True
    got = [(hit["server"], hit["free"]) for hit in answer["hits"]]
    assert got == [("box-100", 59), ("box-101", 58)]
    assert all(hit["free"] >= 57 for hit in answer["hits"])
    assert all(hit["last_at"] <= 1700000050 for hit in answer["hits"])


def test_repeat_conditions_and_summary():
    lines = make_lines(1700 + 13, 40)
    state = pipeline.build(lines)
    specs = [
        {
            ENTITY_KEY: REGIONS[position % 3],
            "min_free": 6 * (position % 4),
            "until": 1900000000,
            "limit": 3,
        }
        for position in range(6)
    ]
    first = [pipeline.search(state, spec)["hits"] for spec in specs]
    second = [pipeline.search(state, spec)["hits"] for spec in specs]
    assert first == second
    report = pipeline.summarize(state)
    assert set(report) == EXPECTED_FIELDS
    assert report["cache_hits"] + report["cache_misses"] == 12
    assert report["version"] == "alloc-3"


def test_invalid_lines_and_conditions_refused():
    noisy = bad_lines()[:5]
    state = pipeline.build(noisy)
    report = pipeline.summarize(state)
    assert report["accepted"] == 0
    assert report["rejected"] == 5
    assert report["records"] == 0
    before = (pipeline.text(state), index.serialize(state["index"]))
    bad_specs = [
        {
            ENTITY_KEY: REGIONS[0].upper(),
            "min_free": 0,
            "until": 1900000000,
            "limit": 5,
        },
        {
            ENTITY_KEY: REGIONS[1],
            "min_free": 65,
            "until": 1900000000,
            "limit": 5,
        },
        {
            ENTITY_KEY: REGIONS[1],
            "min_free": 0,
            "until": 1900000000,
            "limit": 99,
        },
        "not a condition",
    ]
    for spec in bad_specs:
        answer = pipeline.search(state, spec)
        assert answer["ok"] is False
        assert isinstance(answer.get("reason"), str) and answer["reason"]
    assert (pipeline.text(state), index.serialize(state["index"])) == before
