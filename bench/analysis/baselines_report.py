"""The academic baselines (codex+clm, codex+scroll) against the methods of the earlier test runs.

  python3 -m bench.analysis.baselines_report --runs results/officeqa_test:compass=v4.1,codex,codex+anytime,adapt \
      --runs results/baselines_officeqa_test:codex+clm,codex+scroll --ref v4.1 --ref codex [--json out.json]

Each --runs names an experiment folder and the methods to take from it (`method=alias` renames one,
e.g. DataSpace's `compass-noviews=v4.1`). Several folders may hold the same method (LOCA's test and
fresh parts). Items are paired by (task, seed). These comparisons were not pre-registered: every p
value is an exact McNemar test on the discordant items, uncorrected, and reported as secondary.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
from collections import Counter
from pathlib import Path

from bench.analysis.loca_summary import clopper_pearson
from bench.analysis.paired_report import boot_ci, mcnemar


def load(spec: str) -> dict:
    folder, _, methods = spec.partition(":")
    want = {}
    for m in methods.split(","):
        m, _, alias = m.partition("=")
        want[m] = alias or m
    out = {}
    for t, m, seed, st, ex, sc, rd in sqlite3.connect(Path(folder) / "jobs.sqlite").execute(
            "select task_id, method, seed, status, exit_reason, score, run_dir from jobs"):
        if m not in want:
            continue
        s = json.loads(sc) if sc else {}
        run = {}
        try:
            run = json.loads((Path(rd) / "run.json").read_text())
        except Exception:
            pass
        out[(t, seed, want[m])] = dict(status=st, exit=ex, solved=s.get("primary") == 1.0,
                                       inp=(run.get("usage") or {}).get("input_tokens") or 0,
                                       wall=run.get("wall_clock_used_s") or 0)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", action="append", required=True)
    ap.add_argument("--ref", action="append", default=[])
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    R: dict = {}
    for spec in a.runs:
        R.update(load(spec))
    methods = list(dict.fromkeys(m for *_, m in R))
    items = sorted({(t, s) for t, s, _ in R})
    done = {k: v for k, v in R.items() if v["status"] == "done"}
    J = {"n_items": len(items), "accuracy": {}, "pairs": {}}
    print(f"{len(items)} items | status {dict(Counter(v['status'] for v in R.values()))}")
    print("\n| Method | solved | accuracy | 95% CI | median input | median wall |\n|---|---|---|---|---|---|")
    for m in methods:
        rs = [v for (t, s, mm), v in done.items() if mm == m]
        k, n = sum(v["solved"] for v in rs), len(rs)
        lo, hi = clopper_pearson(k, n) if n else (0, 0)
        J["accuracy"][m] = {"k": k, "n": n, "ci": [lo, hi], "exits": dict(Counter(v["exit"] for v in rs)),
                            "median_input": statistics.median([v["inp"] for v in rs]) if rs else 0}
        print(f"| {m} | {k}/{n} | {100 * k / max(n, 1):.1f}% | {100 * lo:.0f}–{100 * hi:.0f}% | "
              f"{J['accuracy'][m]['median_input'] / 1e3:,.0f}K | "
              f"{statistics.median([v['wall'] for v in rs]) if rs else 0:.0f} s |")
    print("\nPairs (A vs B: A's wins / losses, Δ = A − B, exact McNemar, uncorrected):")
    for ref in a.ref:
        for m in methods:
            if m == ref:
                continue
            ts = [i for i in items if (*i, m) in done and (*i, ref) in done]
            ps = [(int(done[(*i, ref)]["solved"]), int(done[(*i, m)]["solved"])) for i in ts]
            w = sum(1 for r, x in ps if x and not r)
            lo_ = sum(1 for r, x in ps if r and not x)
            d = sum(x - r for r, x in ps) / len(ps) if ps else 0.0
            ci = boot_ci(ps) if ps else (0.0, 0.0)
            p = mcnemar(w, lo_)
            J["pairs"][f"{m} vs {ref}"] = {"n": len(ps), "wins": w, "losses": lo_, "diff": d, "ci": list(ci), "p": p}
            print(f"  {m:16s} vs {ref:16s} n={len(ps):3d}  {w:3d} / {lo_:3d}  Δ={100 * d:+.1f} "
                  f"({100 * ci[0]:+.1f} to {100 * ci[1]:+.1f})  p={p:.3f}")
    if a.json:
        Path(a.json).write_text(json.dumps(J, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
