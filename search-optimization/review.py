# /// script
# requires-python = ">=3.11"
# dependencies = ["databricks-sdk>=0.100", "databricks-sql-connector>=4.0"]
# ///
"""Checks requested in review.

  prefilter  does a word filter in front of a case-insensitive regex lose matches? Compares row ids in both directions.
  paired     1.5 billion rows, indexed table against a shallow clone of the same files without the index, interleaved
"""
import argparse
import re
import statistics

import bench
import scenarios as s

RX = r"(?i)-NonInterac(\\s|$)"
FORMS = [("exact", "'x -NonInterac Text'"), ("upper case", "'x -NONINTERAC Text'"), ("lower case", "'x -noninterac Text'"),
         ("tab", "concat('x -NonInterac', char(9), 'Text')"), ("upper, tab", "concat('x -NONINTERAC', char(9), 'Text')"),
         ("end of text", "'x -NonInterac'"), ("upper, end", "'x -NONINTERAC'"), ("longer word", "'x -NonInteractive Text'"),
         ("no dash", "'x NonInterac Text'"), ("unrelated", "'x Text'")]
OLD, NEW = "search_word(message, 'NonInterac')", "search_word(message, 'NonInterac', case => 'insensitive')"


def prefilter(db, a):
    src = "(VALUES " + ", ".join(f"({i}, {e})" for i, (_, e) in enumerate(FORMS)) + ") AS v(id, message)"
    ids = lambda t, p: {r["id"] for r in db.q(f"SELECT id FROM {t} WHERE {p}")}
    name = lambda x: [FORMS[i][0] for i in sorted(x)]
    want = ids(src, f"message RLIKE '{RX}'")
    print("regex alone:", name(want))
    for label, f in (("case-sensitive filter", OLD), ("insensitive filter", NEW)):
        got = ids(src, f"{f} AND message RLIKE '{RX}'")
        rec = {"filter": label, "lost": name(want - got), "added": name(got - want)}
        bench.save("review_prefilter", rec); print(rec)
    t = db.t("large")
    want, got = ids(t, f"message RLIKE '{RX}'"), ids(t, f"{NEW} AND message RLIKE '{RX}'")
    rec = {"filter": "insensitive filter, 1.5 billion rows", "matches": len(want), "lost": len(want - got), "added": len(got - want)}
    bench.save("review_prefilter", rec); print(rec)


def paired(db, a):
    idx, plain = db.t("large"), db.t("large_noindex")
    db.q(f"CREATE TABLE IF NOT EXISTS {plain} SHALLOW CLONE {idx}")
    plans = {t: "search_index_" in str(db.q(f"EXPLAIN SELECT count(*) FROM {t} WHERE {NEW}")) for t in (idx, plain)}
    print("index scan in plan:", list(plans.values())); assert list(plans.values()) == [True, False]
    U = "7d3f0c52-9b1e-4e6a-8f27-5a90c1d4be36"
    cases = {"absent": ("search_word(message, 'mimikatz')", 0), "attack word": (OLD, 5), "uuid": (f"search_substring(message, '{U}')", 1),
             "incident LIKE": ("message LIKE '%zqtimeout%'", 50), "common": ("search_word(message, 'requests')", 226786332),
             "regex only": (f"message RLIKE '{RX}'", 5), "regex + insensitive word": (f"{NEW} AND message RLIKE '{RX}'", 5)}
    ways = {(q, w): f"SELECT count(*) AS hits, max(event_date) AS last FROM {t} WHERE {p}"
            for q, (p, _) in cases.items() for w, t in (("no index", plain), ("index", idx))}
    s.bench_ways(db, "review_paired", ways, a.repeat, {q: e for q, (_, e) in cases.items()})


p = argparse.ArgumentParser(description=__doc__)
p.add_argument("step", choices=["prefilter", "paired"])
for o in ("--profile", "--warehouse", "--catalog", "--schema"):
    p.add_argument(o, required=True)
p.add_argument("--repeat", type=int, default=3)
a = p.parse_args()
db = bench.Db(a)
{"prefilter": prefilter, "paired": paired}[a.step](db, a)
db.con.close()
