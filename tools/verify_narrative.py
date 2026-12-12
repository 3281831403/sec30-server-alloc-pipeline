"""Independent acceptance checks for every clause of the 裂谷机房 spec.

Run from the repository root::

    python tools/verify_narrative.py

It reuses the deterministic generators and the independent reference oracle in
``tools/bench.py`` and checks, beyond the public pytest and the bench targets:
position-by-position agreement with the duty roster, the separate ledgers and
their exact readings, the eleven summary names and reason breakdown, the
0/1/3/8 cache matrix under every arrival/query order, caller-mutation
isolation, the limit-1-is-the-head relation, refusal snapshot invariance
(including counters and the query meter), byte-exact export rewrite and
restore, replay determinism, dirty-row isolation and peak memory.

The package itself uses only the Python standard library.
"""

from __future__ import annotations

import gc
import json
import random
import sys
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

import bench as B  # noqa: E402
from srvalloc import Meter, cache as cache_mod, index, pipeline, query  # noqa: E402

FAILS = []
CHECKS = 0


def check(name, cond, detail=""):
    global CHECKS
    CHECKS += 1
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(detail)))
    if not cond:
        FAILS.append((name, detail))


def servers_of(answer):
    return [hit[B.SERVER_KEY] for hit in answer["hits"]]


def want_servers(reference, spec):
    return [hit[B.SERVER_KEY] for hit in B.reference_servers(reference, spec)]


def main():
    # ============================================================ 1. exact accuracy
    lines_main = B.batch_with_rejects(1700 + 41, B.CORPUS, B.BATCH_BAD)
    ref_main = B.parse_reference(lines_main)
    state_main = pipeline.build(lines_main, capacity=B.CAPACITY)
    specs36 = B.make_specs(1700 + 101, B.QUERIES)
    got36 = [servers_of(pipeline.search(state_main, sp)) for sp in specs36]
    want36 = [want_servers(ref_main, sp) for sp in specs36]
    check("36 queries (5 each) match roster position by position", got36 == want36,
          [(i, g, w) for i, (g, w) in enumerate(zip(got36, want36)) if g != w][:2])
    scores = [B.f1(pipeline.search(state_main, s)["hits"], B.reference_servers(ref_main, s))
              for s in specs36]
    mean_f1 = sum(scores) / len(scores)
    check("mean composite score >= 0.95 (%.4f)" % mean_f1, mean_f1 >= B.ACC_MIN and mean_f1 == 1.0)

    lines_ops = B.batch_with_rejects(1700 + 21, B.CORPUS, B.BATCH_BAD)
    ref_ops = B.parse_reference(lines_ops)
    specs_ops = B.make_specs(1700 + 31, B.QUERIES)
    state_ops = pipeline.build(lines_ops, capacity=B.CAPACITY)
    check("seed31 36-query group exact",
          [servers_of(pipeline.search(state_ops, s)) for s in specs_ops]
          == [want_servers(ref_ops, s) for s in specs_ops])

    specs_one = B.make_specs(1700 + 32, B.QUERIES, limit=1)
    state_one = pipeline.build(lines_ops, capacity=B.CAPACITY)
    check("limit=1 group matches roster position by position",
          [servers_of(pipeline.search(state_one, s)) for s in specs_one]
          == [want_servers(ref_ops, s) for s in specs_one])

    lines_large = B.batch_with_rejects(1700 + 71, B.LARGE_CORPUS, B.LARGE_BAD)
    ref_large = B.parse_reference(lines_large)
    state_large = pipeline.build(lines_large, capacity=B.CAPACITY)
    specs_large = B.make_specs(1700 + 201, B.LARGE_QUERIES)
    check("3600 rows / 180 dirty / 360 queries exact, one wrong fails",
          [servers_of(pipeline.search(state_large, s)) for s in specs_large]
          == [want_servers(ref_large, s) for s in specs_large])

    sweep_bad = 0
    for seed in range(1, 13):
        clean = B.make_lines(1000 + seed, 342)
        ref = B.parse_reference(clean)
        st = pipeline.build(clean, capacity=8)
        for sp in B.make_specs(2000 + seed, 36):
            if servers_of(pipeline.search(st, sp)) != want_servers(ref, sp):
                sweep_bad += 1
        for sp in B.make_specs(3000 + seed, 20, limit=1):
            if servers_of(pipeline.search(st, sp)) != want_servers(ref, sp):
                sweep_bad += 1
        mixed = B.batch_with_rejects(4000 + seed, 360, 18)
        refm = B.parse_reference(mixed)
        stm = pipeline.build(mixed, capacity=3)
        for sp in B.make_specs(5000 + seed, 24):
            if servers_of(pipeline.search(stm, sp)) != want_servers(refm, sp):
                sweep_bad += 1
    check("12 extra seeds x 80 questions (clean + mixed) all exact", sweep_bad == 0, sweep_bad)

    # ============================================================ 2. two ledgers / budgets
    build_meter = Meter()
    led = pipeline.build(lines_main, capacity=B.CAPACITY, meter=build_meter)
    report = pipeline.summarize(led)
    check("admission ops exactly 360 lines + 342 filings = 702 (%d)" % build_meter.ops,
          build_meter.ops == 702)
    check("admission ops <= 2628", build_meter.ops <= B.BUILD_OPS_MAX)
    check("query ledger is a separate Meter", led["meter"] is not build_meter)
    for sp in specs36:
        pipeline.search(led, sp)
    check("queries never move the admission ledger (%d)" % build_meter.ops, build_meter.ops == 702)
    check("36 query ops seed101-ledger <= 837 (%d)" % led["meter"].ops,
          led["meter"].ops <= B.QUERY_OPS_MAX)

    q_ops = pipeline.build(lines_ops, capacity=B.CAPACITY)
    for sp in specs_ops:
        pipeline.search(q_ops, sp)
    check("36 query ops seed31 <= 837 (%d)" % q_ops["meter"].ops,
          q_ops["meter"].ops <= B.QUERY_OPS_MAX)
    q_one = pipeline.build(lines_ops, capacity=B.CAPACITY)
    for sp in specs_one:
        pipeline.search(q_one, sp)
    check("limit=1 query ops <= 667 (%d)" % q_one["meter"].ops,
          q_one["meter"].ops <= B.QUERY_OPS_ONE_MAX)
    check("10x query ops <= 6842 (%d)" % state_large["meter"].ops,
          state_large["meter"].ops <= B.LARGE_QUERY_OPS_MAX)

    # ============================================================ 3. summary contract
    expected_keys = {'accepted', 'rejected', 'reject_reasons', 'records', 'regions',
                     'servers', 'requests', 'hits', 'cache_hits', 'cache_misses', 'version'}
    check("summary has exactly the contracted 11 names", set(report) == expected_keys
          and len(report) == B.FIELD_COUNT, sorted(report))
    check("accepted 342 / rejected 18 / records 342",
          report["accepted"] == 342 and report["rejected"] == 18 and report["records"] == 342,
          (report["accepted"], report["rejected"], report["records"]))
    codes = report["reject_reasons"]
    check("reason counts are split and sum to 18",
          sum(codes.values()) == 18 and len(codes) >= 2, codes)
    expected_codes = {"bad_fields": 5, "bad_at": 4, "bad_region": 2,
                      "bad_server": 2, "bad_slots": 2, "bad_note": 3}
    check("canonical 18 dirty rows classify per reason exactly", codes == expected_codes, codes)
    check("version is alloc-3", report["version"] == B.VERSION)
    check("regions inventory is the six roster groups", report["regions"] == sorted(B.REGIONS),
          report["regions"])
    check("servers inventory matches the index tally (%d)" % len(led["index"]["servers"]),
          report["servers"] == sorted(led["index"]["servers"].keys()))
    check("footer text parses back to the summary",
          json.loads(pipeline.text(led)) == pipeline.summarize(led))

    large_report = pipeline.summarize(state_large)
    check("10x summary 3420 / 180 / reasons sum 180",
          large_report["accepted"] == 3420 and large_report["rejected"] == 180
          and large_report["records"] == 3420
          and sum(large_report["reject_reasons"].values()) == 180,
          (large_report["accepted"], large_report["rejected"],
           sum(large_report["reject_reasons"].values())))

    # ============================================================ 4. 24 dirty rows
    pool = B.bad_lines()
    dirty24 = [pool[pos % len(pool)] for pos in range(24)]
    d24 = pipeline.build(dirty24)
    r24 = pipeline.summarize(d24)
    c24 = r24["reject_reasons"]
    check("24 dirty lines all refused, zero accepted",
          len(dirty24) == 24 and r24["rejected"] == 24 and r24["accepted"] == 0
          and r24["records"] == 0, r24)
    check("24 reason counts sum to 24 with every code present",
          sum(c24.values()) == 24 and set(c24) == set(expected_codes), c24)

    mixed24_lines = B.make_lines(1700 + 240, 60) + dirty24
    mixed24 = pipeline.build(mixed24_lines)
    blob24 = index.serialize(mixed24["index"]).decode("utf-8")
    text24 = pipeline.text(mixed24)
    markers = ("not-a-record-line", "170000000,", "1500000000", "EU-WEST", "BOX-100",
               "x" * (B.NOTE_MAX + 1))
    leaked_markers = [m for m in markers if m in blob24 or m in text24]
    check("dirty content never enters export bytes or summary text", not leaked_markers,
          leaked_markers)
    check("mixed 60 good + 24 dirty keeps 60 / refuses 24",
          pipeline.summarize(mixed24)["accepted"] == 60
          and pipeline.summarize(mixed24)["rejected"] == 24)

    # Dirty rows must not move any conclusion: good-only batch vs same good
    # rows with the 18 dirty lines inserted in the middle.
    good342 = B.make_lines(1700 + 41, 342)
    clean_state = pipeline.build(good342, capacity=8)
    polluted_state = pipeline.build(lines_main, capacity=8)
    isolate_bad = 0
    for sp in specs36 + B.make_specs(1700 + 105, 12):
        if servers_of(pipeline.search(clean_state, sp)) != servers_of(
                pipeline.search(polluted_state, sp)):
            isolate_bad += 1
    check("rejected dirty rows do not leak into any answer", isolate_bad == 0, isolate_bad)

    # ============================================================ 5. refusals are whole
    probe = pipeline.build(B.make_lines(1700 + 22, 60), capacity=8)
    warm_specs = B.make_specs(1700 + 221, 4)
    for sp in warm_specs:
        pipeline.search(probe, sp)
    text_before = pipeline.text(probe)
    bytes_before = index.serialize(probe["index"])
    report_before = pipeline.summarize(probe)
    meter_before = probe["meter"].ops
    cache_before = dict(probe["cache"].stats())

    invalid_specs = [
        {B.ENTITY_KEY: B.REGIONS[0].upper(), "min_free": 0, "until": B.UNTIL_POINTS[2], "limit": 5},
        {B.ENTITY_KEY: B.REGIONS[0], "min_free": -1, "until": B.UNTIL_POINTS[2], "limit": 5},
        {B.ENTITY_KEY: B.REGIONS[0], "min_free": 65, "until": B.UNTIL_POINTS[2], "limit": 5},
        {B.ENTITY_KEY: B.REGIONS[0], "min_free": 0, "until": B.UNTIL_POINTS[2], "limit": 0},
        {B.ENTITY_KEY: B.REGIONS[0], "min_free": 0, "until": B.UNTIL_POINTS[2], "limit": 31},
        {B.ENTITY_KEY: B.REGIONS[0], "min_free": 0, "until": B.UNTIL_POINTS[2], "limit": True},
        {B.ENTITY_KEY: B.REGIONS[0], "min_free": 0, "until": B.UNTIL_POINTS[2], "limit": "5"},
        {B.ENTITY_KEY: "", "min_free": 0, "until": B.UNTIL_POINTS[2], "limit": 5},
        {B.ENTITY_KEY: 7, "min_free": 0, "until": B.UNTIL_POINTS[2], "limit": 5},
        {B.ENTITY_KEY: B.REGIONS[0], "min_free": 0, "until": "1900000000", "limit": 5},
        {B.ENTITY_KEY: B.REGIONS[0], "min_free": 0, "until": B.UNTIL_POINTS[2]},
        {B.ENTITY_KEY: B.REGIONS[0], "min_free": 0, "until": B.UNTIL_POINTS[2], "limit": 5, "extra": 1},
        "not a condition",
        None, 9, {},
        {B.ENTITY_KEY: B.REGIONS[0], "min_free": 0.0, "until": B.UNTIL_POINTS[2], "limit": 5},
        {B.ENTITY_KEY: B.REGIONS[0], "min_free": 0, "until": B.UNTIL_POINTS[2], "limit": 5.0},
    ]
    refused = 0
    reasons_seen = set()
    for bad in invalid_specs:
        try:
            ans = pipeline.search(probe, bad)
            if ans.get("ok") is False and isinstance(ans.get("reason"), str) and ans["reason"] \
                    and ans.get("hits") == []:
                refused += 1
                reasons_seen.add(ans["reason"])
        except Exception as exc:  # noqa: BLE001
            check("invalid spec did not raise: %r" % (bad,), False, repr(exc))
    check("all %d out-of-bounds conditions refused whole with a reason" % len(invalid_specs),
          refused == len(invalid_specs), (refused, len(invalid_specs), sorted(reasons_seen)))

    text_after = pipeline.text(probe)
    bytes_after = index.serialize(probe["index"])
    report_after = pipeline.summarize(probe)
    meter_after = probe["meter"].ops
    cache_after = dict(probe["cache"].stats())
    check("refusals leave summary text identical", text_before == text_after)
    check("refusals leave export bytes identical", bytes_before == bytes_after)
    check("refusals leave the summary report identical", report_before == report_after)
    check("refusals leave request/hit/reject/cache counters unchanged",
          report_after["requests"] == report_before["requests"]
          and report_after["hits"] == report_before["hits"]
          and report_after["rejected"] == report_before["rejected"]
          and report_after["cache_hits"] == report_before["cache_hits"]
          and report_after["cache_misses"] == report_before["cache_misses"]
          and cache_after == cache_before,
          (report_before, report_after, cache_before, cache_after))
    check("refusals leave the query meter untouched (%d -> %d)" % (meter_before, meter_after),
          meter_before == meter_after)

    check("validator accepts boundary limit=30 and floor=64",
          query.validate({B.ENTITY_KEY: B.REGIONS[0], "min_free": 64,
                          "until": B.UNTIL_POINTS[2], "limit": 30})[0])
    check("validator accepts limit=1 and floor=0",
          query.validate({B.ENTITY_KEY: B.REGIONS[0], "min_free": 0,
                          "until": 0, "limit": 1})[0])
    check("grammar-valid unknown region is a valid empty query (oracle caliber)",
          query.validate({B.ENTITY_KEY: "zz-zzzz", "min_free": 0,
                          "until": B.UNTIL_POINTS[2], "limit": 5})[0])

    # ============================================================ 6. cache matrix / ordering
    hot_specs = specs36 + B.make_specs(1700 + 777, 40) + [dict(s) for s in specs36[:10]]
    for cap in (0, 1, 3, 8):
        per_order = {}
        for order_name, sequence in (
            ("canonical", list(hot_specs)),
            ("reversed", list(reversed(hot_specs))),
        ):
            st = pipeline.build(lines_main, capacity=cap)
            answers = {}
            bad = 0
            size_bad = 0
            for sp in sequence:
                ans = pipeline.search(st, sp)
                if not ans["ok"]:
                    bad += 1
                    continue
                seq = servers_of(ans)
                if seq != want_servers(ref_main, sp):
                    bad += 1
                if st["cache"].stats()["size"] > cap:
                    size_bad += 1
                answers[json.dumps(sp, sort_keys=True)] = seq
            per_order[order_name] = answers
            check("cap=%d order=%s: every answer exact, cache bounded" % (cap, order_name),
                  bad == 0 and size_bad == 0, (bad, size_bad))
        shuffled = list(hot_specs)
        random.Random(20261212 + cap).shuffle(shuffled)
        st_sh = pipeline.build(lines_main, capacity=cap)
        sh_answers = {}
        sh_bad = 0
        for sp in shuffled:
            seq = servers_of(pipeline.search(st_sh, sp))
            if seq != want_servers(ref_main, sp):
                sh_bad += 1
            sh_answers[json.dumps(sp, sort_keys=True)] = seq
        check("cap=%d order=shuffled: every answer exact" % cap, sh_bad == 0, sh_bad)
        check("cap=%d: same question yields identical roster under all orders" % cap,
              per_order["canonical"] == per_order["reversed"] == sh_answers)

    shuffled_lines = list(lines_main)
    random.Random(2024).shuffle(shuffled_lines)
    shuffled_ref = B.parse_reference(shuffled_lines)
    shuffled_state = pipeline.build(shuffled_lines, capacity=3)
    shuffled_specs = B.make_specs(1700 + 303, 25)
    check("shuffled arrival arrangement still exact vs its own oracle",
          [servers_of(pipeline.search(shuffled_state, s)) for s in shuffled_specs]
          == [want_servers(shuffled_ref, s) for s in shuffled_specs])

    # ============================================================ 7. mutation isolation
    spec_mut = B.make_specs(1700 + 101, 36)[3]
    for cap in (0, 1, 3, 8):
        mutable = pipeline.build(lines_main, capacity=cap)
        handed = pipeline.search(mutable, spec_mut)["hits"]
        original_snapshot = json.dumps(handed, sort_keys=True)
        handed.clear()
        handed.append({"server": "box-999", "region": "zz-zzzz", "free": 0, "used": 64,
                       "last_at": 0, "mutant": True})
        again = pipeline.search(mutable, spec_mut)["hits"]
        check("cap=%d list add/clear cannot poison next answer" % cap,
              json.dumps(again, sort_keys=True) == original_snapshot
              and servers_of({"hits": again}) == want_servers(ref_main, spec_mut)
              and "box-999" not in servers_of({"hits": again}))
        first = pipeline.search(mutable, spec_mut)["hits"][0]
        original_name = first[B.SERVER_KEY]
        first["free"] = -1
        first["taint"] = 9999
        third = pipeline.search(mutable, spec_mut)["hits"]
        check("cap=%d hit-dict mutation cannot reach the shelf copy" % cap,
              third[0][B.SERVER_KEY] == original_name and third[0].get("taint") is None
              and third[0]["free"] >= 0)

    st_mut2 = pipeline.build(lines_main, capacity=6)
    sp_miss = B.make_specs(1700 + 777, 40)[7]
    miss_rows = pipeline.search(st_mut2, sp_miss)["hits"]
    for row in miss_rows:
        row["variant"] = "poison"
        row["free"] = -5
    check("miss-path caller mutation does not reach cached shelf",
          servers_of(pipeline.search(st_mut2, sp_miss)) == want_servers(ref_main, sp_miss))

    # ============================================================ 8. head relation
    head_bad = 0
    for sp in specs36:
        sp1 = {**sp, "limit": 1}
        sp5 = {**sp, "limit": 5}
        a1 = pipeline.search(state_main, sp1)["hits"]
        a5 = pipeline.search(state_main, sp5)["hits"]
        if a1 != a5[:1] or servers_of({"hits": a1}) != want_servers(ref_main, sp1) \
                or servers_of({"hits": a5}) != want_servers(ref_main, sp5):
            head_bad += 1
    check("limit=1 is exactly the head of limit=5 and both match reference", head_bad == 0, head_bad)

    shelf = cache_mod.Cache(6)
    direct_bad = 0
    for sp in specs36[:18]:
        sp2 = {**sp, "limit": 2}
        sp6 = {**sp, "limit": 6}
        r2 = query.run(state_main["index"], cache_mod.Cache(6), sp2)
        r6 = query.run(state_main["index"], cache_mod.Cache(6), sp6)
        if r2 != r6[:2] or r2 != B.reference_servers(ref_main, sp2) \
                or r6 != B.reference_servers(ref_main, sp6):
            direct_bad += 1
    check("direct query.run limit=2 equals head two of limit=6 and matches oracle",
          direct_bad == 0, direct_bad)

    # ============================================================ 9. export archive
    blob = index.serialize(state_main["index"])
    check("whole-package export <= 18931 bytes (%d)" % len(blob), len(blob) <= B.INDEX_BYTES_MAX)
    envelope = json.loads(blob.decode("utf-8"))
    check("export keeps ALC1 magic and carries no clock stamp",
          envelope.get("magic") == "ALC1" and "built_at" not in envelope
          and "time" not in envelope)
    check("serialize -> deserialize -> serialize is one bit identical",
          index.serialize(index.deserialize(blob)) == blob)

    live_for_rt = pipeline.build(lines_main, capacity=8)
    restored_state = pipeline.build(lines_main, capacity=8)
    restored_state["index"] = index.deserialize(blob)
    replay20 = B.make_specs(1700 + 404, 20)
    rt_bad = 0
    for sp in replay20:
        original = servers_of(pipeline.search(live_for_rt, sp))
        restored = servers_of(pipeline.search(restored_state, sp))
        wanted = want_servers(ref_main, sp)
        if original != restored or restored != wanted:
            rt_bad += 1
    check("20 queries after export restore: identical to live and to roster", rt_bad == 0, rt_bad)

    dup_a = pipeline.build(B.make_lines(1700 + 23, 200), capacity=8)
    dup_b = pipeline.build(B.make_lines(1700 + 23, 200), capacity=8)
    check("same batch twice: export bytes one-bit identical",
          index.serialize(dup_a["index"]) == index.serialize(dup_b["index"]))
    check("same batch twice: summary text one-bit identical",
          pipeline.text(dup_a) == pipeline.text(dup_b))
    check("ten rebuilds produce one unique export blob",
          len({index.serialize(pipeline.build(lines_main)["index"]) for _ in range(10)}) == 1)

    # Full query replay on two fresh states: footers (counters + cache tallies)
    # and exports must match exactly after the same workload.
    rep_a = pipeline.build(lines_main, capacity=8)
    rep_b = pipeline.build(lines_main, capacity=8)
    replay_seq = specs36 + B.make_specs(1700 + 405, 12)
    for sp in replay_seq:
        pipeline.search(rep_a, sp)
        pipeline.search(rep_b, sp)
    check("replayed workload: summaries identical",
          pipeline.summarize(rep_a) == pipeline.summarize(rep_b)
          and pipeline.text(rep_a) == pipeline.text(rep_b))
    check("replayed workload: answers identical round to round",
          [servers_of(pipeline.search(rep_a, sp)) for sp in specs36[:8]]
          == [servers_of(pipeline.search(rep_b, sp)) for sp in specs36[:8]])

    # ============================================================ 10. memory
    memory_lines = B.batch_with_rejects(1700 + 72, B.LARGE_CORPUS, B.LARGE_BAD)
    memory_specs = B.make_specs(1700 + 202, B.LARGE_QUERIES)
    peaks = []
    for _ in range(3):
        gc.collect()
        tracemalloc.start()
        try:
            memory_state = pipeline.build(memory_lines, capacity=B.CAPACITY)
            for sp in memory_specs[:100]:
                pipeline.search(memory_state, sp)
            peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
    check("10x peak memory <= %d (%s)" % (B.LARGE_MEMORY_MAX, peaks),
          max(peaks) <= B.LARGE_MEMORY_MAX, peaks)

    # ============================================================ 11. shipped bench all targets
    bench_failures = []
    measured = B.rows()
    for name, value, op, limit in measured:
        ok = value <= limit if op == "<=" else (value >= limit if op == ">=" else value == limit)
        if not ok:
            bench_failures.append((name, value, op, limit))
    check("tools/bench.py every target passes (%d rows)" % len(measured), not bench_failures,
          bench_failures)

    print("\n==== %d clause checks, %d failures ====" % (CHECKS, len(FAILS)))
    for name, detail in FAILS:
        print("FAILED:", name, "::", str(detail)[:300])
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
