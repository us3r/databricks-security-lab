# /// script
# requires-python = ">=3.11"
# dependencies = ["databricks-sdk>=0.100", "databricks-sql-connector>=4.0"]
# ///
"""Which predicates get an index scan in EXPLAIN, and which index terms do they look up? Runs no search."""
import argparse
import re

import bench
import scenarios as s

U = "7d3f0c52-9b1e-4e6a-8f27-5a90c1d4be36"
CASES = [("large", "message", x) for x in [
    "search_word({c}, 'NonInterac')", "search_word({c}, 'NonInterac', case => 'insensitive')", "search_word({c}, 'requests')",
    "search_word({c}, 'NonInterac', 'Text')", "search_word({c}, 'ab')", "search_word({c}, 'abc')",
    f"search_word({{c}}, '{U}')", f"search_substring({{c}}, '{U}')", "search_substring({c}, 'NonInterac')",
    "search_substring({c}, 'nonInterac', case => 'insensitive')", "search_substring({c}, 'abcd')", "search_substring({c}, 'abcde')",
    "search_substring({c}, 'requests')", "{c} LIKE '%zqtimeout%'", "{c} LIKE '%zqtime%after%'", "contains({c}, 'zqtimeout')",
    "lower({c}) LIKE '%zqtimeout%'",
    "{c} RLIKE 'NonInterac'", "{c} RLIKE '(?i)NonInterac'", "{c} RLIKE 'NonInterac(\\\\s|$)'", "{c} RLIKE 'NonInterac.*Text'",
    "{c} RLIKE 'NonInterac|zqtimeout'", "{c} RLIKE 'NonInterac[a-z]*'", "{c} RLIKE '^gateway zqtimeout'", "{c} RLIKE '[A-Za-z0-9+/=]{40,}'",
    "search_ip({c}, '203.0.113.7')",
    "search_word({c}, 'aaa111') OR search_word({c}, 'bbb222')", "search_word({c}, 'aaa111') OR id = 5"]] + [
    ("cmd_search", "cmd", f"search_substring({{c}}, '{s.ATTACK_TEXT}')"), ("cmd_search", "cmd", "{c} LIKE '%-OutPutFormat%-Encod%'"),
    ("search", "message", "search_substring({c}, 'dst=203.0.113.200:8443')"), ("search", "message", "search_substring({c}, '203.0.113.200')")]

p = argparse.ArgumentParser(description=__doc__)
for o in ("--profile", "--warehouse", "--catalog", "--schema"):
    p.add_argument(o, required=True)
db = bench.Db(p.parse_args())
for table, col, pred in CASES:
    pred = pred.format(c=col) if "{40,}" not in pred else pred.replace("{c}", col)
    try:
        plan = "\n".join(str(v) for r in db.q(f"EXPLAIN SELECT count(*) FROM {db.t(table)} WHERE {pred}") for v in r.values())
        kinds = sorted(set(re.findall(r"search_index_(split|ngram)_", plan)))
        terms = [t[:150] for t in dict.fromkeys(re.findall(r"DataFilters: \[(.*?pattern#.*?)\], Dict", plan))]
        need = sorted(set(re.findall(r"term_count#\d+L? = (\d+)", plan)))
        rec = {"table": table, "predicate": pred, "index": kinds, "terms": [re.sub(r"#\d+L?", "", t) for t in terms], "needed": need}
    except Exception as e:
        rec = {"table": table, "predicate": pred, "error": str(e).splitlines()[0][:160]}
    bench.save("plans", rec)
    print(f"{table:10} {pred[:62]:62} {rec.get('index', rec.get('error'))} {rec.get('terms', '')} {rec.get('needed', '')}")
db.con.close()
