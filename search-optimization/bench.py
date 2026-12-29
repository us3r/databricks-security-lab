# /// script
# requires-python = ">=3.11"
# dependencies = ["databricks-sdk>=0.100", "databricks-sql-connector>=4.0"]
# ///
"""Search Optimization on security logs: setup, benchmark, freshness and governance tests.

Every step needs explicit --profile, --warehouse, --catalog and --schema.
It only creates and drops objects named so_*.
"""
import argparse
import json
import re
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import workload as w

OUT = Path(__file__).parent / "results"
IDENT = re.compile(r"^[A-Za-z0-9_-]+$")


class Db:
    def __init__(self, a):
        from databricks import sql
        from databricks.sdk import WorkspaceClient
        for v in (a.catalog, a.schema):
            if not IDENT.match(v):
                raise SystemExit(f"unsupported identifier: {v}")
        self.ns = f"`{a.catalog}`.`{a.schema}`"
        self.ws = WorkspaceClient(profile=a.profile)
        cfg = self.ws.config
        self.con = sql.connect(
            server_hostname=cfg.host.removeprefix("https://").rstrip("/"),
            http_path=f"/sql/1.0/warehouses/{a.warehouse}",
            credentials_provider=lambda: cfg.authenticate,
        )
        self.q("SET use_cached_result = false")

    def t(self, name):
        return f"{self.ns}.so_{name}"

    def q(self, text):
        with self.con.cursor() as c:
            c.execute(text)
            rows = [r.asDict() for r in c.fetchall()] if c.description else []
            self.last_id = c.query_id
            return rows

    def attempt(self, text):
        """Run a statement that may fail; return (ok, first line of the error)."""
        try:
            self.q(text)
            return True, ""
        except Exception as e:
            return False, str(e).splitlines()[0][:400]

    def metrics(self, ids):
        """Metrics for many statements at once. Query history can lag behind the queries."""
        from databricks.sdk.service.sql import QueryFilter
        found, deadline = {}, time.time() + 120
        while True:
            missing = [i for i in ids if i not in found]
            for k in range(0, len(missing), 50):
                res = self.ws.query_history.list(filter_by=QueryFilter(statement_ids=missing[k:k + 50]),
                                                 include_metrics=True, max_results=100)
                for item in res.res or []:
                    m = item.metrics
                    if m and item.is_final and m.execution_time_ms is not None:
                        found[item.query_id] = {
                            "exec_ms": m.execution_time_ms, "compile_ms": m.compilation_time_ms,
                            "task_ms": m.task_total_time_ms, "read_files": m.read_files_count,
                            "pruned_files": m.pruned_files_count, "read_bytes": m.read_bytes,
                            "io_cache_bytes": m.read_cache_bytes, "result_cache": m.result_from_cache,
                        }
            if all(i in found for i in ids):
                return found
            if time.time() > deadline:
                raise SystemExit(f"no metrics for {len([i for i in ids if i not in found])} statement(s)")
            time.sleep(2)

    def num_files(self, table):
        d = self.q(f"DESCRIBE DETAIL {table}")[0]
        return {"files": d["numFiles"], "bytes": d["sizeInBytes"]}

    def indexes(self, table):
        """Interactive use only: the docs say the '# Indexes' format is not stable."""
        names, inside = [], False
        for r in self.q(f"DESCRIBE TABLE EXTENDED {table}"):
            k = (r["col_name"] or "").strip()
            if k.startswith("#"):
                inside = k == "# Indexes"
            elif inside and k:
                names.append(k)
        return {n: [p for p in self.q(f"DESCRIBE INDEX {self.ns}.`{n}`") if "Created By" not in p.values()]
                for n in names}


def save(name, rec):
    OUT.mkdir(exist_ok=True)
    rec = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **rec}
    with (OUT / f"{name}.jsonl").open("a") as f:
        f.write(json.dumps(rec, default=str) + "\n")


def check(db, a):
    ok, err = db.attempt("SELECT search_substring('a needle', 'needle'), search_word('src=203.0.113.7:443', '203.0.113.7')")
    print("search functions:", "OK" if ok else f"MISSING - {err}")
    ok, err = db.attempt("SELECT search_ip('src=203.0.113.7', '203.0.113.7')")
    print("search_ip (Beta):", "OK" if ok else f"MISSING - {err}")
    print("version:", db.q("SELECT current_version() AS v")[0]["v"])
    rows = db.q(f"DESCRIBE SCHEMA EXTENDED {db.ns}")
    po = [r for r in rows if "predictive" in str(r).lower()]
    print("predictive optimization:", po or "not reported - verify before 'enable'")


def setup(db, a):
    w.check_rows(a.rows)
    base, srch = db.t("base"), db.t("search")
    # CREATE TABLE without OR REPLACE: never overwrite an earlier run by accident.
    db.q(f"CREATE TABLE {base} CLUSTER BY (event_time) TBLPROPERTIES ("
         f"delta.enableRowTracking = true, 'so.rows' = '{a.rows}') AS {w.generator_sql(a.rows)}")
    db.q(f"OPTIMIZE {base}")
    db.q(f"CREATE TABLE {srch} DEEP CLONE {base}")
    iocs = [w.IOC_IP, w.BURST_IP] + [f"192.0.2.{i}" for i in range(1, 49)]
    db.q(f"CREATE TABLE {db.t('iocs')} AS SELECT explode(array({', '.join(repr(i) for i in iocs)})) AS ioc")
    for t in (base, srch):
        print(t, db.num_files(t))


def enable(db, a):
    for mode in ("SUBSTRING", "WORD"):
        db.q(f"ALTER TABLE {db.t('search')} ALTER COLUMN message ENABLE SEARCH OPTIMIZATION {mode}")
        save("index", {"event": "enabled", "mode": mode})
    print("Enabled. Building runs in the background: use 'status' until staleness is 0.")


def status(db, a):
    idx = db.indexes(db.t("search"))
    if not idx:
        print("No index listed yet.")
    for name, props in idx.items():
        print(f"\n{name}")
        for p in props:
            print("  ", " | ".join(str(v) for v in p.values()))
        save("index", {"event": "status", "index": name, "props": props})


def rows_of(db):
    p = db.q(f"SHOW TBLPROPERTIES {db.t('base')} ('so.rows')")[0]
    return int(p["value"])


def measure(db, text):
    hits = db.q(text)[0]["hits"]
    return {"hits": hits, "statement_id": db.last_id, **db.metrics([db.last_id])[db.last_id]}


def run(db, a):
    n = rows_of(db)
    tables = {"base": db.t("base"), "search": db.t("search")}
    todo = [(c.name, c.expected, lambda t, c=c: w.case_sql(t, c)) for c in w.cases(n)]
    if a.include_join:
        todo.append(("ioc_table_join", None, lambda t: w.ioc_join_sql(t, db.t("iocs"))))
    label = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    sizes = {k: db.num_files(t) for k, t in tables.items()}
    for t in tables.values():   # warm both tables, so the disk cache favours neither
        db.q(f"SELECT max(length(message)) FROM {t}")
    recs = []   # queries run one at a time, so they do not slow each other down
    for name, expected, make in todo:
        for i in range(a.repeat):
            for arm in (list(tables) if i % 2 == 0 else list(tables)[::-1]):
                hits = db.q(make(tables[arm]))[0]["hits"]
                recs.append({"run": label, "rows": n, "case": name, "arm": arm, "i": i, "expected": expected,
                             "table": sizes[arm], "hits": hits, "statement_id": db.last_id})
    metrics = db.metrics([r["statement_id"] for r in recs])
    for r in recs:
        r.update(metrics[r["statement_id"]])
        save("bench", r)
    print(summarize(recs))


def freshness(db, a):
    """Append rows, search at once: correct result, but how much is scanned?"""
    q = f"SELECT count(*) AS hits FROM {{t}} WHERE search_word(message, '{w.FRESH_IP}')"
    t = db.t("search")
    before = measure(db, q.format(t=t))
    db.q(f"INSERT INTO {t} SELECT id + 1000000000000, timestampadd(DAY, {w.DAYS}, TIMESTAMP'{w.START}'), 'firewall', "
         f"concat('action=allow dst={w.FRESH_IP}:443 bytes=', id) FROM range(10)")
    t0 = time.time()
    while True:
        m = measure(db, q.format(t=t))
        el = round(time.time() - t0)
        save("freshness", {"after_s": el, "before": before, "now": m, "index": db.indexes(t)})
        print(f"+{el}s hits={m['hits']} read_files={m['read_files']} exec={m['exec_ms']}ms (before insert: {before['read_files']} files)")
        if el >= a.watch_minutes * 60:
            break
        time.sleep(120)


def governance(db, a):
    """Check the documented row filter behaviour, and the dynamic view side channel."""
    opt, flt, fn, view = db.t("gov_opt"), db.t("gov_filtered"), db.t("allow_all"), db.t("view")
    make = ("CREATE OR REPLACE TABLE {} CLUSTER BY (event_time) TBLPROPERTIES (delta.enableRowTracking = true) "
            f"AS SELECT * FROM {db.t('base')} LIMIT 10000")
    db.q(make.format(opt)); db.q(make.format(flt))
    db.q(f"CREATE OR REPLACE FUNCTION {fn}(s STRING) RETURNS BOOLEAN RETURN true")
    db.q(f"ALTER TABLE {opt} ALTER COLUMN message ENABLE SEARCH OPTIMIZATION")
    db.q(f"ALTER TABLE {flt} SET ROW FILTER {fn} ON (log_source)")
    for name, text in {
        "row filter on optimized table": f"ALTER TABLE {opt} SET ROW FILTER {fn} ON (log_source)",
        "search optimization on filtered table": f"ALTER TABLE {flt} ALTER COLUMN message ENABLE SEARCH OPTIMIZATION",
    }.items():
        ok, err = db.attempt(text)
        save("governance", {"test": name, "succeeded": ok, "error": err})
        print(f"{name}: {'SUCCEEDED (docs say it fails)' if ok else 'failed as documented'} {err}")
    # The view hides the 'restricted' rows. Does files-read still reveal them?
    db.q(f"CREATE OR REPLACE VIEW {view} AS SELECT * FROM {db.t('search')} "
         "WHERE log_source <> 'restricted' OR is_account_group_member('so_nobody')")
    for label, ip in {"hidden": w.BURST_IP, "absent": w.ABSENT_IP}.items():
        m = measure(db, f"SELECT count(*) AS hits FROM {view} WHERE search_word(message, '{ip}')")
        save("governance", {"test": f"view side channel: {label}", **m})
        print(f"view, {label} term: hits={m['hits']} read_files={m['read_files']}")


def summarize(recs):
    """Markdown table from the newest run in bench.jsonl."""
    last = max(r["run"] for r in recs)
    recs = [r for r in recs if r["run"] == last]
    med = lambda rs, k: statistics.median(r[k] or 0 for r in rs)
    # The index is searched while the query compiles, so execution time alone flatters it.
    total = lambda rs: statistics.median(r["exec_ms"] + (r["compile_ms"] or 0) for r in rs)
    out = [f"Run {last}, {recs[0]['rows']:,} rows, medians, ms = compile + execute", "",
           "| Case | Hits | Base ms | Search ms | Speedup | Compile ms base/search | Base files | Search files | Correct |",
           "|---|---|---|---|---|---|---|---|---|"]
    for case in dict.fromkeys(r["case"] for r in recs):
        b = [r for r in recs if r["case"] == case and r["arm"] == "base"]
        s = [r for r in recs if r["case"] == case and r["arm"] == "search"]
        if not b or not s:
            continue
        hits = {r["hits"] for r in b + s}
        exp = b[0]["expected"]
        ok = len(hits) == 1 and (exp is None or hits == {exp})
        cached = any(r["result_cache"] for r in b + s)
        bm, sm = total(b), total(s)
        out.append(f"| {case} | {'/'.join(map(str, sorted(hits)))} | {bm:.0f} | {sm:.0f} | {bm / max(sm, 1):.1f}x "
                   f"| {med(b, 'compile_ms'):.0f}/{med(s, 'compile_ms'):.0f} | {med(b, 'read_files'):.0f} | {med(s, 'read_files'):.0f} | {'yes' if ok else 'NO'}{' (result cache!)' if cached else ''} |")
    return "\n".join(out)


def report(a):
    text = summarize([json.loads(x) for x in (OUT / "bench.jsonl").read_text().splitlines()])
    (OUT / "report.md").write_text(text + "\n")
    print(text)


def cleanup(db, a):
    db.q(f"DROP VIEW IF EXISTS {db.t('view')}")
    for t in ("search", "base", "iocs", "gov_opt", "gov_filtered"):
        db.q(f"DROP TABLE IF EXISTS {db.t(t)}")
    db.q(f"DROP FUNCTION IF EXISTS {db.t('allow_all')}")
    print("Dropped so_* objects.")


STEPS = {f.__name__: f for f in (check, setup, enable, status, run, freshness, governance, cleanup)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="step", required=True)
    for name in STEPS:
        s = sub.add_parser(name)
        for o in ("--profile", "--warehouse", "--catalog", "--schema"):
            s.add_argument(o, required=True)
        if name == "setup":
            s.add_argument("--rows", type=int, default=1_000_000)
        if name == "run":
            s.add_argument("--repeat", type=int, default=5)
            s.add_argument("--include-join", action="store_true", help="50 IOCs joined to every row: slow")
        if name == "freshness":
            s.add_argument("--watch-minutes", type=int, default=0)
    sub.add_parser("report")
    a = p.parse_args()
    if a.step == "report":
        return report(a)
    db = Db(a)
    try:
        STEPS[a.step](db, a)
    finally:
        db.con.close()


if __name__ == "__main__":
    main()
