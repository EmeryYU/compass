#!/usr/bin/env python3
"""COMPASS context tools (the ADAPT-equivalent CDI base), as a stdio MCP server named `compass`.

  ls(address="$")              namespaces and stored objects; at a leaf, its profile and provenance
  ref(address, path=None)      the complete stored value (or a field/index path into it)
  save(key, value, metadata)   store a computed result for reuse after compaction
  declare_objective(objective) record a goal or newly found requirement; returns all objectives and
                               the current data structures (structure design arrives with C1)
  budget()                     elapsed and remaining wall clock, tool calls so far, stored objects;
                               with C4: model tokens, coverage, yield, top gaps and a recommendation
C1 (unless --ablate epistemic):
  declare_objective(objective, design)   design = an epistemic structure to create or extend
  mark(structure, key, field, status, ...)   set one cell's epistemic state (checked first)
  gaps(k=20)                   required cells that are not settled, highest weight first

Environment: COMPASS_STATE (state dir), COMPASS_WORKSPACE (agent workspace). Ablations come from
<state>/config.json.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from compass.epistemic import cells  # noqa: E402
from compass.epistemic.ledger import Ledger  # noqa: E402
from compass.finalize import policy  # noqa: E402
from compass.mcp.jsonrpc import serve  # noqa: E402
from compass.store.store import Store  # noqa: E402

STATE = Path(os.environ["COMPASS_STATE"])
WS = Path(os.environ.get("COMPASS_WORKSPACE", "."))
store = Store(STATE)
try:
    ABLATE = set(json.loads((STATE / "config.json").read_text()).get("ablate") or [])
except (OSError, ValueError):
    ABLATE = set()
EPISTEMIC, C4 = "epistemic" not in ABLATE, "budget" not in ABLATE

TOOLS = [
    {"name": "ls", "description": "List stored context data. At '$' or a namespace (e.g. '$.directory') it lists "
     "children with object counts and token sizes; at a leaf address it describes the stored value's fields, types, "
     "sizes and the call that produced it. Every task-tool result is stored automatically, in full.",
     "inputSchema": {"type": "object", "properties": {"address": {"type": "string", "default": "$"}}}},
    {"name": "ref", "description": "Return a stored value in full (JSON), or one field/index of it via `path` "
     "(e.g. 'items[3].name'). Use it inside programs to compute over stored data without printing it.",
     "inputSchema": {"type": "object", "properties": {"address": {"type": "string"}, "path": {"type": "string"}},
                     "required": ["address"]}},
    {"name": "save", "description": "Store a computed result (any JSON value) under $.saved.<key> so it survives "
     "context compaction. Returns its address.",
     "inputSchema": {"type": "object", "properties": {"key": {"type": "string"}, "value": {},
                                                      "metadata": {"type": "object"}},
                     "required": ["key", "value"]}},
    {"name": "declare_objective", "description": "Record a goal, or a requirement discovered while working, in "
     "plain language. Returns every objective so far and the data structures under data_structures/.",
     "inputSchema": {"type": "object", "properties": {"objective": {"type": "string"}}, "required": ["objective"]}},
    {"name": "budget", "description": "Elapsed and remaining wall-clock time for this task, tool calls so far, and "
     "how much data is stored.",
     "inputSchema": {"type": "object", "properties": {}}},
]

DESIGN_SCHEMA = {
    "type": "object", "description": "An epistemic structure for the things this objective needs you to find out: "
    "one entry per item, one field per fact. Creates data_structures/<name>.jsonl and its descriptor (or adds fields). "
    "To update an existing structure (e.g. its expected_rows), `name` plus the changed keys is enough.",
    "properties": {
        "name": {"type": "string"}, "kind": {"type": "string", "enum": ["table", "list", "map", "tree", "graph"]},
        "description": {"type": "string"},
        "primaryKey": {"type": "array", "items": {"type": "string"}},
        "fields": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "type": {"type": "string"}, "description": {"type": "string"},
            "required": {"type": "boolean", "description": "must be settled before the task is done (default true)"},
            "weight": {"type": "number"}}, "required": ["name"]}},
        "corroboration": {"type": "boolean", "description": "require two independent sources per value"},
        "expected_rows": {"type": "integer", "description": "how many entries the objective expects, if known"},
        "size_source": {"description": "for a coverage table: the stored address (or list of addresses) of the "
                        "listing that returns the whole set; expected_rows is checked against it"},
        "size_quote": {"type": "string", "description": "the exact text in size_source that states the count, "
                       "e.g. 'Total rows: 1995' (when the count is stated rather than listed)"}},
    "required": ["name"]}
REF_LIST = {"type": "array", "items": {"type": "string"},
            "description": "stored addresses ($.server.tool.name_ab12cd, from the last line of each tool result), "
                           "optionally with #part, or file:<path>"}
EPISTEMIC_TOOLS = [
    {"name": "mark", "description": "Set the epistemic state of one cell (one field of one entry) of an epistemic "
     "structure; creates the entry if needed. Statuses: SEARCHED (looked in `scope`, not found yet), FOUND (`value` "
     "+ `sources`), CORROBORATED (two documents agree), ABSENT (not in any of `scope`; the value is cleared), "
     "CONFLICTING (`candidates` disagree), RESOLVED (conflict settled by `rule`; `value` is one candidate). Scopes, "
     "sources and candidates accumulate across calls. The state is checked before it is written: an ABSENT scope or "
     "a source must be something you actually inspected.",
     "inputSchema": {"type": "object", "properties": {
         "structure": {"type": "string"},
         "key": {"description": "the entry's primary key value, or an object {key_field: value} for composite keys"},
         "field": {"type": "string"},
         "status": {"type": "string", "enum": ["SEARCHED", "FOUND", "CORROBORATED", "ABSENT", "CONFLICTING", "RESOLVED"]},
         "value": {"description": "the cell value (FOUND, CORROBORATED, RESOLVED)"},
         "scope": REF_LIST, "sources": REF_LIST,
         "candidates": {"type": "array", "items": {"type": "object", "properties": {"v": {}, "src": {"type": "string"}}}},
         "rule": {"type": "string"}, "note": {"type": "string"}},
         "required": ["structure", "key", "field", "status"]}},
    {"name": "gaps", "description": "Required cells that are not settled yet (UNEXPLORED, SEARCHED, CONFLICTING, or "
     "invalid), highest weight first, with the scope searched so far; plus overall coverage.",
     "inputSchema": {"type": "object", "properties": {"k": {"type": "integer", "default": 20}}}},
]
if EPISTEMIC:
    for t in TOOLS:
        if t["name"] == "declare_objective":
            t["description"] = ("Record a goal, or a requirement discovered while working, in plain language. With "
                                "`design`, also create the epistemic structure that tracks what this goal needs you "
                                "to find out. Returns every objective so far and the data structures.")
            t["inputSchema"]["properties"]["design"] = DESIGN_SCHEMA
    TOOLS += EPISTEMIC_TOOLS
if C4:
    for t in TOOLS:
        if t["name"] == "budget":
            t["description"] = ("Time left, model tokens used, and (with epistemic structures) weighted coverage of "
                                "required cells, recent progress, the top gaps, and a recommendation: continue, "
                                "converge or finalize.")


def structures() -> list[dict]:
    d = WS / "data_structures"
    out = []
    for desc in sorted(d.glob("*.resource.json")) if d.exists() else []:
        name = desc.name[: -len(".resource.json")]
        data = d / f"{name}.jsonl"
        try:
            meta = json.loads(desc.read_text())
        except ValueError:
            meta = {}
        out.append({"name": name, "kind": meta.get("ctx:kind"), "file": str(data.relative_to(WS)),
                    "entries": sum(1 for _ in open(data)) if data.exists() else 0})
    return out


def ledger() -> Ledger:
    return Ledger.from_store(store, WS)


def evaluation(k: int = 20) -> dict | None:
    return cells.evaluate(WS, ledger(), k_gaps=k) if EPISTEMIC else None


def budget() -> dict:
    b = json.loads((STATE / "budget.json").read_text()) if (STATE / "budget.json").exists() else {}
    now = time.time()
    calls = json.loads((STATE / "calls.json").read_text())["n"] if (STATE / "calls.json").exists() else 0
    s = store.summary()
    out = {"tool_calls": calls, "stored_objects": s["objects"], "stored_tokens": s["tokens"]}
    if b:
        total = b["deadline"] - b["started"]
        out = {"elapsed_s": round(now - b["started"]), "remaining_s": round(max(0, b["deadline"] - now)),
               "fraction_used": round(min(1.0, (now - b["started"]) / total), 3), **out}
    if not C4:
        return out
    out["model_tokens"] = policy.tokens(STATE)
    ev = evaluation(5)
    if ev and ev["epistemic_structures"]:
        out.update(coverage=ev["coverage"], terminal_cells=ev["terminal_cells"], required_cells=ev["required_cells"],
                   status_counts=ev["status_counts"], top_gaps=[f"{g['cell']} ({g['status']})" for g in ev["gaps"]])
    out.update(policy.recommend(STATE, ev))
    return out


def call(name: str, args: dict) -> str:
    if name == "ls":
        return json.dumps(store.ls(args.get("address") or "$"), indent=1)
    if name == "ref":
        return json.dumps(store.ref(args["address"], args.get("path")), ensure_ascii=False)
    if name == "save":
        return json.dumps(store.save(args["key"], args["value"], args.get("metadata")))
    if name == "declare_objective":
        p = STATE / "objectives.json"
        objs = json.loads(p.read_text()) if p.exists() else []
        design = args.get("design") if EPISTEMIC else None
        objs.append({"objective": args["objective"], "t": time.time(),
                     **({"design": design.get("name")} if isinstance(design, dict) else {})})
        out = {}
        if isinstance(design, dict):
            desc = cells.write_design(WS, design)
            out["created_structure"] = {"name": design["name"], "file": f"data_structures/{design['name']}.jsonl",
                                        "primaryKey": desc["schema"]["primaryKey"],
                                        "fields": [f["name"] for f in desc["schema"]["fields"]]}
        p.write_text(json.dumps(objs, indent=1))
        out.update(objectives=[o["objective"] for o in objs], data_structures=structures())
        ev = evaluation(5)
        if ev and ev["epistemic_structures"]:
            out["coverage"] = {k: ev[k] for k in ("coverage", "terminal_cells", "required_cells")}
        return json.dumps(out, indent=1)
    if name == "budget":
        return json.dumps(budget())
    if name == "mark" and EPISTEMIC:
        res = cells.mark(WS, args["structure"], args["key"], args["field"], args["status"],
                         value=args.get("value"), set_value="value" in args, scope=args.get("scope"),
                         sources=args.get("sources"), candidates=args.get("candidates"), rule=args.get("rule"),
                         note=args.get("note"), ledger=ledger())
        ev = evaluation(3)
        res["coverage"] = ev["coverage"] if ev else None
        return json.dumps(res, ensure_ascii=False)
    if name == "gaps" and EPISTEMIC:
        ev = evaluation(int(args.get("k") or 20))
        return json.dumps({k: ev[k] for k in ("coverage", "terminal_cells", "required_cells", "open_gaps", "gaps",
                                              "violations")}, ensure_ascii=False, indent=1)
    raise ValueError(f"unknown tool {name}")


if __name__ == "__main__":
    serve("compass", "0.3", TOOLS, call)
