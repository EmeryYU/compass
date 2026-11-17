"""E5 on OfficeQA: majority vote over repeated runs of one method, against another method's single run.

  python3 -m bench.analysis.vote_report --vote codex --exps results/officeqa_test results/officeqa_e5 \
      --against compass --against-exp results/officeqa_test [--json out.json]

Vote rule (pre-registered in OFFICEQA_SETUP.md §7):
  * two answers agree if the official scorer at tolerance 0 accepts each one with the other as the gold;
  * a run without a <FINAL_ANSWER> tag does not vote;
  * the largest group of agreeing answers wins; a tie (three different answers included) goes to the
    group with the lowest seed; the group's answer is its lowest-seed member's answer;
  * if no run is tagged, the question counts as wrong.
Reports each seed alone, the vote, "any of k" (an oracle upper bound), tolerance levels, exact McNemar
against the other method, and input tokens.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path

from bench.adapters.officeqa import reward_module
from bench.analysis.paired_report import boot_ci, mcnemar

TOLS = ("0", "0.001", "0.01", "0.05")


def runs(exp: Path, method: str) -> list[dict]:
    out = []
    for t, seed, st, sc, rd in sqlite3.connect(exp / "jobs.sqlite").execute(
            "select task_id, seed, status, score, run_dir from jobs where method=?", (method,)):
        if st != "done":
            print(f"NOT DONE {exp.name} {t} {method} s{seed}: {st}")
            continue
        s = json.loads(sc)
        rd = Path(rd)
        ans = rd / "result" / "answer.txt"
        run = json.loads((rd / "run.json").read_text())
        out.append(dict(task=t, seed=int(seed), score=s, completion=ans.read_text(errors="replace") if ans.exists() else "",
                        inp=((run.get("usage") or {}).get("input_tokens") or 0)
                        + (((run.get("layer") or {}).get("design") or {}).get("input_tokens") or 0)))
    return out


def agree(rw, a: str, b: str) -> bool:
    try:
        return (rw.score_answer(a, f"<FINAL_ANSWER>{b}</FINAL_ANSWER>", tolerance=0) == 1
                and rw.score_answer(b, f"<FINAL_ANSWER>{a}</FINAL_ANSWER>", tolerance=0) == 1)
    except Exception:
        return False


def vote(rw, rs: list[dict]) -> dict | None:
    """The winning run (its lowest-seed member), or None when no run is tagged."""
    groups: list[list[dict]] = []
    for r in sorted(rs, key=lambda r: r["seed"]):
        if not re.search(r"<FINAL_ANSWER>", r["completion"], re.IGNORECASE):
            continue
        final, _ = rw.extract_final_answer_from_xml(r["completion"])
        r["final"] = final.strip()
        for g in groups:
            if agree(rw, g[0]["final"], r["final"]):
                g.append(r)
                break
        else:
            groups.append([r])
    if not groups:
        return None
    best = max(groups, key=lambda g: (len(g), -g[0]["seed"]))
    return dict(best[0], group_size=len(best), n_groups=len(groups))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vote", required=True)
    ap.add_argument("--exps", nargs="+", required=True)
    ap.add_argument("--against", required=True)
    ap.add_argument("--against-exp", required=True)
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    rw = reward_module()
    by_task = defaultdict(list)
    for e in a.exps:
        for r in runs(Path(e), a.vote):
            by_task[r["task"]].append(r)
    other = {r["task"]: r for r in runs(Path(a.against_exp), a.against)}
    seeds = sorted({r["seed"] for rs in by_task.values() for r in rs})
    tasks = sorted(t for t in by_task if t in other and len(by_task[t]) == len(seeds))
    if len(tasks) < len(by_task):
        print(f"skipping {len(by_task) - len(tasks)} question(s) without all {len(seeds)} runs or no '{a.against}' run")
    J = {"n": len(tasks), "seeds": seeds, "single": {}, "vote": {}, "any": {}, "against": {}}
    print(f"{len(tasks)} questions, `{a.vote}` seeds {seeds}, against `{a.against}` ({a.against_exp})\n")
    print("| Run | exact | ≤0.1% | ≤1% | ≤5% | median input per question |")
    print("|---|---|---|---|---|---|")
    for s in seeds:
        rs = [next(r for r in by_task[t] if r["seed"] == s) for t in tasks]
        tol = {k: sum(r["score"]["by_tolerance"][k] for r in rs) for k in TOLS}
        J["single"][s] = tol
        print(f"| `{a.vote}` seed {s} | {tol['0']:.0f} | {tol['0.001']:.0f} | {tol['0.01']:.0f} | {tol['0.05']:.0f} | "
              f"{statistics.median(r['inp'] for r in rs) / 1e3:,.0f}K |")
    V = {t: vote(rw, by_task[t]) for t in tasks}
    vtol = {k: sum((V[t]["score"]["by_tolerance"][k] if V[t] else 0) for t in tasks) for k in TOLS}
    any_ = {k: sum(max(r["score"]["by_tolerance"][k] for r in by_task[t]) for t in tasks) for k in TOLS}
    vin = [sum(r["inp"] for r in by_task[t]) for t in tasks]
    J["vote"], J["any"] = vtol, any_
    print(f"| **`{a.vote}` majority of {len(seeds)}** | **{vtol['0']:.0f}** | {vtol['0.001']:.0f} | {vtol['0.01']:.0f} | "
          f"{vtol['0.05']:.0f} | {statistics.median(vin) / 1e3:,.0f}K (sum of {len(seeds)}) |")
    print(f"| `{a.vote}` any of {len(seeds)} (oracle) | {any_['0']:.0f} | {any_['0.001']:.0f} | {any_['0.01']:.0f} | "
          f"{any_['0.05']:.0f} | — |")
    otol = {k: sum(other[t]["score"]["by_tolerance"][k] for t in tasks) for k in TOLS}
    print(f"| `{a.against}` | {otol['0']:.0f} | {otol['0.001']:.0f} | {otol['0.01']:.0f} | {otol['0.05']:.0f} | "
          f"{statistics.median(other[t]['inp'] for t in tasks) / 1e3:,.0f}K |")
    ps = [(int((V[t]["score"]["primary"] if V[t] else 0) == 1), int(other[t]["score"]["primary"] == 1)) for t in tasks]
    b = sum(1 for x, y in ps if x and not y)
    c = sum(1 for x, y in ps if y and not x)
    d = (sum(y for _, y in ps) - sum(x for x, _ in ps)) / len(ps)
    lo, hi = boot_ci(ps)
    J["against"] = {"only_vote": b, "only_other": c, "diff": d, "ci": [lo, hi], "p": mcnemar(b, c),
                    "other_exact": otol["0"], "input_ratio": statistics.median(vin) / statistics.median(other[t]["inp"] for t in tasks)}
    print(f"\n`{a.against}` vs `{a.vote}` majority: {c} / {b} (wins / losses), Δ = {100 * d:+.1f} "
          f"({100 * lo:+.1f} to {100 * hi:+.1f}), McNemar p = {mcnemar(b, c):.3f}")
    n_unanimous = sum(1 for t in tasks if V[t] and V[t]["group_size"] == len(seeds))
    n_split = sum(1 for t in tasks if V[t] and V[t]["n_groups"] == len([r for r in by_task[t] if 'final' in r]) and V[t]["n_groups"] > 1)
    print(f"vote: unanimous {n_unanimous}, all different {n_split}, no tagged run {sum(1 for t in tasks if not V[t])}")
    if a.json:
        Path(a.json).write_text(json.dumps(J, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
