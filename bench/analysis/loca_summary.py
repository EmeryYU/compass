"""Summarizes a LOCA experiment (results/<name>/results.json) against ADAPT paper Table 2.

  python3 -m bench.analysis.loca_summary results/e0_loca [--markdown]
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path

# ADAPT paper Table 2 (14 tasks x 3 seeds per scale), accuracy %.
PAPER = {
    "codex": {"8k": 92.9, "16k": 90.5, "32k": 90.5, "64k": 76.2, "96k": 66.7, "128k": 69.0, "256k": 69.0, "512k": 66.7},
    "adapt": {"8k": 85.7, "16k": 88.1, "32k": 88.1, "64k": 88.1, "96k": 81.0, "128k": 66.7, "256k": 73.8, "512k": 71.4},
}


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Exact binomial CI via bisection on the binomial CDF (no scipy)."""
    def cdf(x, p):
        return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(x + 1))

    def solve(f, lo=0.0, hi=1.0):
        for _ in range(60):
            mid = (lo + hi) / 2
            if f(mid):
                hi = mid
            else:
                lo = mid
        return (lo + hi) / 2
    lower = 0.0 if k == 0 else solve(lambda p: 1 - cdf(k - 1, p) >= alpha / 2)
    upper = 1.0 if k == n else solve(lambda p: cdf(k, p) <= alpha / 2)
    return lower, upper


def seconds(run_dir: str) -> float | None:
    try:
        d = json.loads((Path(run_dir) / "run.json").read_text())
        f = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
        return (f(d["ended"]) - f(d["started"])).total_seconds()
    except Exception:
        return None


def tokens(run_dir: str) -> int | None:
    try:
        return int(json.loads((Path(run_dir) / "run.json").read_text())["usage"]["input_tokens"])
    except Exception:
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("exp_dir", type=Path)
    a = ap.parse_args(argv)
    rows = json.loads((a.exp_dir / "results.json").read_text())
    by = defaultdict(list)
    for r in rows:
        if r["status"] != "done":
            continue
        scale = r["task_id"].split("-")[1]
        by[(r["method"], scale)].append(r)
    print("| Method | Scale | Solved | Accuracy | 95% CI | Paper | Exit reasons | Median input tokens | Median wall clock |")
    print("|---|---|---|---|---|---|---|---|---|")
    for (m, sc), rs in sorted(by.items(), key=lambda x: (x[0][0], int(x[0][1].rstrip("k")))):
        k = sum(1 for r in rs if (r["score"] or {}).get("primary") == 1.0)
        n = len(rs)
        lo, hi = clopper_pearson(k, n)
        exits = defaultdict(int)
        for r in rs:
            exits[r["exit_reason"]] += 1
        tok = [t for t in (tokens(r["run_dir"]) for r in rs) if t]
        sec = [s for s in (seconds(r["run_dir"]) for r in rs) if s]
        print(f"| {m} | {sc} | {k}/{n} | {100 * k / n:.1f} | {100 * lo:.1f}–{100 * hi:.1f} | "
              f"{PAPER.get(m, {}).get(sc, '—')} | {dict(exits)} | "
              f"{int(statistics.median(tok)):,} | {int(statistics.median(sec))} s |")
    pending = [r for r in rows if r["status"] != "done"]
    if pending:
        print(f"\nnot done: {[(r['task_id'], r['method'], r['status']) for r in pending]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
