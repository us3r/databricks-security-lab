# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb", "sqlglot", "databricks-sdk>=0.100", "databricks-sql-connector>=4.0"]
# ///
"""Offline checks: planted needles, SQL syntax and the report. Run: uv run test_workload.py

DuckDB stands in for Databricks. The search_* functions are replaced with regex
equivalents, so this proves the expected counts, not how Databricks behaves.
"""
import re

import duckdb
import sqlglot

import bench
import workload as w

N = 1_000_000
con = duckdb.connect()
con.execute("SET TimeZone='UTC'")
for m in ("pmod(a, b) AS ((a % b) + b) % b", "xxhash64(a, b) AS (hash(a, b) % 4611686018427387904)::BIGINT",
          "sha2(s, n) AS sha256(s)", "element_at(a, i) AS a[i]",
          "unix_micros(t) AS epoch_us(t)", "timestamp_micros(x) AS make_timestamp(x::BIGINT)"):
    con.execute(f"CREATE MACRO {m}")


def to_duck(sql):
    sql = re.sub(r"\barray\(([^()]*)\)", r"[\1]", sql).replace(" DIV ", " // ")
    sql = sql.replace(f"FROM range({N})", f"FROM (SELECT range AS id FROM range({N}))")
    return re.sub(r"timestampadd\(DAY, (\d+), (TIMESTAMP'[^']*')\)", r"(\2 + INTERVAL \1 DAY)", sql)


def pred_to_duck(p):
    p = re.sub(r"search_substring\(message, '([^']*)', case => 'insensitive'\)", r"contains(lower(message), '\1')", p)
    p = re.sub(r"search_substring\(", "contains(", p)
    p = p.replace("search_ip(message, '203.0.113.0/25')", r"regexp_matches(message, '(^|[^0-9.])203[.]0[.]113[.]([0-9]{1,2}|1[01][0-9]|12[0-7])([^0-9.]|$)')")
    p = re.sub(r"search_(?:word|ip)\(message, '([^']*)'\)",
               lambda m: f"regexp_matches(message, '(^|[^0-9A-Za-z.]){m[1].replace('.', '[.]')}([^0-9A-Za-z.]|$)')", p)
    p = re.sub(r"message RLIKE ('[^']*')", r"regexp_matches(message, \1)", p)
    return to_duck(p)


gen = w.generator_sql(N)
sqlglot.parse_one(gen, read="databricks")
con.execute(f"CREATE TABLE logs AS {to_duck(gen)}")
assert con.execute("SELECT count(*), count(message), count(event_time) FROM logs").fetchone() == (N, N, N)
print(con.execute("SELECT min(event_time), max(event_time), avg(length(message)) FROM logs").fetchone())
for src, msg in con.execute("SELECT log_source, min(message) FROM logs GROUP BY 1 ORDER BY 1").fetchall():
    print(f"  {src:10} {msg[:150]}")

bad = 0
for c in w.cases(N):
    sqlglot.parse_one(w.case_sql("t", c), read="databricks")
    got = con.execute(f"SELECT count(*) FROM logs WHERE {pred_to_duck(c.predicate)}").fetchone()[0]
    ok = c.expected is None or got == c.expected
    bad += not ok
    print(f"{'ok ' if ok else 'BAD'} {c.name:28} expected={c.expected} got={got}")
assert not bad
assert con.execute("SELECT count(*) FROM logs WHERE log_source = 'restricted'").fetchone()[0] == 50

# The report must flag a wrong count, not hide it.
rec = lambda case, arm, hits, ms: {"run": "r", "rows": N, "case": case, "arm": arm, "hits": hits, "expected": 10,
                                   "exec_ms": ms, "compile_ms": 100, "read_files": 5, "result_cache": False}
rep = bench.summarize([rec("a", "base", 10, 900), rec("a", "search", 10, 100), rec("b", "base", 10, 1), rec("b", "search", 9, 1)])
assert "| a | 10 | 1000 | 200 | 5.0x | 100/100 | 5 | 5 | yes |" in rep and "| b | 9/10 |" in rep and "| NO |" in rep

# Names used from the SDK and connector must exist.
from databricks.sdk.service.sql import QueryFilter, QueryInfo, QueryMetrics
from databricks.sql.client import Cursor
fields = QueryMetrics.__dataclass_fields__
for f in ("execution_time_ms", "compilation_time_ms", "task_total_time_ms", "read_files_count",
          "pruned_files_count", "read_bytes", "read_cache_bytes", "result_from_cache"):
    assert f in fields, f
assert "statement_ids" in QueryFilter.__dataclass_fields__ and "is_final" in QueryInfo.__dataclass_fields__
assert hasattr(Cursor, "query_id")
print("all offline checks passed")
