# /// script
# requires-python = ">=3.11"
# dependencies = ["databricks-sdk>=0.100", "databricks-sql-connector>=4.0"]
# ///
"""Larger scale: 1.5 billion rows copied from samples.tpch_sf1000.orders (3 columns), with 56 planted rows.

The comments are generated from a small vocabulary, so this shows scale, not realistic text.
One table only: measure without the index, enable it, measure again.
Steps: sample, setup, run (--label before|after), enable, status
"""
import argparse
import json
import time

import bench
import scenarios as s

UUID = "7d3f0c52-9b1e-4e6a-8f27-5a90c1d4be36"
ATTACK = f"powershell.exe {s.ATTACK_TEXT} RwBlAHQA"
SRC = "samples.tpch_sf1000.orders"
PLANTED = " UNION ALL ".join(
    [f"SELECT -{i + 1}, DATE'199{i + 3}-0{i + 2}-15', '{ATTACK}'" for i in range(5)]
    + [f"SELECT -10, DATE'1996-05-05', 'request {UUID} failed'",
       "SELECT -100 - id, DATE'1997-03-03', concat('gateway zqtimeout after ', id, ' ms') FROM range(50)"])
CASES = {  # name: (predicate, expected hits)
    "never seen, search_word": ("search_word(message, 'mimikatz')", 0),
    "attack on 5 days, search_word": (f"search_word(message, '{s.ATTACK_WORD}')", 5),
    "attack on 5 days, search_substring": (f"search_substring(message, '{s.ATTACK_TEXT}')", 5),
    "one UUID, search_substring": (f"search_substring(message, '{UUID}')", 1),
    "one-day incident, LIKE": ("message LIKE '%zqtimeout%'", 50),
    "common word, search_word": ("search_word(message, 'requests')", None),
    "regex only": (r"message RLIKE '(?i)-NonInterac(\\s|$)'", 5),
    # Not a safe prefilter: search_word is case-sensitive, the regex is not. See review.py for the corrected one.
    "regex + search_word": (rf"search_word(message, '{s.ATTACK_WORD}') AND message RLIKE '(?i)-NonInterac(\\s|$)'", 5),
}


def sample(db, a):
    print(db.q(f"SELECT * FROM (SELECT o_orderkey AS id, o_orderdate AS event_date, o_comment AS message FROM {SRC} LIMIT 3)"))
    print("planted:", db.q("SELECT " + ", ".join(f"count_if({p}) AS c{i}" for i, (p, _) in enumerate(CASES.values()))
                           + f" FROM ({PLANTED}) AS v(id, event_date, message)")[0], [e for _, e in CASES.values()])


def setup(db, a):
    t, t0 = db.t("large"), time.time()
    db.q(f"CREATE TABLE {t} CLUSTER BY (event_date) TBLPROPERTIES (delta.enableRowTracking = true) AS "
         f"SELECT o_orderkey AS id, o_orderdate AS event_date, o_comment AS message FROM {SRC} UNION ALL {PLANTED}")
    db.q(f"OPTIMIZE {t}")
    rec = {"event": "created", "seconds": round(time.time() - t0), "size": db.num_files(t),
           **db.q(f"SELECT count(*) AS n_rows, sum(length(message)) AS chars FROM {t}")[0]}
    bench.save("large_index", rec)
    print(json.dumps(rec, default=str))


def run(db, a):
    ways = {(n, a.label): f"SELECT count(*) AS hits, max(event_date) AS last FROM {db.t('large')} WHERE {p}" for n, (p, _) in CASES.items()}
    s.bench_ways(db, "large_bench", ways, a.repeat, {n: e for n, (_, e) in CASES.items()})


def enable(db, a):
    for mode in ("SUBSTRING", "WORD"):
        db.q(f"ALTER TABLE {db.t('large')} ALTER COLUMN message ENABLE SEARCH OPTIMIZATION {mode}")
    bench.save("large_index", {"event": "enabled"})
    print("enabled", time.strftime("%H:%M:%S", time.gmtime()))


def status(db, a):
    idx = {}
    for name, props in db.indexes(db.t("large")).items():
        v = {list(p.values())[0]: list(p.values())[1] for p in props}
        idx["WORD" if "_split_" in name else "SUBSTRING"] = {k: v.get(k) for k in ("Size", "Staleness Percentage")}
    bench.save("large_index", {"event": "status", "index": idx})
    print(time.strftime("%H:%M:%S", time.gmtime()), "large", idx)


p = argparse.ArgumentParser(description=__doc__)
p.add_argument("step", choices=["sample", "setup", "run", "enable", "status"])
for o in ("--profile", "--warehouse", "--catalog", "--schema"):
    p.add_argument(o, required=True)
p.add_argument("--repeat", type=int, default=3)
p.add_argument("--label", choices=["before", "after"], default="before")
a = p.parse_args()
db = bench.Db(a)
{"sample": sample, "setup": setup, "run": run, "enable": enable, "status": status}[a.step](db, a)
db.con.close()
