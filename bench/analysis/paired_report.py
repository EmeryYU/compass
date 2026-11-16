"""Paired comparison report for one experiment (any benchmark whose score has `primary`).

  python3 -m bench.analysis.paired_report results/officeqa_test --planned compass:codex+anytime,compass:codex \
      [--strata n_sources] [--tolerances] [--json out.json]

Accuracy per method with Clopper-Pearson CIs; planned comparisons (exact McNemar on discordant items, Holm
over the planned set, bootstrap CI of the accuracy difference over items); every other pair as secondary;
optional per-stratum accuracy (from the task id via the adapter) and OfficeQA tolerance levels; attempts,
exit reasons, stop-gate blocks and median cost per method.
"""
from __future__ import annotations

import argparse
import json
import random
import sqlite3
import statistics
from collections import Counter, defaultdict
from math import comb
from pathlib import Path

from bench.analysis.loca_summary import clopper_pearson


def mcnemar(b: int, c: int) -> float:
    return 1.0 if b + c == 0 else min(1.0, 2 * sum(comb(b + c, i) for i in range(min(b, c) + 1)) / 2 ** (b + c))


def boot_ci(pairs: list[tuple[int, int]], n: int = 10000, seed: int = 0) -> tuple[float, float]:
    rng = random.Random(seed)
    diffs = sorted((sum(b - a for a, b in (rng.choice(pairs) for _ in pairs)) / len(pairs)) for _ in range(n))
    return diffs[int(0.025 * n)], diffs[int(0.975 * n) - 1]


def load(exp: Path) -> dict:
    out = {}
    for t, m, st, ex, att, sc, rd in sqlite3.connect(exp / "jobs.sqlite").execute(
            "select task_id, method, status, exit_reason, attempts, score, run_dir from jobs"):
        s = json.loads(sc) if sc else {}
        run = {}
        try:
            run = json.loads((Path(rd) / "run.json").read_text())
        except Exception:
            pass
        evs = []
        h = Path(rd) / "compass" / "hooks.log.jsonl" if rd else None
        if h and h.exists():
            evs = [json.loads(l) for l in h.read_text().splitlines() if l.strip()]
        out[(t, m)] = dict(task=t, method=m, status=st, exit=ex, attempts=att, score=s, solved=s.get("primary") == 1.0,
                           inp=((run.get("usage") or {}).get("input_tokens") or 0)
                           + (((run.get("layer") or {}).get("design") or {}).get("input_tokens") or 0),
                           wall=run.get("wall_clock_used_s") or 0,
                           blocks=Counter(e.get("gate") for e in evs if e.get("event") == "stop" and e.get("blocked")))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("exp")
    ap.add_argument("--planned", default="")
    ap.add_argument("--strata", default="")
    ap.add_argument("--tolerances", action="store_true")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    exp = Path(a.exp)
    R = load(exp)
    methods = list(dict.fromkeys(m for _, m in sorted(R, key=lambda k: k[1])))
    order = ["codex", "codex+anytime", "adapt", "adapt+anytime"]
    methods = [m for m in order if m in methods] + [m for m in methods if m not in order]
    tasks = sorted({t for t, _ in R})
    done = {k: v for k, v in R.items() if v["status"] == "done"}
    J = {"n_tasks": len(tasks), "accuracy": {}, "planned": {}, "secondary": {}}
    print(f"{exp.name}: {len(tasks)} tasks | status {dict(Counter(v['status'] for v in R.values()))} | "
          f"attempts>1: {sum(1 for v in R.values() if (v['attempts'] or 0) > 1)}")
    print("\n| Method | solved | accuracy | 95% CI | exits | median input | median wall |")
    for m in methods:
        rs = [v for (t, mm), v in done.items() if mm == m]
        k, n = sum(v["solved"] for v in rs), len(rs)
        lo, hi = clopper_pearson(k, n) if n else (0, 0)
        J["accuracy"][m] = {"k": k, "n": n, "ci": [lo, hi]}
        print(f"| {m} | {k}/{n} | {100 * k / n:.1f}% | {100 * lo:.0f}–{100 * hi:.0f}% | {dict(Counter(v['exit'] for v in rs))} | "
              f"{statistics.median([v['inp'] for v in rs]) / 1e3:,.0f}K | {statistics.median([v['wall'] for v in rs]):.0f} s |")

    def pair(x, y, ts=None):
        ts = [t for t in (ts or tasks) if (t, x) in done and (t, y) in done]
        ps = [(int(done[(t, x)]["solved"]), int(done[(t, y)]["solved"])) for t in ts]
        b = sum(1 for p, q in ps if p and not q); c = sum(1 for p, q in ps if q and not p)
        d = (sum(q for _, q in ps) - sum(p for p, _ in ps)) / len(ps) if ps else 0
        return {"n": len(ps), "only_a": b, "only_b": c, "diff": d, "ci": list(boot_ci(ps)) if ps else [0, 0], "p": mcnemar(b, c)}

    planned = [tuple(x.split(":")) for x in a.planned.split(",") if x]
    res = [(m, base, pair(base, m)) for m, base in planned]
    holm, run_max = [None] * len(res), 0.0
    for rank, i in enumerate(sorted(range(len(res)), key=lambda i: res[i][2]["p"])):
        run_max = max(run_max, min(1.0, (len(res) - rank) * res[i][2]["p"]))
        holm[i] = run_max
    if res:
        print("\nPlanned (A vs B; A wins / losses; Δ = A − B):\n| A vs B | wins / losses | Δ (95% CI) | McNemar p | Holm p |")
    for (m, base, x), h in zip(res, holm):
        x["holm"] = h
        J["planned"][f"{m} vs {base}"] = x
        print(f"| {m} vs {base} | {x['only_b']} / {x['only_a']} | {100 * x['diff']:+.1f} "
              f"({100 * x['ci'][0]:+.1f} to {100 * x['ci'][1]:+.1f}) | {x['p']:.3f} | {h:.3f} |")
    print("\nSecondary (A vs B: A wins / losses, Δ = A − B):")
    for i, m in enumerate(methods):
        for base in methods[:i]:
            if (m, base) in planned:
                continue
            x = pair(base, m)
            J["secondary"][f"{m} vs {base}"] = x
            print(f"  {m:22s} vs {base:22s} {x['only_b']:3d} / {x['only_a']:3d}  Δ={100 * x['diff']:+.1f}  p={x['p']:.3f}")
    if a.strata:
        from bench.core.experiment import load_adapter
        import tomllib
        cfg = tomllib.loads(next(Path("configs/experiments").glob(f"{exp.name}.toml")).read_text())
        strata = {t.id: t.strata.get(a.strata) for t in load_adapter(cfg["benchmark"]).tasks(cfg.get("benchmark_args", {}))}
        for sv in sorted({v for v in strata.values() if v is not None}):
            ts = [t for t in tasks if strata.get(t) == sv]
            print(f"\n{a.strata}={sv} ({len(ts)} tasks): " + " | ".join(
                f"{m} {sum(done[(t, m)]['solved'] for t in ts if (t, m) in done)}" for m in methods))
            for m, base in planned:
                x = pair(base, m, ts)
                print(f"  {m} vs {base}: {x['only_b']} / {x['only_a']}, p={x['p']:.3f}")
    if a.tolerances:
        print("\nTolerance levels (solved):")
        for m in methods:
            rs = [v for (t, mm), v in done.items() if mm == m]
            tol = {k: sum(v["score"].get("by_tolerance", {}).get(k, 0) for v in rs) for k in ("0", "0.001", "0.01", "0.05")}
            print(f"  {m:22s} exact {tol['0']:.0f} | 0.1% {tol['0.001']:.0f} | 1% {tol['0.01']:.0f} | 5% {tol['0.05']:.0f} | "
                  f"untagged {sum(1 for v in rs if not v['score'].get('tagged'))}")
    print("\nStop-gate blocks (COMPASS):")
    for m in methods:
        tot = Counter()
        for (t, mm), v in done.items():
            if mm == m:
                tot.update(v["blocks"])
        if tot:
            print(f"  {m}: {dict(tot)}")
    if a.json:
        Path(a.json).write_text(json.dumps(J, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
