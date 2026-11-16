"""Compare two COMPASS dev rounds on LOCA (paired by task and repeat).

  python3 -m bench.analysis.dev_round_compare results/p3_dev6_summary.json results/p3_loca_dev7 [--out results/p3_dev7_summary.json]

The baseline round is a summary JSON written by an earlier comparison ({"<task>|s<seed>": {"success": ...}});
the new round is read from its jobs.sqlite (method `compass`). Reports per-scale accuracy, paired McNemar,
stop-gate blocks, whether the design call set the abstention flag, and cost.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
from math import comb
from pathlib import Path


def mcnemar(b: int, c: int) -> float:
    return 1.0 if b + c == 0 else min(1.0, 2 * sum(comb(b + c, i) for i in range(min(b, c) + 1)) / 2 ** (b + c))


def load_round(exp_dir: Path) -> dict:
    out = {}
    db = sqlite3.connect(exp_dir / "jobs.sqlite")
    for t, s, st, rd, sc, att in db.execute(
            "select task_id, seed, status, run_dir, score, attempts from jobs where method='compass'"):
        if st != "done":
            print("NOT DONE", t, s, st)
            continue
        rd = Path(rd)
        run = json.loads((rd / "run.json").read_text())
        hooks = rd / "compass" / "hooks.log.jsonl"
        evs = [json.loads(l) for l in hooks.read_text().splitlines() if l.strip()] if hooks.exists() else []
        dj = rd / "compass" / "design.json"
        d = json.loads(dj.read_text()) if dj.exists() else {}
        stops = [e for e in evs if e.get("event") == "stop" and e.get("blocked")]
        out[(t, int(s))] = dict(
            success=bool(json.loads(sc)["success"]), attempts=att, exit=run.get("exit_reason"),
            settle=sum(e.get("gate") == "settle" for e in stops), withhold=sum(e.get("gate") == "withhold" for e in stops),
            commit=sum(e.get("gate") == "commit" for e in stops),
            abstention_flag=bool((d.get("design") or {}).get("abstention_allowed")),
            n_req=len((d.get("design") or {}).get("requirements") or []),
            inp=((run.get("layer") or {}).get("proxy_usage") or {}).get("input_tokens") or 0,
            wall=run.get("wall_clock_used_s") or 0)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("baseline_summary")
    ap.add_argument("new_round")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    old = {(k.split("|s")[0], int(k.split("|s")[1])): v for k, v in json.loads(Path(a.baseline_summary).read_text()).items()}
    new = load_round(Path(a.new_round))
    for name, R in (("baseline", old), ("new", new)):
        f = lambda sc: sum(v["success"] for (t, s), v in R.items() if f"-{sc}-" in t)  # noqa: E731
        med = lambda sc, key: statistics.median([v.get(key, 0) for (t, s), v in R.items() if f"-{sc}-" in t] or [0])  # noqa: E731
        print(f"{name:8s} 16k {f('16k')}/26 128k {f('128k')}/26 all {sum(v['success'] for v in R.values())}/{len(R)} | "
              f"input 16k {med('16k', 'inp'):,.0f} 128k {med('128k', 'inp'):,.0f} | "
              f"wall 16k {med('16k', 'wall'):.0f}s 128k {med('128k', 'wall'):.0f}s")
    keys = [k for k in new if k in old]
    b = sum(old[k]["success"] and not new[k]["success"] for k in keys)
    c = sum(new[k]["success"] and not old[k]["success"] for k in keys)
    print(f"paired ({len(keys)}): baseline only {b}, new only {c}, McNemar p = {mcnemar(b, c):.3f}")
    print("new gate blocks: settle", sum(v["settle"] for v in new.values()), "withhold", sum(v["withhold"] for v in new.values()),
          "commit", sum(v["commit"] for v in new.values()), "| abstention flag set in", sum(v["abstention_flag"] for v in new.values()),
          "runs | attempts>1:", sum(1 for v in new.values() if v["attempts"] > 1),
          "| median requirements:", statistics.median([v["n_req"] for v in new.values()] or [0]))
    pairs = [(t, s) for t, s in new if s == 1 and (t, 2) in new]
    print("new repeat disagreement:", sum(new[(t, 1)]["success"] != new[(t, 2)]["success"] for t, _ in pairs), f"/ {len(pairs)}")
    for k in sorted(keys):
        if old[k]["success"] != new[k]["success"] or new[k]["commit"] or new[k]["abstention_flag"]:
            print(f"  {k[0]:40s} s{k[1]} base={int(old[k]['success'])} new={int(new[k]['success'])} "
                  f"flag={int(new[k]['abstention_flag'])} commit={new[k]['commit']} settle={new[k]['settle']} withhold={new[k]['withhold']}")
    if a.out:
        Path(a.out).write_text(json.dumps({f"{t}|s{s}": v for (t, s), v in new.items()}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
