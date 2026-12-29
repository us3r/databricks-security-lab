# /// script
# requires-python = ">=3.11"
# dependencies = ["databricks-sdk>=0.100", "databricks-sql-connector>=4.0"]
# ///
"""Runs http_ioc.sql on hand-written events. Creates no tables."""
import argparse
from pathlib import Path

import bench

IOC, OTHER, NEAR = "203.0.113.7", "198.51.100.5", "203.0.113.70"
SRC, DST, XFF = "src_endpoint.ip", "dst_endpoint.ip", "http_request.x_forwarded_for"
PATH, QUERY = "http_request.url.path", "http_request.url.query_string"
# (source, destination, x_forwarded_for, path, query string)
TEN = [(IOC, OTHER, None, "/", "q=1"), (OTHER, IOC, None, "/", None), (OTHER, OTHER, [IOC, "10.0.0.1"], "/", None),
       (OTHER, OTHER, None, f"/proxy/{IOC}/a", None), (OTHER, OTHER, None, "/f", f"url=http://{IOC}/x"),
       (OTHER, OTHER, None, "/f", "url=http%3A%2F%2F203.0.113.7%2Fx"), (OTHER, OTHER, None, "/f", f"ip={NEAR}"),
       (OTHER, OTHER, None, None, None), (OTHER, OTHER, None, "/f", f"p=100%&ip={IOC}"), (NEAR, OTHER, ["203.0.113.71"], "/", None)]
TESTS = {
    "ten events": (TEN, {SRC: 1, DST: 1, XFF: 1, PATH: 1, QUERY: 3}),
    "same address twice in the query string": ([(OTHER, IOC, None, "/", f"a={IOC}&b={IOC}"), (OTHER, NEAR, None, "/", f"a={IOC}")], {QUERY: 2, DST: 1}),
    "same address twice in X-Forwarded-For": ([(OTHER, OTHER, [IOC, IOC], "/", None)], {XFF: 1}),
}


def text(v):
    return "CAST(NULL AS STRING)" if v is None else f"'{v}'"


def event(src, dst, xff, path, query):
    xff = "CAST(NULL AS ARRAY<STRING>)" if xff is None else f"array({', '.join(map(text, xff))})"
    return (f"SELECT current_timestamp() AS time, named_struct('ip', {text(src)}) AS src_endpoint, named_struct('ip', {text(dst)}) AS dst_endpoint, "
            f"named_struct('x_forwarded_for', {xff}, 'url', named_struct('path', {text(path)}, 'query_string', {text(query)})) AS http_request")


p = argparse.ArgumentParser(description=__doc__)
for o in ("--profile", "--warehouse", "--catalog", "--schema"):
    p.add_argument(o, required=True)
db = bench.Db(p.parse_args())
sql, failed = (Path(__file__).parent / "http_ioc.sql").read_text().strip().rstrip(";"), 0
for name, (events, want) in TESTS.items():
    data = " UNION ALL ".join(event(*e) for e in events)
    got = {r["field"]: r["event_count"] for r in db.q(sql.replace("WITH found AS", f"WITH http_activity AS ({data}), found AS", 1))}
    failed += got != want
    print("PASS" if got == want else "FAIL", name, got)
db.con.close()
raise SystemExit(failed)
