"""Codex without code-only mode (`codex-nocode`; BASELINES_REPORT.md, pre-registered): the planned
comparisons and the LOCA mechanism counts.

  python3 -m bench.analysis.nocode_report [--json out.json]

Planned comparisons, per benchmark: `codex`, `codex+clm` and `codex+scroll` each against
`codex-nocode`, with Holm over the three. Exact McNemar on the paired items; on DataSpace a sign
test over the 45 tasks, each scored by its two runs (pooled pairs are printed for reference).
v4.1 against `codex-nocode` is printed as a secondary line.

Mechanism, `codex` against `codex-nocode`: compactions per run (run.json), the first request's
input tokens (harness/per_request_usage.json) and task-tool calls per run (harness/mcp_log, which
the relay writes in both modes), by LOCA scale.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path

from bench.analysis.baselines_report import load
from bench.analysis.dataspace_report import sign_test
from bench.analysis.paired_report import mcnemar

R = "results/"
BENCH = {
    "LOCA": [R + "e2d_loca_test:compass=v4.1", R + "e2d_loca_fresh:compass=v4.1",
             R + "e2f_loca_test:codex", R + "e2f_loca_fresh:codex",
             R + "baselines_loca_test:codex+clm,codex+scroll", R + "baselines_loca_fresh:codex+clm,codex+scroll",
             R + "nocode_loca_test:codex-nocode", R + "nocode_loca_fresh:codex-nocode"],
    "OfficeQA": [R + "officeqa_test:compass=v4.1,codex", R + "baselines_officeqa_test:codex+clm,codex+scroll",
                 R + "nocode_officeqa_test:codex-nocode"],
    "CompLit": [R + "complit_test:compass=v4.1,codex", R + "baselines_complit_test:codex+clm,codex+scroll",
                R + "nocode_complit_test:codex-nocode"],
    "DataSpace": [R + "dataspace_test:compass-noviews=v4.1,codex",
                  R + "baselines_dataspace_test:codex+clm,codex+scroll", R + "nocode_dataspace_test:codex-nocode"],
}
REF = "codex-nocode"
PLANNED = ("codex", "codex+clm", "codex+scroll")
MECH = {"LOCA": [("e2f_loca_test", "codex"), ("e2f_loca_fresh", "codex"),
                 ("nocode_loca_test", REF), ("nocode_loca_fresh", REF)],
        "OfficeQA": [("officeqa_test", "codex"), ("nocode_officeqa_test", REF)],
        "CompLit": [("complit_test", "codex"), ("nocode_complit_test", REF)],
        "DataSpace": [("dataspace_test", "codex"), ("nocode_dataspace_test", REF)]}


def holm(ps: list[float]) -> list[float]:
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    adj, run = [0.0] * len(ps), 0.0
    for r, i in enumerate(order):
        run = max(run, min(1.0, (len(ps) - r) * ps[i]))
        adj[i] = run
    return adj


def compare(bench: str, done: dict, items: list, m: str) -> dict:
    both = [i for i in items if (*i, m) in done and (*i, REF) in done]
    w = sum(1 for i in both if done[(*i, m)] and not done[(*i, REF)])
    lo = sum(1 for i in both if done[(*i, REF)] and not done[(*i, m)])
    out = {"n": len(both), "solved": sum(done[(*i, m)] for i in both), "ref_solved": sum(done[(*i, REF)] for i in both),
           "wins": w, "losses": lo, "mcnemar_p": mcnemar(w, lo)}
    out["diff"] = (out["solved"] - out["ref_solved"]) / max(len(both), 1)
    if bench == "DataSpace":
        per = defaultdict(lambda: [0, 0])
        for t, s in both:
            per[t][0] += done[(t, s, m)]
            per[t][1] += done[(t, s, REF)]
        out["task_wins"] = sum(1 for a, b in per.values() if a > b)
        out["task_losses"] = sum(1 for a, b in per.values() if a < b)
        out["p"] = sign_test(out["task_wins"], out["task_losses"])
    else:
        out["p"] = out["mcnemar_p"]
    return out


def mechanism(bench: str) -> dict:
    by = defaultdict(list)
    for exp, method in MECH[bench]:
        for t, rd in sqlite3.connect(Path(R) / exp / "jobs.sqlite").execute(
                "select task_id, run_dir from jobs where method=? and status='done'", (method,)):
            rd = Path(rd)
            try:
                run = json.loads((rd / "run.json").read_text())
                reqs = json.loads((rd / "harness" / "per_request_usage.json").read_text())
            except (OSError, ValueError):
                continue
            calls = sum(sum(1 for line in f.read_text().splitlines() if line.strip())
                        for f in (rd / "harness" / "mcp_log").glob("*/calls.jsonl"))
            row = (len(run.get("compactions") or []), reqs[0]["input_tokens"] if reqs else 0, calls)
            keys = ["all"] + ([t.split("-")[1]] if bench == "LOCA" else [])
            for k in keys:
                by[(method, k)].append(row)
    out = {}
    for (method, k), rows in sorted(by.items()):
        out[f"{method} {k}"] = {"n": len(rows), "mean_compactions": statistics.mean(r[0] for r in rows),
                                "median_first_request": statistics.median(r[1] for r in rows),
                                "median_tool_calls": statistics.median(r[2] for r in rows),
                                "mean_tool_calls": statistics.mean(r[2] for r in rows)}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    J = {}
    for bench, specs in BENCH.items():
        D = {}
        for s in specs:
            D.update(load(s))
        done = {k: v["solved"] for k, v in D.items() if v["status"] == "done"}
        items = sorted({(t, s) for t, s, _ in D})
        rows = {m: compare(bench, done, items, m) for m in PLANNED}
        for m, pa in zip(PLANNED, holm([rows[m]["p"] for m in PLANNED])):
            rows[m]["holm_p"] = pa
        rows["v4.1 (secondary)"] = compare(bench, done, items, "v4.1")
        J[bench] = {"planned": rows, "mechanism": mechanism(bench)}
        print(f"\n## {bench} ({len(items)} items)\n")
        for m, r in rows.items():
            ds = f"tasks {r['task_wins']}/{r['task_losses']} (sign test), " if "task_wins" in r else ""
            hp = f", Holm p = {r['holm_p']:.3f}" if "holm_p" in r else ""
            print(f"- {m} vs {REF}: {r['solved']} vs {r['ref_solved']} of {r['n']}, Δ {100 * r['diff']:+.1f} points; "
                  f"{ds}pairs {r['wins']}/{r['losses']} (McNemar p = {r['mcnemar_p']:.3f}); p = {r['p']:.4f}{hp}")
        print("\n| Method | runs | compactions per run | median first request | median task-tool calls | mean |"
              "\n|---|---|---|---|---|---|")
        for k, v in J[bench]["mechanism"].items():
            print(f"| {k} | {v['n']} | {v['mean_compactions']:.2f} | {v['median_first_request'] / 1e3:.1f}K | "
                  f"{v['median_tool_calls']:g} | {v['mean_tool_calls']:.1f} |")
    if a.json:
        Path(a.json).write_text(json.dumps(J, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
