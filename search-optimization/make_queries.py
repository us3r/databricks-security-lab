"""Write QUERIES.md: the exact SQL of every test, taken from the test code. Offline: nothing is sent to Databricks."""
import argparse
import datetime
import runpy
import sys
from collections import defaultdict
from pathlib import Path

import bench
import scenarios as s
import workload as w

log, out = [], ["# Queries used in the tests", "",
                "Generated from the code with `uv run make_queries.py`. Catalog and schema names are left out.", ""]


class Fake:
    def __init__(self, a): self.con, self.last_id = argparse.Namespace(close=lambda: None), "x"
    def t(self, n): return f"so_{n}"
    def num_files(self, t): return {}
    def indexes(self, t): return {}
    def q(self, text):
        log.append(text)
        return [defaultdict(int, g="<uuid>", event_date=datetime.date(2026, 11, 1))]


def section(title, items):
    out.extend([f"## {title}", ""])
    for name, sql in items:
        out.extend([f"**{name}**" if name else "", "```sql", sql.strip().rstrip(";") + ";", "```", ""])


bench.Db, bench.save, ways_seen = Fake, (lambda *a: None), []
s.bench_ways = lambda db, name, ways, repeat, exp: ways_seen.append(ways)
a = argparse.Namespace(rows=200_000_000, repeat=1, catalog="<catalog>", schema="<schema>")
sys.stdout = open("/dev/null", "w")


def setup_of(f):
    log.clear(); f(Fake(a), a)
    return [("", x) for x in log if x.startswith(("CREATE", "OPTIMIZE", "ALTER"))]


def ways_of(f):
    ways_seen.clear(); f(Fake(a), a)
    return [(" / ".join(k), v) for k, v in ways_seen[0].items()]


def script(name, *step):
    log.clear(); ways_seen.clear()
    sys.argv = [name, *step, "--profile", "x", "--warehouse", "x", "--catalog", "x", "--schema", "x"]
    runpy.run_path(name, run_name="__main__")
    return [(" / ".join(k), v) for k, v in ways_seen[0].items()] if ways_seen else [("", x) for x in log if x.startswith(("CREATE", "OPTIMIZE", "ALTER"))]


import lanl
section("Mixed logs, 200 million rows: data", [("", w.generator_sql(200_000_000))])
section("Mixed logs: queries (the same ones run on the table without the index)", [(f"{c.name}: {c.question}", w.case_sql("so_search", c)) for c in w.cases(200_000_000)])
section("LANL Windows events: tables and indexes", setup_of(lanl.load))
section("LANL Windows events: queries", [(n, f"SELECT count(*) AS hits, max(event_time) AS last FROM {t} WHERE {p}") for n, t, p in (
    ("parsed column, no index", "so_lanl_base", "process_name = 'Proc005218.exe'"),
    ("raw log, WORD", "so_lanl_search", "search_word(message, 'Proc005218.exe')"),
    ("raw log, SUBSTRING", "so_lanl_search", "search_substring(message, 'Proc005218.exe')"),
    ("one field, WORD", "so_lanl_fields", "search_word(process_name, 'Proc005218.exe')"))])
section("Command lines: tables and indexes", setup_of(s.cmd_setup))
section("Command lines: queries", ways_of(s.cmd_run))
section("IP lookup table", setup_of(s.ent_setup))
section("IP lookup: queries", ways_of(s.ent_run))
section("Patterns from the documentation, and regex", script("published.py", "queries"))
section("Order comments, 1.5 billion rows: table", script("large.py", "setup"))
section("Order comments: indexes", script("large.py", "enable"))
section("Order comments: queries (the same before and after the index)", script("large.py", "run"))
UUID = "7d3f0c52-9b1e-4e6a-8f27-5a90c1d4be36"
CHECKS = (("UUID in the data", f"search_substring(message, '{UUID}')"),
          ("UUID not in the data", "search_substring(message, '9f1c2ab7-44d0-4c1e-a7b3-0d5e6f7a8b9c')"),
          ("LIKE", "message LIKE '%zqtimeout%'"), ("WORD control", "search_word(message, 'mimikatz')"))
section("Order comments: plans sampled on December 30 (RECHECK.md)", [(n, f"EXPLAIN FORMATTED SELECT count(*) FROM so_large WHERE {p}") for n, p in CHECKS])
section("Order comments: timed searches on December 30 (RECHECK.md, PROFILES.md)", [(n, f"SELECT count(*) AS hits, max(event_date) AS last FROM so_large WHERE {p}") for n, p in (CHECKS[0], CHECKS[3])])
sys.stdout = sys.__stdout__
Path("QUERIES.md").write_text("\n".join(out) + "\n")
print(sum(x == "```sql" for x in out), "queries")
