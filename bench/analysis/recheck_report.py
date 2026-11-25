"""What the equal-budget control `codex+recheck` did (E2_REPORT.md, E2g): re-check turns per run, why
each run stopped re-checking, and its input tokens against the target and against v4.1's runs.

  python3 -m bench.analysis.recheck_report results/e2g_loca_test results/e2g_loca_fresh \\
      [--v41 results/e2d_loca_test:compass --v41 results/e2d_loca_fresh:compass] [--json out.json]

Stop reasons: `target` (input tokens reached the target), `cap` (recheck_max re-check turns sent),
`clock` (under RECHECK_MIN_LEFT_S of wall clock left), or the run's exit reason when a turn did not
complete (timeout, failed, ...).
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
from collections import Counter, defaultdict
from pathlib import Path


def runs(exp: Path, method: str) -> dict:
    out = {}
    for t, s, st, rd, sc in sqlite3.connect(exp / "jobs.sqlite").execute(
            "select task_id, seed, status, run_dir, score from jobs where method = ?", (method,)):
        if st != "done" or not rd:
            continue
        out[(t, int(s))] = {"run": json.loads((Path(rd) / "run.json").read_text()), "p": json.loads(sc)["primary"]}
    return out


def stop_reason(run: dict) -> str:
    st = run.get("settings") or {}
    target, cap = st.get("recheck_target_input_tokens") or 0, st.get("recheck_max") or 0
    kinds = [i["kind"] for i in run.get("invocations") or []]
    used = (run.get("usage") or {}).get("input_tokens") or 0
    if run.get("exit_reason") != "completed":
        return str(run.get("exit_reason"))
    if used >= target:
        return "target"
    if kinds.count("recheck") >= cap:
        return "cap"
    return "clock"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("exps", nargs="+", type=Path)
    ap.add_argument("--method", default="codex+recheck")
    ap.add_argument("--v41", action="append", default=[], help="EXP:METHOD of the runs whose tokens were matched")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    R = {}
    for e in a.exps:
        R.update(runs(e, a.method))
    V = {}
    for spec in a.v41:
        e, m = spec.rsplit(":", 1)
        V.update(runs(Path(e), m))
    by_scale = defaultdict(list)
    for (t, s), r in R.items():
        by_scale[t.split("-")[1]].append(((t, s), r))
    J = {"scales": {}}
    print("| scale | runs | solved | re-checks (median, max) | stop: target / cap / clock / other | "
          "median input / target | input vs v4.1 (total) |")
    print("|---|---|---|---|---|---|---|")
    for sc in sorted(by_scale, key=lambda x: int(x.rstrip("k"))):
        rs = by_scale[sc]
        n_re = [[i["kind"] for i in r["run"]["invocations"]].count("recheck") for _, r in rs]
        why = Counter(stop_reason(r["run"]) for _, r in rs)
        ratio = [r["run"]["usage"]["input_tokens"] / r["run"]["settings"]["recheck_target_input_tokens"] for _, r in rs]
        mine = sum(r["run"]["usage"]["input_tokens"] for _, r in rs)
        theirs = sum(V[k]["run"]["usage"]["input_tokens"] + (((V[k]["run"].get("layer") or {}).get("design") or {})
                                                              .get("input_tokens") or 0) for k, _ in rs if k in V)
        other = sum(v for k, v in why.items() if k not in ("target", "cap", "clock"))
        J["scales"][sc] = {"runs": len(rs), "solved": sum(r["p"] for _, r in rs), "rechecks": n_re,
                           "stop": dict(why), "median_ratio_to_target": statistics.median(ratio),
                           "input_total": mine, "v41_input_total": theirs}
        vs = f"{mine / theirs:.2f}x" if theirs else "—"
        print(f"| {sc} | {len(rs)} | {sum(r['p'] for _, r in rs):.0f} | {statistics.median(n_re):.0f}, {max(n_re)} | "
              f"{why['target']} / {why['cap']} / {why['clock']} / {other} | {statistics.median(ratio):.2f} | {vs} |")
    if a.json:
        Path(a.json).write_text(json.dumps(J, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
