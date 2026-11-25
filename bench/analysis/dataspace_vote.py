"""DataSpace E5 (equal budget, DATASPACE_SETUP.md §10): v4.1 against a Codex majority of 3.

  python3 -m bench.analysis.dataspace_vote --v41 results/dataspace_test:compass-noviews \\
      --codex results/dataspace_test results/dataspace_e5 --groups 1,3,4 2,5,6 [--json out.json]

Vote rule (fixed before the runs):
  * a run votes with its deliverable, workspace/prediction.csv; a run without one does not vote;
  * two tables agree if DataSpace's official evaluator, under the task's frozen config, passes each one
    with the other in place of the gold table (the OfficeQA rule, OFFICEQA_SETUP.md §7);
  * runs are taken in seed order; each joins the first group whose first member it agrees with, or
    starts a new group;
  * the largest group wins; a tie goes to the group with the lowest seed;
  * the vote is scored as that group's lowest-seed run was scored; with no vote it is wrong.

Codex group i (e.g. seeds 1,3,4) is paired with v4.1's seed i. Planned test: per task, the runs solved
(0..2) by v4.1 and by the votes; an exact two-sided sign test over the tasks where the counts differ.
Secondary: pooled pairs (exact McNemar), single Codex seeds, any of 3 (an oracle bound, not a fair
comparison), how often the runs agree, tokens, and a date check (Codex seeds 1-2 against 3-6 as
single runs). With one seed per group (`--groups 1 2`) it reproduces §8's v4.1-vs-codex comparison.
Only the configs are read from the release zip; the comparison between runs needs no gold table.
"""
from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import zipfile
from pathlib import Path

from bench.adapters import dataspace as D
from bench.analysis.dataspace_report import load, sign_test


def agree(ev, cfg, a: Path, b: Path) -> bool:
    try:
        return (ev.evaluate_task(config=cfg, prediction_path=a, gold_path=b).passed
                and ev.evaluate_task(config=cfg, prediction_path=b, gold_path=a).passed)
    except Exception:
        return False


def vote(ev, cfg, runs: list[tuple[int, dict]]) -> dict:
    """runs: [(seed, record)] of one task and group. Returns the vote's outcome and its make-up."""
    groups: list[list[tuple[int, dict, Path]]] = []
    for s, r in sorted(runs, key=lambda x: x[0]):
        pred = Path(r["run_dir"]) / "workspace" / "prediction.csv"
        if not pred.exists():
            continue
        for g in groups:
            if agree(ev, cfg, g[0][2], pred):
                g.append((s, r, pred))
                break
        else:
            groups.append([(s, r, pred)])
    if not groups:
        return {"p": 0.0, "seed": None, "group_size": 0, "n_groups": 0, "voters": 0}
    best = max(groups, key=lambda g: (len(g), -g[0][0]))
    return {"p": best[0][1]["p"], "seed": best[0][0], "group_size": len(best), "n_groups": len(groups),
            "voters": sum(len(g) for g in groups)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--v41", required=True, help="EXP:METHOD of the v4.1 runs")
    ap.add_argument("--codex", nargs="+", type=Path, required=True, help="experiments holding `codex` runs")
    ap.add_argument("--groups", nargs="+", required=True, help="Codex seeds per vote, e.g. 1,3,4 2,5,6")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    exp, m41 = a.v41.rsplit(":", 1)
    V = load(Path(exp))[m41]                                  # seed -> task -> record
    C: dict[int, dict] = {}
    for e in a.codex:
        for s, by_task in load(e).get("codex", {}).items():
            if s in C:
                raise SystemExit(f"codex seed {s} appears in two experiments")
            C[s] = by_task
    groups = [[int(x) for x in g.split(",")] for g in a.groups]
    v_seeds = sorted(V)[:len(groups)]
    if len(v_seeds) < len(groups):
        raise SystemExit(f"{len(groups)} groups but only v4.1 seeds {sorted(V)}")
    need = sorted({s for g in groups for s in g})
    missing = [s for s in need if s not in C]
    if missing:
        raise SystemExit(f"no codex runs for seeds {missing}")
    tasks = sorted(set.intersection(*(set(V[s]) for s in v_seeds), *(set(C[s]) for s in need)))
    ev = D.evaluator()
    votes: dict[tuple[str, int], dict] = {}
    with zipfile.ZipFile(D.ZIP) as z, tempfile.TemporaryDirectory(prefix="dscfg-") as tmp:
        for t in tasks:
            tid = t.removeprefix("dataspace-")
            cf = Path(tmp) / f"{tid}.json"
            cf.write_bytes(z.read(f"{D.ROOT_IN_ZIP}/evaluation/configs/{tid}.json"))
            cfg = ev.load_task_config(cf)
            for i, g in enumerate(groups):
                votes[(t, i)] = vote(ev, cfg, [(s, C[s][t]) for s in g])

    J: dict = {"tasks": len(tasks), "groups": groups, "v41_seeds": v_seeds}
    v41 = {(t, i): V[v_seeds[i]][t]["p"] for t in tasks for i in range(len(groups))}
    vv = {k: x["p"] for k, x in votes.items()}
    cv = {t: sum(v41[(t, i)] for i in range(len(groups))) for t in tasks}
    cc = {t: sum(vv[(t, i)] for i in range(len(groups))) for t in tasks}
    w, l = sum(cv[t] > cc[t] for t in tasks), sum(cv[t] < cc[t] for t in tasks)
    pw, pl = sum(v41[k] > vv[k] for k in v41), sum(v41[k] < vv[k] for k in v41)
    n = len(tasks) * len(groups)
    J["planned"] = {"solved": [sum(v41.values()), sum(vv.values())], "of": n, "task_wins": w, "task_losses": l,
                    "sign_p": sign_test(w, l), "pair_wins": pw, "pair_losses": pl, "mcnemar_p": sign_test(pw, pl)}
    print(f"{len(tasks)} tasks x {len(groups)} pairs; Codex groups {groups} against v4.1 seeds {v_seeds}")
    print(f"\nplanned: v4.1 {sum(v41.values()):.0f}/{n} vs Codex vote {sum(vv.values()):.0f}/{n}; tasks better/worse "
          f"{w}/{l}, sign test p = {sign_test(w, l):.3f}; pooled pairs {pw}/{pl}, McNemar p = {sign_test(pw, pl):.3f}")

    single = {s: sum(C[s][t]["p"] for t in tasks) for s in need}
    oracle = sum(max(C[s][t]["p"] for s in g) for t in tasks for g in groups)
    J["single_codex"] = single
    J["any_of_group"] = oracle
    print("\nsingle Codex runs (solved of", len(tasks), "):", single)
    if len(need) > 2:
        early, late = [single[s] for s in need if s <= 2], [single[s] for s in need if s > 2]
        if early and late:
            J["date_check"] = {"seeds_1_2_mean": statistics.mean(early), "seeds_3_up_mean": statistics.mean(late)}
            print(f"date check: seeds 1-2 mean {statistics.mean(early):.1f}, seeds 3+ mean {statistics.mean(late):.1f}")
    print(f"any of the group correct (an oracle bound): {oracle:.0f}/{n}")

    sizes = [x["group_size"] for x in votes.values()]
    J["agreement"] = {"no_vote": sum(1 for x in votes.values() if x["voters"] == 0),
                      "winning_group_sizes": {k: sizes.count(k) for k in sorted(set(sizes))},
                      "all_different": sum(1 for x in votes.values() if x["voters"] > 1 and x["n_groups"] == x["voters"]),
                      "fell_back_to_lowest_seed": sum(1 for x in votes.values()
                                                      if x["voters"] > 1 and x["group_size"] == 1)}
    print("agreement:", J["agreement"])

    v_in = [V[v_seeds[i]][t]["inp"] for t in tasks for i in range(len(groups))]
    c_in = [sum(C[s][t]["inp"] for s in g) for t in tasks for g in groups]
    J["tokens"] = {"v41_total": sum(v_in), "codex_total": sum(c_in), "ratio_total": sum(c_in) / max(1, sum(v_in)),
                   "v41_median": statistics.median(v_in), "codex_median": statistics.median(c_in)}
    print(f"input tokens: Codex groups {sum(c_in) / 1e6:.1f}M vs v4.1 {sum(v_in) / 1e6:.1f}M "
          f"({J['tokens']['ratio_total']:.2f}x); median per pair {statistics.median(c_in) / 1e3:.0f}K vs "
          f"{statistics.median(v_in) / 1e3:.0f}K")
    J["votes"] = [{"task": t, "pair": i, **votes[(t, i)], "v41": v41[(t, i)]} for t in tasks for i in range(len(groups))]
    if a.json:
        Path(a.json).write_text(json.dumps(J, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
