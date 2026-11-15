#!/usr/bin/env python3
"""PostToolUse, after every tool call:
  * structure check of data_structures/ (base);
  * C1 (unless --ablate epistemic): invariant and transition check of epistemic cells against the
    ledger of what was actually inspected; a coverage sample for the budget;
  * C4 (unless --ablate budget): finalization notices when the recommendation becomes converge or
    finalize (each kind once), with the top gaps. Without C4, the P2 base's plain 80% / 95% notices.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from common import args_state, config, emit, log, read_event, update_json  # noqa: E402

from compass.structures import validator  # noqa: E402

state = args_state()
ev = read_event()
ablate = set(config(state).get("ablate") or [])
calls = update_json(state / "calls.json", lambda d: {"n": d.get("n", 0) + 1})["n"]
budget = json.loads((state / "budget.json").read_text()) if (state / "budget.json").exists() else {}
ws = Path(budget.get("workspace") or ev.get("cwd") or ".")
notes = []

issues = validator.check(ws)
if issues:
    notes.append("data_structures/ check found problems; fix them:\n- " + "\n- ".join(issues))

evaluation = None
if "epistemic" not in ablate:
    from compass.epistemic import cells
    from compass.epistemic.ledger import Ledger
    from compass.finalize import policy
    from compass.store.store import Store
    evaluation = cells.evaluate(ws, Ledger.from_store(Store(state), ws))
    if evaluation["epistemic_structures"]:
        snap_path = state / "cells_snapshot.json"
        before = json.loads(snap_path.read_text()) if snap_path.exists() else {}
        after = cells.snapshot(ws)
        snap_path.write_text(json.dumps(after))
        bad = cells.transition_violations(before, after) + evaluation["violations"]
        if bad:
            notes.append("Epistemic cells with problems (they do not count as settled until fixed):\n- "
                         + "\n- ".join(bad[:8]) + (f"\n- ... and {len(bad) - 8} more" if len(bad) > 8 else ""))
        policy.record_coverage(state, evaluation["coverage"])

if budget and "budget" not in ablate:
    from compass.finalize import policy
    rec = policy.recommend(state, evaluation)
    level = rec["recommendation"]
    key = level if level == "converge" else (f"finalize:{rec['reason'].split(':')[0][:24]}" if level == "finalize" else None)
    if key:
        fired = update_json(state / "notices.json", lambda d: d)
        if key not in fired:
            update_json(state / "notices.json", lambda d: {**d, key: time.time()})
            c = policy.clock(state)
            left = f"~{int(c['remaining_s'] // 60)} min left" if c else ""
            gaps = ""
            if evaluation and evaluation.get("gaps"):
                gaps = "\nOpen required cells: " + "; ".join(f"{g['cell']} ({g['status']})" for g in evaluation["gaps"][:6])
            if level == "converge":
                notes.append(f"[compass budget] Converge ({rec['reason']}; {left}): finish the highest-value remaining "
                             f"items, record the rest with their epistemic state, and make sure the deliverable the task "
                             f"asks for exists." + gaps)
            else:
                notes.append(f"[compass budget] Finalize now ({rec['reason']}; {left}): write the deliverable the task "
                             f"asks for from what you have, state what is missing and why, and give the final answer."
                             + gaps)
elif budget:  # P2 base behavior: plain time notices
    frac = (time.time() - budget["started"]) / max(1.0, budget["deadline"] - budget["started"])
    remaining = int(budget["deadline"] - time.time())
    for mark in (0.8, 0.95):
        if frac >= mark:
            fired = update_json(state / "notices.json", lambda d: d)
            if str(mark) not in fired:
                update_json(state / "notices.json", lambda d: {**d, str(mark): time.time()})
                notes.append(f"Time check: {int(frac * 100)}% of this task's time is used (~{remaining // 60} min "
                             f"left). " + ("Converge: finish the highest-value remaining work and make sure the "
                                           "deliverable exists." if mark == 0.8 else
                                           "Finish now: write the final deliverable from what you have."))

log(state, "post_tool_use", tool=ev.get("tool_name"), calls=calls, issues=len(issues),
    coverage=evaluation.get("coverage") if evaluation else None)
emit("PostToolUse", "\n\n".join(notes) if notes else None)
