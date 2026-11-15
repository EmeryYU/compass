#!/usr/bin/env python3
"""Stop: the C4 stop gate (compass/finalize/stop_gate.py). Logs every attempted stop; blocks a
withheld final answer (at most twice), with C1 unsettled required cells (at most once), and, when
the task allows it, an abstention not backed by a search for each condition (at most once).
Off with --ablate budget or --ablate stopgate."""
from __future__ import annotations

import json
from pathlib import Path

from common import args_state, config, emit_stop_block, log, read_event, update_json  # noqa: E402

from compass.epistemic import cells  # noqa: E402
from compass.epistemic.ledger import Ledger  # noqa: E402
from compass.finalize import policy, stop_gate  # noqa: E402
from compass.store.store import Store  # noqa: E402

state = args_state()
ev = read_event()
ablate = set(config(state).get("ablate") or [])
msg = ev.get("last_assistant_message") or ""
block, kind = None, "logged"
if not ({"budget", "stopgate"} & ablate):
    budget = json.loads((state / "budget.json").read_text()) if (state / "budget.json").exists() else {}
    ws = Path(budget.get("workspace") or ev.get("cwd") or ".")
    epistemic = "epistemic" not in ablate
    evaluation = cells.evaluate(ws, Ledger.from_store(Store(state), ws)) if epistemic else None
    c = policy.clock(state)
    try:  # C1's design call records whether the task allows answering "nothing qualifies" (v4)
        abstention = bool(json.loads((state / "design.json").read_text()).get("design", {}).get("abstention_allowed"))
    except (OSError, ValueError, AttributeError):
        abstention = False
    result = []
    update_json(state / "stop_gate.json", lambda g: result.append(stop_gate.decide(
        msg, gate=g, ev=evaluation, fraction_used=c["fraction_used"] if c else None, epistemic=epistemic,
        abstention_allowed=abstention)) or g)
    block, kind = result[0]
log(state, "stop", stop_hook_active=ev.get("stop_hook_active"), gate=kind, blocked=bool(block),
    last_message=msg[:2000])
if block:
    emit_stop_block(block)
