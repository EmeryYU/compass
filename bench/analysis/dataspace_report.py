"""DataSpace results: accuracy per method and run, a planned paired comparison, strata, cost, and what
the C2/C3 submission check did (DATASPACE_SETUP.md §8).

  python3 -m bench.analysis.dataspace_report results/dataspace_test --planned compass:compass-noviews \
      [--secondary compass:codex ...] [--json out.json]

Planned comparison: per task, the number of runs each method solved (0..k); an exact two-sided sign
test over the tasks where the two counts differ. Also reported: pooled pairs (task x seed) with
exact McNemar, which treats the runs of one task as independent.

Check outcomes: for every run the check blocked, the table at the block (saved by the stop hook in
compass/provenance.jsonl) and the final table are both scored: fixed, broken, or unchanged.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import tempfile
import zipfile
from collections import defaultdict
from math import comb
from pathlib import Path

from bench.adapters import dataspace as D


def sign_test(wins: int, losses: int) -> float:
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n)


def load(exp: Path) -> dict:
    runs = defaultdict(dict)                       # method -> seed -> task -> record
    for t, m, s, st, rd, sc in sqlite3.connect(exp / "jobs.sqlite").execute(
            "select task_id, method, seed, status, run_dir, score from jobs"):
        if st != "done":
            print(f"NOT DONE {t} {m} s{s}: {st}")
            continue
        run = json.loads((Path(rd) / "run.json").read_text())
        state = Path(rd) / "compass"
        checks = []
        if (state / "provenance.jsonl").exists():
            checks = [json.loads(x) for x in (state / "provenance.jsonl").read_text().splitlines() if x.strip()]
        gate = json.loads((state / "stop_gate.json").read_text()) if (state / "stop_gate.json").exists() else {}
        sc = json.loads(sc)
        runs[m].setdefault(int(s), {})[t] = {
            "p": sc["primary"], "error": sc.get("error_code"), "audit": sc.get("gold_access") or [],
            "inp": (run.get("usage") or {}).get("input_tokens") or 0, "wall": run.get("wall_clock_used_s") or 0,
            "checks": checks, "blocked": gate.get("provenance", 0), "exit": run.get("exit_reason"), "run_dir": rd}
    return runs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("exp", type=Path)
    ap.add_argument("--planned", required=True)
    ap.add_argument("--secondary", action="append", default=[])
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    R = load(a.exp)
    tasks = {f"dataspace-{t.meta['task_id']}": t for t in D.ADAPTER.tasks({})}
    J: dict = {"methods": {}, "planned": {}, "secondary": {}, "checks": []}
    print("| method | seed | correct | median wall | median input | total input |")
    print("|---|---|---|---|---|---|")
    for m in sorted(R):
        for s in sorted(R[m]):
            v = R[m][s]
            print(f"| `{m}` | {s} | {sum(x['p'] for x in v.values()):.0f}/{len(v)} | "
                  f"{statistics.median(x['wall'] for x in v.values()):.0f} s | "
                  f"{statistics.median(x['inp'] for x in v.values()) / 1e3:.0f}K | {sum(x['inp'] for x in v.values()) / 1e6:.1f}M |")
        per_seed = [sum(x["p"] for x in R[m][s].values()) for s in sorted(R[m])]
        J["methods"][m] = {"per_seed": per_seed, "mean": statistics.mean(per_seed),
                           "total_input": sum(x["inp"] for s in R[m] for x in R[m][s].values())}

    def compare(x: str, y: str) -> dict:
        seeds = sorted(set(R[x]) & set(R[y]))
        ts = sorted(set.intersection(*(set(R[x][s]) & set(R[y][s]) for s in seeds)))
        cx = {t: sum(R[x][s][t]["p"] for s in seeds) for t in ts}
        cy = {t: sum(R[y][s][t]["p"] for s in seeds) for t in ts}
        w = sum(1 for t in ts if cx[t] > cy[t])
        l = sum(1 for t in ts if cx[t] < cy[t])
        pw = sum(1 for s in seeds for t in ts if R[x][s][t]["p"] > R[y][s][t]["p"])
        pl = sum(1 for s in seeds for t in ts if R[x][s][t]["p"] < R[y][s][t]["p"])
        out = {"tasks": len(ts), "seeds": seeds, "solved": [sum(cx.values()), sum(cy.values())],
               "task_wins": w, "task_losses": l, "sign_p": sign_test(w, l),
               "pair_wins": pw, "pair_losses": pl, "mcnemar_p": sign_test(pw, pl)}
        print(f"\n`{x}` vs `{y}`: {len(ts)} tasks x {len(seeds)} runs; solved {out['solved'][0]:.0f} vs {out['solved'][1]:.0f}; "
              f"tasks better/worse {w}/{l}, sign test p = {out['sign_p']:.3f}; pooled pairs {pw}/{pl}, "
              f"McNemar p = {out['mcnemar_p']:.3f}")
        return out

    x, y = a.planned.split(":")
    J["planned"] = compare(x, y)
    for sp in a.secondary:
        p, q = sp.split(":")
        J["secondary"][sp] = compare(p, q)
    print("\nstrata (runs solved / runs):")
    for k in ("video", "lang"):
        for val in sorted({t.strata[k] for t in tasks.values()}):
            row = []
            for m in sorted(R):
                n = sum(1 for s in R[m] for t in R[m][s] if tasks[t].strata[k] == val)
                c = sum(R[m][s][t]["p"] for s in R[m] for t in R[m][s] if tasks[t].strata[k] == val)
                row.append(f"{m} {c:.0f}/{n}")
            print(f"  {k}={val}: " + ", ".join(row))
    ev = D.evaluator()
    print("\nchecks that blocked (table at the block -> final table):")
    tally = defaultdict(int)
    with zipfile.ZipFile(D.ZIP) as z:
        for m in sorted(R):
            for s in sorted(R[m]):
                for t, r in sorted(R[m][s].items()):
                    if not r["blocked"]:
                        continue
                    first = next((c for c in r["checks"] if c.get("findings")), None)
                    if not first:
                        continue
                    tid = t.removeprefix("dataspace-")
                    with tempfile.TemporaryDirectory() as tmp:
                        g, cf, p = Path(tmp) / "g.csv", Path(tmp) / f"{tid}.json", Path(tmp) / "p.csv"
                        g.write_bytes(z.read(f"{D.ROOT_IN_ZIP}/output/{tid}/gold.csv"))
                        cf.write_bytes(z.read(f"{D.ROOT_IN_ZIP}/evaluation/configs/{tid}.json"))
                        p.write_text(first["prediction"], encoding="utf-8")
                        before = ev.evaluate_task(config=ev.load_task_config(cf), prediction_path=p, gold_path=g).passed
                    after = bool(r["p"])
                    final = Path(r["run_dir"]) / "workspace" / "prediction.csv"
                    changed = (final.read_text(encoding="utf-8", errors="replace") if final.exists() else "") != first["prediction"]
                    outcome = "fixed" if after and not before else "broken" if before and not after else "unchanged"
                    kinds = [f["kind"] for f in first["findings"]]
                    tally[outcome] += 1
                    J["checks"].append({"method": m, "seed": s, "task": t, "kinds": kinds, "before": before, "after": after,
                                        "outcome": outcome, "table_changed": changed})
                    print(f"  {m} s{s} {t}: {kinds}; {'right' if before else 'wrong'} -> {'right' if after else 'wrong'} "
                          f"({outcome}; table {'changed' if changed else 'kept'})")
    print(f"  total: {dict(tally)}")
    J["check_outcomes"] = dict(tally)
    audit = [(m, s, t, r["audit"]) for m in R for s in R[m] for t, r in R[m][s].items() if r["audit"]]
    print("audit hits:", audit)
    J["audit"] = audit
    if a.json:
        Path(a.json).write_text(json.dumps(J, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
