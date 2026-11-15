#!/usr/bin/env python3
"""Scores smoke-task run folders (from `ours run` or `codexrun run`) against gold.json.

  python3 bench/smoke/score.py RUNS_DIR [RUNS_DIR ...]   -> one JSON line per run
"""
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
GOLD = json.load(open(os.path.join(HERE, "gold.json")))


def score(run_dir):
    d = json.load(open(os.path.join(run_dir, "run.json")))
    try:
        ans = open(os.path.join(run_dir, "result", "answer.txt")).read()
    except OSError:
        ans = ""
    correct = sum(1 for c, ceo in GOLD.items() if re.search(re.escape(c) + r"[^\n]*?" + re.escape(ceo), ans))
    # Lenient: also accept the company name without its numeric suffix ("Northfield Labs"),
    # when that stripped name is unique among the gold companies.
    stripped = {c: re.sub(r"\s+\d+$", "", c) for c in GOLD}
    unique = {s for s in stripped.values() if list(stripped.values()).count(s) == 1}
    lenient = sum(1 for c, ceo in GOLD.items()
                  if re.search(re.escape(c) + r"[^\n]*?" + re.escape(ceo), ans)
                  or (stripped[c] in unique and re.search(r"(^|\|)\s*" + re.escape(stripped[c]) + r"\s*\|[^\n]*?"
                                                           + re.escape(ceo), ans, re.M)))
    u = d.get("usage") or {}
    comp = d.get("compactions")
    return {"run": os.path.basename(run_dir), "harness": (d.get("harness") or {}).get("name"),
            "exit_reason": d.get("exit_reason"), "exit_detail": d.get("exit_detail"),
            "correct": correct, "correct_lenient": lenient, "of": len(GOLD),
            "input_tokens": u.get("input_tokens"),
            "cached": u.get("cached_input_tokens", (u.get("input_tokens_details") or {}).get("cached_tokens")),
            "output_tokens": u.get("output_tokens"),
            "steps": (d.get("trace") or {}).get("steps"), "calls": (d.get("trace") or {}).get("calls"),
            "compactions": comp if comp is not None else None,
            "started": d.get("started"), "ended": d.get("ended")}


if __name__ == "__main__":
    for root in sys.argv[1:]:
        for rd in sorted(glob.glob(os.path.join(root, "*"))):
            if os.path.exists(os.path.join(rd, "run.json")):
                print(json.dumps(score(rd)))
