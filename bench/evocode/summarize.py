#!/usr/bin/env python3
"""Results table for the EvoCode screening: one row per graded cell, then the comparison
of every arm against the full-window Codex run of the same task.

    python3 summarize.py            prints the tables, writes results.md and results.csv

Columns
  rounds     rounds whose reward is 1.0 / rounds in the task (a round not reached counts as failed)
  cases      mean over rounds of passed test cases / all test cases
  old-fail   failing cases that test requirements from earlier rounds (or the starting code)
  new-fail   failing cases that test the requirement introduced in that same round
  regress    times a group of earlier-round cases went from all-passing to not all-passing
  compact    context compactions during the run
"""
import csv
import datetime
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNS = Path(os.environ.get("EVOSCREEN_RUNS", Path.home() / "evocode-screen-runs"))


def load(cell_dir):
    scores = json.loads((cell_dir / "scores.json").read_text())
    launch = json.loads((cell_dir / "launch.json").read_text()) if (cell_dir / "launch.json").exists() else {}
    runs = sorted((cell_dir / "runs").glob("*/run.json"))
    run = json.loads(runs[-1].read_text()) if runs else {}
    compactions = 0
    for f in (runs[-1].parent / "harness/codex_home/sessions").glob("*/*/*/*.jsonl") if runs else []:
        compactions += sum('"type":"compacted"' in l.replace(" ", "") for l in f.read_text(errors="replace").splitlines())
    usage = run.get("usage", {})
    minutes = None
    if run.get("started") and run.get("ended"):
        ts = lambda s: datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        minutes = (ts(run["ended"]) - ts(run["started"])).total_seconds() / 60

    graded = [s for s in scores if s.get("total")]
    old_fail = new_fail = regress = 0
    last_seen = {}  # origin_step -> was it all-passing the last time it was tested
    for s in graded:
        for origin, (passed, total) in s["by_origin"].items():
            if origin == s["round"]:
                new_fail += total - passed
            else:
                old_fail += total - passed
                if last_seen.get(origin) and passed < total:
                    regress += 1
            last_seen[origin] = passed == total
    arm, rep = cell_dir.name.rsplit("-r", 1)
    return {
        "task": cell_dir.parent.name, "arm": arm, "rep": int(rep),
        "exit": run.get("exit_reason") or run.get("status") or "?",
        "n": len(scores),
        "reached": sum(s["mapped"] != "not-run" for s in scores),
        "unmapped": sum(s["mapped"] == "mismatch" for s in scores),
        "rounds": sum(s.get("reward") == 1.0 for s in scores),
        "rewards": [s.get("reward") for s in scores],
        "cases": sum(s["passed"] / s["total"] for s in graded) / len(scores),
        "old_fail": old_fail, "new_fail": new_fail, "regress": regress,
        "compact": compactions,
        "input_M": usage.get("input_tokens", 0) / 1e6,
        # the two harnesses name the cached count differently
        "cached": (usage.get("cached_input_tokens", usage.get("input_tokens_details", {}).get("cached_tokens", 0))
                   / usage["input_tokens"]) if usage.get("input_tokens") else None,
        "output_K": usage.get("output_tokens", 0) / 1e3,
        "minutes": minutes,
        "window": launch.get("context_window"), "model": launch.get("model"),
    }


def fmt(v, spec):
    return "-" if v is None else format(v, spec)


def main():
    rows = [load(p.parent) for p in sorted((RUNS / "cells").glob("*/*/scores.json"))]
    if not rows:
        print("no graded cells yet")
        return
    out = ["| task | arm | rep | exit | rounds | cases | old-fail | new-fail | regress | compact | input M | cached | output K | min |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        flag = f" ({r['unmapped']} unscored)" if r["unmapped"] else ""
        reached = "" if r["reached"] == r["n"] else f", reached {r['reached']}"
        out.append(f"| {r['task']} | {r['arm']} | {r['rep']} | {r['exit']} | {r['rounds']}/{r['n']}{reached}{flag} | "
                   f"{r['cases']:.3f} | {r['old_fail']} | {r['new_fail']} | {r['regress']} | {r['compact']} | "
                   f"{r['input_M']:.2f} | {fmt(r['cached'], '.0%')} | {r['output_K']:.0f} | {fmt(r['minutes'], '.0f')} |")

    out += ["", "Against the full-window Codex run (C-full) of the same task and repeat:", "",
            "| task | arm | rep | rounds lost | cases lost | C-full passes, arm fails | arm passes, C-full fails | extra input |",
            "|---|---|---|---|---|---|---|---|"]
    base = {(r["task"], r["rep"]): r for r in rows if r["arm"] == "C-full"}
    for r in rows:
        b = base.get((r["task"], r["rep"])) or base.get((r["task"], 1))
        if r["arm"] == "C-full" or b is None:
            continue
        lost = sum(x == 1.0 and y != 1.0 for x, y in zip(b["rewards"], r["rewards"]))
        gained = sum(x != 1.0 and y == 1.0 for x, y in zip(b["rewards"], r["rewards"]))
        extra = f"{r['input_M'] / b['input_M']:.2f}x" if b["input_M"] else "-"
        out.append(f"| {r['task']} | {r['arm']} | {r['rep']} | {b['rounds'] - r['rounds']:+d} | "
                   f"{b['cases'] - r['cases']:+.3f} | {lost} | {gained} | {extra} |")
    weak = [f"{r['task']} ({r['rounds']}/{r['n']})" for r in base.values() if r["rounds"] < r["n"]]
    if weak:
        out += ["", "C-full itself fails rounds on: " + ", ".join(weak) +
                ". Failures there are not context-management failures."]
    text = "\n".join(out)
    print(text)
    (HERE / "results.md").write_text(text + "\n")
    with (HERE / "results.csv").open("w", newline="") as f:
        keys = [k for k in rows[0] if k != "rewards"]
        w = csv.DictWriter(f, fieldnames=keys + ["rewards"])
        w.writeheader()
        for r in rows:
            w.writerow({**r, "rewards": " ".join("-" if x is None else str(int(x)) for x in r["rewards"])})


if __name__ == "__main__":
    main()
