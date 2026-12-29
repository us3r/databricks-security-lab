# /// script
# requires-python = ">=3.11"
# dependencies = ["databricks-sdk>=0.100", "databricks-sql-connector>=4.0"]
# ///
"""Find real rare values in the LANL day three ways: parsed column, index on one field, index on the raw log.

--untouched-fields leaves so_lanl_fields unqueried, to see whether searching a table affects its index build.
"""
import argparse
import statistics
import time

import bench

p = argparse.ArgumentParser(description=__doc__)
for o in ("--profile", "--warehouse", "--catalog", "--schema"):
    p.add_argument(o, required=True)
p.add_argument("--repeat", type=int, default=3)
p.add_argument("--untouched-fields", action="store_true")
a = p.parse_args()
db = bench.Db(a)
base, srch, flds = db.t("lanl_base"), db.t("lanl_search"), db.t("lanl_fields")

# Deterministic choice: first name in alphabetical order with the wanted number of files or events.
names = db.q(f"SELECT process_name AS v, count(*) AS n, count(DISTINCT _metadata.file_path) AS files FROM {base} "
             "WHERE process_name RLIKE '^[A-Za-z0-9]{5,}[.]exe$' GROUP BY 1 ORDER BY 1")
pick = lambda f: next(r for r in names if f(r))
needles = {"1 event": pick(lambda r: r["n"] == 1), "4 files": pick(lambda r: r["files"] == 4),
           "all files": max(names, key=lambda r: r["n"]), "absent": {"v": "Proc000000.exe", "n": 0, "files": 0}}
assert not any(r["v"] == "Proc000000.exe" for r in names)

recs = []
for label, r in needles.items():
    v = r["v"]
    ways = {"base: process_name = ": (base, f"process_name = '{v}'"),
            "base: search_word(message)": (base, f"search_word(message, '{v}')"),
            "search: search_word(message)": (srch, f"search_word(message, '{v}')"),
            "base: search_substring(message)": (base, f"search_substring(message, '{v}')"),
            "search: search_substring(message)": (srch, f"search_substring(message, '{v}')")}
    if not a.untouched_fields:
        ways["fields: process_name = "] = (flds, f"process_name = '{v}'")
        ways["fields: search_word(process_name)"] = (flds, f"search_word(process_name, '{v}')")
    for i in range(a.repeat):
        for w, (t, pred) in (list(ways.items()) if i % 2 == 0 else list(ways.items())[::-1]):
            hits = db.q(f"SELECT count(*) AS hits, max(event_time) AS last FROM {t} WHERE {pred}")[0]["hits"]
            recs.append({"needle": label, "value": v, "events": r["n"], "files_with_hits": r["files"], "way": w,
                         "hits": hits, "statement_id": db.last_id})
m = db.metrics([r["statement_id"] for r in recs])
run = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
for r in recs:
    r.update(m[r["statement_id"]], run=run)
    bench.save("lanl_bench", r)
print(f"run {run} UTC\n| Needle | Way | Hits | Files read | Total ms | MB read |\n|---|---|---|---|---|---|")
for label, w in dict.fromkeys((r["needle"], r["way"]) for r in recs):
    x = [r for r in recs if (r["needle"], r["way"]) == (label, w)]
    med = lambda f: statistics.median(f(r) for r in x)
    print(f"| {label} ({x[0]['value']}, {x[0]['events']} events, {x[0]['files_with_hits']} files) | {w} | {x[0]['hits']} | "
          f"{med(lambda r: r['read_files'] or 0):.0f} | {med(lambda r: r['exec_ms'] + (r['compile_ms'] or 0)):.0f} | {med(lambda r: (r['read_bytes'] or 0) / 1e6):.0f} |")
db.con.close()
