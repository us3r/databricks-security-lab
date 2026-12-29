# /// script
# requires-python = ">=3.11"
# dependencies = ["databricks-sdk>=0.100", "databricks-sql-connector>=4.0"]
# ///
"""Check published examples. Read-only: constants, so_base/so_search and so_cmd_base/so_cmd_search.

  docs     function examples from the SQL reference pages, compared with the documented result
  queries  query patterns from the Databricks docs and blog, plus regex, with and without the index
"""
import argparse

import bench
import scenarios as s
import workload as w

DOCS = [  # expression, documented result
    ("search_substring('needlework kit', 'needle')", True),
    ("search_substring('haystack', 'needle')", False),
    ("search_substring('prefix foo.bar with 100% coverage', 'foo.bar', '100%')", True),
    ("search_substring('prefix foo.bar with 100% coverage', 'foo.bar', 'missing')", False),
    ("search_substring('Needle in Haystack', 'needle', case => 'insensitive')", True),
    ("search_substring('needlework kit', lower('NEEDLE'))", True),
    ("search_substring(parse_json('{\"role\":\"user\",\"theme\":\"dark\"}'), 'user', 'dark')", False),
    ("search_substring(CAST(NULL AS STRING), 'needle')", None),
    ("search_word('needle in haystack', 'needle')", True),
    ("search_word('needlework kit', 'needle')", False),
    ("search_word('a life of battery saving', 'battery', 'life')", True),
    ("search_word('a life of battery saving', 'battery', 'lifetime')", False),
    ("search_word('a life of battery saving', 'battery life')", False),
    ("search_word('battery life is short', 'battery life')", True),
    ("search_word('Quick Brown Fox', 'fox', 'quick', case => 'insensitive')", True),
    ("search_ip('src=192.0.2.1', '192.0.2.1')", True),
    ("search_ip('src=10.0.0.1', '10.0.0.0/8')", True),
    ("search_ip('src=10.0.0.1 dst=192.168.1.50', '10.0.0.0/8', '192.168.0.0/16')", True),
    ("search_ip(array('src=10.0.0.1', 'dst=192.168.1.50'), '10.0.0.0/8', '192.168.0.0/16')", False),
    ("search_ip('client=2001:db8::1', '2001:db8::/32')", True),
    ("search_ip('client=::ffff:192.0.2.1', '::ffff:c000:0201')", True),
    ("search_ip('router=10.0.0.0/24', '10.0.0.0/16')", True),
    ("search_ip('src=192.168.1.100', '192.168.0.0/24')", False),
]


def docs(db, a):
    row = db.q("SELECT " + ", ".join(f"{e} AS r{i}" for i, (e, _) in enumerate(DOCS)))[0]
    bad = [(e, want, row[f"r{i}"]) for i, (e, want) in enumerate(DOCS) if row[f"r{i}"] is not want]
    bench.save("published_docs", {"checked": len(DOCS), "mismatches": bad})
    print(f"docs: {len(DOCS)} examples, {len(bad)} mismatches", *bad, sep="\n")


def queries(db, a):
    # A real identifier that occurs once, from the middle of the table.
    guid = db.q(f"SELECT regexp_extract(cmd, '-RunId (.*)$', 1) AS g FROM {db.t('cmd_base')} WHERE id BETWEEN 100000000 AND 100000100 "
                "AND contains(cmd, '-RunId ') ORDER BY id LIMIT 1")[0]["g"]
    rx = "(?i)-NonInterac(?![a-z])"
    cases = {
        ("cmd", "docs: UUID, search_substring", f"search_substring(cmd, '{guid}')", 1),
        ("cmd", "UUID, search_word", f"search_word(cmd, '{guid}')", 1),
        ("cmd", "docs: two words, search_word", "search_word(cmd, 'NonInterac', 'OutPutFormat')", 5),
        ("cmd", "docs: LIKE with two literals", "cmd LIKE '%-OutPutFormat%-Encod%'", 5),
        ("cmd", "regex only", f"cmd RLIKE '{rx}'", 5),
        # Case-sensitive filter next to a case-insensitive regex can lose matches. See review.py.
        ("cmd", "regex + search_word", f"search_word(cmd, 'NonInterac') AND cmd RLIKE '{rx}'", 5),
        ("logs", "one time window: search_substring", f"search_substring(message, 'dst={w.BURST_IP}:8443')", 50),
        ("logs", "one time window: LIKE", f"message LIKE '%dst={w.BURST_IP}:8443%'", 50),
        ("logs", "one time window: ILIKE", f"message ILIKE '%DST={w.BURST_IP}:8443%'", 50),
        ("logs", "one time window: search_word", f"search_word(message, '{w.BURST_IP}')", 50),
    }
    ways, exp = {}, {}
    for kind, name, pred, hits in sorted(cases):
        exp[name] = hits
        for t in (("cmd_base", "cmd_search") if kind == "cmd" else ("base", "search")):
            ways[name, "index" if t.endswith("search") else "no index"] = f"SELECT count(*) AS hits FROM {db.t(t)} WHERE {pred}"
    s.bench_ways(db, "published_queries", ways, a.repeat, exp)


p = argparse.ArgumentParser(description=__doc__)
p.add_argument("step", choices=["docs", "queries"])
for o in ("--profile", "--warehouse", "--catalog", "--schema"):
    p.add_argument(o, required=True)
p.add_argument("--repeat", type=int, default=3)
a = p.parse_args()
db = bench.Db(a)
{"docs": docs, "queries": queries}[a.step](db, a)
db.con.close()
