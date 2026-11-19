"""What C4 did in COMPASS runs: stop-gate blocks and finalization notices, and how much of the wall
clock the runs used (ATTRIBUTION_REPORT.md).

  python3 -m bench.analysis.gate_report results/officeqa_test:compass results/dataspace_test:compass-noviews ...

Per experiment and method (all scored runs):
  runs, solved                 a run counts as solved when its primary score is > 0
  past 80% of wall clock       runs that reached C4's time-based notices (converge at 80%, finalize at 95%)
  runs with a block            runs the stop gate blocked at least once (compass/stop_gate.json)
  blocks                       by check: withhold, settle, commit, verify (and provenance on C2/C3 branches)
  notices                      finalization notices fired (compass/notices.json), by reason
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path


def summarize(exp: Path, method: str) -> dict:
    out = {"runs": 0, "solved": 0, "past_80": 0, "with_block": 0, "solved_with_block": 0,
           "blocks": Counter(), "notices": Counter()}
    for rd, sc in sqlite3.connect(exp / "jobs.sqlite").execute(
            "select run_dir, score from jobs where method=? and status='done'", (method,)):
        rd = Path(rd)
        run = json.loads((rd / "run.json").read_text())
        solved = (json.loads(sc).get("primary") or 0) > 0
        out["runs"] += 1
        out["solved"] += solved
        limit = (run.get("settings") or {}).get("wall_clock_s") or 3600
        out["past_80"] += (run.get("wall_clock_used_s") or 0) > 0.8 * limit
        state = rd / "compass"
        gate = json.loads((state / "stop_gate.json").read_text()) if (state / "stop_gate.json").exists() else {}
        blocks = {k: v for k, v in gate.items() if isinstance(v, int) and v > 0}
        out["blocks"].update(blocks)
        if blocks:
            out["with_block"] += 1
            out["solved_with_block"] += solved
        notices = json.loads((state / "notices.json").read_text()) if (state / "notices.json").exists() else {}
        out["notices"].update(notices.keys())
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("specs", nargs="+", help="results/<experiment>:<method>")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    J = {}
    print("| experiment | method | runs | solved | past 80% of wall | runs with a block (solved) | blocks | notices |")
    print("|---|---|---|---|---|---|---|---|")
    for spec in a.specs:
        exp, method = spec.rsplit(":", 1)
        s = summarize(Path(exp), method)
        J[spec] = {**s, "blocks": dict(s["blocks"]), "notices": dict(s["notices"])}
        print(f"| {Path(exp).name} | `{method}` | {s['runs']} | {s['solved']} | {s['past_80']} | "
              f"{s['with_block']} ({s['solved_with_block']}) | {dict(s['blocks'])} | {dict(s['notices'])} |")
    if a.json:
        Path(a.json).write_text(json.dumps(J, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
