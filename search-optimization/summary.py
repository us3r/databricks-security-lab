"""Medians (compile + execution time, ms) from results/runs.csv. Standard library only: python3 summary.py [test]"""
import csv
import statistics
import sys
from collections import defaultdict
from pathlib import Path

groups = defaultdict(list)
with (Path(__file__).parent / "results/runs.csv").open() as f:
    for r in csv.DictReader(f):
        if len(sys.argv) < 2 or r["test"] == sys.argv[1]:
            groups[r["test"], r["run"], r["question"], r["way"]].append((int(r["exec_ms"]) + int(r["compile_ms"] or 0), r["hits"]))
print("| Test | Run | Question | Way | Hits | Runs | Median ms | Min | Max |\n|---|---|---|---|---|---|---|---|---|")
for k, v in groups.items():
    ms = [x for x, _ in v]
    print("|", " | ".join(k), "|", "/".join(sorted({h for _, h in v})), "|", len(v), "|", f"{statistics.median(ms):.0f} | {min(ms)} | {max(ms)} |")
