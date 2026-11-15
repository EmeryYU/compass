#!/usr/bin/env python3
"""SessionStart (matcher "compact"): right after a compaction, give the agent a state digest:
its objectives, its data structures, its saved results, what is stored, and the time left.

Thrash guard (from the P3 dev check, LOCA 16K/128K): with the store one line of code away, the
agent re-read every stored result after each compaction and printed it, so the window refilled
in a few requests and compacted again before the printed data was used (up to 20 compactions in
one run, which failed in 141 requests where Codex needed 19). So the digest (1) says when the stored
data is larger than the window and must be filtered in a program, not printed; (2) lists the
agent's own saved results first; (3) warns when this compaction came only a few requests after
the previous one.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from common import args_state, config, emit, log, read_event, update_json  # noqa: E402

from compass.store.store import Store  # noqa: E402

THRASH_REQUESTS = 10   # a compaction this soon after the previous one means the refill was wasted

state = args_state()
ev = read_event()
window = int(config(state).get("context_window") or 0)
budget = json.loads((state / "budget.json").read_text()) if (state / "budget.json").exists() else {}
ws = Path(budget.get("workspace") or ev.get("cwd") or ".")
index = state.parent / "requests" / "index.jsonl"
n_requests = sum(1 for _ in open(index)) if index.exists() else 0
history = update_json(state / "compactions.json",
                      lambda d: {"at": (d.get("at") or []) + [{"t": time.time(), "requests": n_requests}]})["at"]

lines = ["[compass] Your history was just compacted. State kept outside the context:"]
objs = json.loads((state / "objectives.json").read_text()) if (state / "objectives.json").exists() else []
if objs:
    lines.append("Objectives: " + "; ".join(o["objective"] for o in objs))
d = ws / "data_structures"
for desc in sorted(d.glob("*.resource.json")) if d.exists() else []:
    name = desc.name[: -len(".resource.json")]
    data = d / f"{name}.jsonl"
    n = sum(1 for _ in open(data)) if data.exists() else 0
    lines.append(f"- data_structures/{name}.jsonl: {n} entries")
if "epistemic" not in set(config(state).get("ablate") or []):
    from compass.epistemic import cells
    from compass.epistemic.ledger import Ledger
    evaluation = cells.evaluate(ws, Ledger.from_store(Store(state), ws), k_gaps=8)
    if evaluation["epistemic_structures"] and evaluation["required_cells"]:
        lines.append(f"Settled: {evaluation['terminal_cells']} of {evaluation['required_cells']} required cells."
                     + (" Still open: " + "; ".join(g["cell"] + (f" ({g['label']})" if g.get("label") else "")
                                                   for g in evaluation["gaps"]) if evaluation["gaps"] else ""))
store = Store(state)
saved = store.db.execute("SELECT address, tokens FROM objects WHERE kind='saved' ORDER BY updated DESC LIMIT 12").fetchall()
if saved:
    lines.append("Your saved results (start from these): " + ", ".join(f"{a} (~{t} tokens)" for a, t in saved))
s = store.summary()
tool_tokens = sum(g["tokens"] or 0 for g in s["groups"] if g["kind"] == "tool_result")
groups = ", ".join(f"{g['server']}.{g['tool']} x{g['objects']}" for g in s["groups"] if g["kind"] == "tool_result")
if groups:
    lines.append(f"Stored tool results (~{tool_tokens} tokens): {groups}. Use mcp__compass__ls and mcp__compass__ref "
                 f"instead of repeating calls.")
    if window and tool_tokens > window // 2:
        lines.append(f"Together they are larger than half of your context (~{window} tokens), so never print them in "
                     f"bulk: in one program, read them with mcp__compass__ref, filter and compute there, save what you "
                     f"derive with mcp__compass__save (or a data structure), and print only counts and the rows you need.")
if len(history) >= 2 and history[-1]["requests"] - history[-2]["requests"] <= THRASH_REQUESTS:
    gap = history[-1]["requests"] - history[-2]["requests"]
    limit = f" Keep each printed output under ~{window // 10} tokens." if window else ""
    lines.append(f"Warning: this is compaction {len(history)}, only {gap} requests after the previous one. What you "
                 f"printed in between was dropped before you could use it.{limit} Save extracted results before "
                 f"printing them, and do not re-read data you have already processed: work from your saved results.")
if budget:
    lines.append(f"Time left: ~{int(max(0, budget['deadline'] - time.time())) // 60} min.")
log(state, "session_start", source=ev.get("source"), compaction=len(history), requests=n_requests)
emit("SessionStart", "\n".join(lines))
