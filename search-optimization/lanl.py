# /// script
# requires-python = ">=3.11"
# dependencies = ["databricks-sdk>=0.100", "databricks-sql-connector>=4.0"]
# ///
"""Same test on real logs: LANL Unified Host and Network Data Set, Windows events (public domain).

https://csr.lanl.gov/data/2017/  Every event is parsed into typed Delta columns.
  so_lanl_base     parsed columns + raw JSON in `message`, no index
  so_lanl_search   the same files, SUBSTRING and WORD on `message` (index the whole log)
  so_lanl_fields   parsed columns only, WORD on `process_name` (index one field)
"""
import argparse
import json
import time
from datetime import timezone

import bench

# JSON key -> (column, type). These are all 21 keys in the data set.
FIELDS = {
    "EventID": ("event_id", "INT"), "LogHost": ("log_host", "STRING"), "UserName": ("user_name", "STRING"),
    "DomainName": ("domain_name", "STRING"), "LogonID": ("logon_id", "STRING"), "LogonType": ("logon_type", "INT"),
    "LogonTypeDescription": ("logon_type_desc", "STRING"), "AuthenticationPackage": ("auth_package", "STRING"),
    "Source": ("source_host", "STRING"), "Destination": ("destination_host", "STRING"),
    "SubjectUserName": ("subject_user_name", "STRING"), "SubjectDomainName": ("subject_domain_name", "STRING"),
    "SubjectLogonID": ("subject_logon_id", "STRING"), "ProcessName": ("process_name", "STRING"),
    "ProcessID": ("process_id", "STRING"), "ParentProcessName": ("parent_process_name", "STRING"),
    "ParentProcessID": ("parent_process_id", "STRING"), "ServiceName": ("service_name", "STRING"),
    "Status": ("status", "STRING"), "FailureReason": ("failure_reason", "STRING"),
}
START = 1483228800   # The data set has no real dates, only seconds. Counted here from 2017-01-01.


def parse_sql(source):
    """SELECT with typed columns; `source` must have the JSON line in `value`."""
    schema = ", ".join(["Time BIGINT"] + [f"{k} {t}" for k, (_, t) in FIELDS.items()])
    cols = ", ".join(f"j.{k} AS {c}" for k, (c, _) in FIELDS.items())
    return (f"SELECT timestamp_seconds({START} + j.Time) AS event_time, {cols}, value AS message "
            f"FROM (SELECT value, from_json(value, '{schema}') AS j FROM {source})")


def check(db, a):
    """Parse real lines from the local file on the warehouse and compare every field with Python."""
    from pathlib import Path
    lines = Path(a.sample).read_text().splitlines()
    seen, picked = set(), []
    for x in lines:   # a few lines per event type, so every field is covered
        key = json.loads(x)["EventID"]
        if sum(1 for k in seen if k[0] == key) < 5:
            seen.add((key, len(picked)))
            picked.append(x)
    values = ", ".join("('" + x.replace("\\", "\\\\").replace("'", "\\'") + "')" for x in picked)
    rows = {r["message"]: r for r in db.q(parse_sql(f"(VALUES {values} AS v(value))"))}
    bad = 0
    for x in picked:
        src, got = json.loads(x), rows[x]
        for k, (c, t) in FIELDS.items():
            want = src.get(k)
            want = int(want) if want is not None and t == "INT" else want
            if got[c] != want:
                bad += 1
                print("MISMATCH", k, repr(want), repr(got[c]))
        unknown = set(src) - set(FIELDS) - {"Time"}
        if unknown or got["event_time"].replace(tzinfo=timezone.utc).timestamp() != START + src["Time"]:
            bad += 1
            print("BAD ROW", unknown, got["event_time"])
    covered = {k for x in picked for k in json.loads(x)} - {"Time"}
    print(f"{len(picked)} lines, {len(covered)} of {len(FIELDS)} fields covered, {bad} mismatches")


def load(db, a):
    base, srch, flds = db.t("lanl_base"), db.t("lanl_search"), db.t("lanl_fields")
    props = "CLUSTER BY (event_time) TBLPROPERTIES (delta.enableRowTracking = true)"
    t0 = time.time()
    source = f"read_files('/Volumes/{a.catalog}/{a.schema}/so_files/lanl', format => 'text')"
    db.q(f"CREATE TABLE {base} {props} AS {parse_sql(source)}")
    db.q(f"OPTIMIZE {base}")
    db.q(f"CREATE TABLE {srch} DEEP CLONE {base}")
    db.q(f"CREATE TABLE {flds} {props} AS SELECT * EXCEPT (message) FROM {base}")
    db.q(f"OPTIMIZE {flds}")
    for t, col, mode in ((srch, "message", "SUBSTRING"), (srch, "message", "WORD"), (flds, "process_name", "WORD")):
        db.q(f"ALTER TABLE {t} ALTER COLUMN {col} ENABLE SEARCH OPTIMIZATION {mode}")
    stats = db.q(f"SELECT count(*) AS n_rows, count(event_time) AS parsed_time, count(event_id) AS parsed_id, "
                 f"count(DISTINCT log_host) AS hosts, count(DISTINCT process_name) AS processes, "
                 f"sum(length(message)) AS raw_chars FROM {base}")[0]
    # Counted in the downloaded file with Python, to confirm that nothing was lost in the load.
    ok = (stats["n_rows"], stats["parsed_time"], stats["parsed_id"], stats["hosts"], stats["processes"]) == (
        66352868, 66352868, 66352868, 10153, 6101)
    rec = {"event": "loaded", "seconds": round(time.time() - t0), "matches_local_file": ok, **stats,
           "sizes": {n: db.num_files(t) for n, t in (("base", base), ("search", srch), ("fields", flds))}}
    bench.save("lanl", rec)
    print(json.dumps(rec, default=str, indent=1))


def status(db, a):
    for t in ("lanl_search", "lanl_fields"):
        size = db.num_files(db.t(t))
        idx = {}
        for name, props in db.indexes(db.t(t)).items():
            v = {list(p.values())[0]: list(p.values())[1] for p in props}
            idx["WORD" if "_split_" in name else "SUBSTRING"] = {k: v.get(k) for k in ("Size", "Staleness Percentage")}
        bench.save("lanl", {"event": "status", "name": t, "table": size, "index": idx})
        print(time.strftime("%H:%M:%S", time.gmtime()), t, size, idx)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("step", choices=["check", "load", "status"])
    for o in ("--profile", "--warehouse", "--catalog", "--schema"):
        p.add_argument(o, required=True)
    p.add_argument("--sample", help="local file with JSON lines, for 'check'")
    a = p.parse_args()
    db = bench.Db(a)
    try:
        {"check": check, "load": load, "status": status}[a.step](db, a)
    finally:
        db.con.close()


if __name__ == "__main__":
    main()
