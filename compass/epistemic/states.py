"""C1: the epistemic state of one cell, its transitions and its invariants (COMPASS_PLAN.md §3.5).

A cell is one field of one entry of an epistemic data structure. Its state lives in the entry's
reserved `_state` object, keyed by field name:

  {"company": "ACME", "rd_expense": 1.18e9,
   "_state": {"rd_expense": {"status": "FOUND", "sources": ["$.sec.get_filing.acme_10k_ab12cd"],
                             "scope": ["$.sec.get_filing.acme_10k_ab12cd"]}}}

  UNEXPLORED -> SEARCHED(scope) -> FOUND(sources) | ABSENT(scope) | CONFLICTING(candidates)
  FOUND -(second independent source)-> CORROBORATED
  CONFLICTING -(rule)-> RESOLVED(rule)

Invariants (checked by `problems`, never raised):
  * every state except UNEXPLORED has a scope (where the agent looked; sources count as looked);
  * ABSENT: no value, and every scope entry is in the ledger: "not there" may only be claimed for
    places that were actually inspected;
  * FOUND / CORROBORATED: a value and sources, every source in the ledger;
  * CORROBORATED: sources from two distinct documents;
  * CONFLICTING: at least two candidates with different values;
  * RESOLVED: a rule, at least two candidates, and the value is one of them;
  * UNEXPLORED / SEARCHED: no value (a value needs evidence: mark it FOUND with its source).

Terminal = CORROBORATED, RESOLVED, ABSENT, and FOUND unless the structure requires corroboration.
A cell that violates an invariant is never terminal.
"""
from __future__ import annotations

import json

UNEXPLORED, SEARCHED, FOUND, ABSENT = "UNEXPLORED", "SEARCHED", "FOUND", "ABSENT"
CONFLICTING, CORROBORATED, RESOLVED = "CONFLICTING", "CORROBORATED", "RESOLVED"
STATUSES = (UNEXPLORED, SEARCHED, FOUND, ABSENT, CONFLICTING, CORROBORATED, RESOLVED)

# Same-status moves are allowed (they widen the scope or add sources). Nothing goes back to
# UNEXPLORED, and evidence is never dropped: FOUND cannot become SEARCHED. New evidence may
# overturn an absence (ABSENT -> FOUND) or contradict a finding (FOUND -> CONFLICTING).
# Shortcuts are allowed when the evidence arrives at once (two agreeing sources -> CORROBORATED;
# a conflict and its rule -> RESOLVED): the invariants still demand that evidence.
TRANSITIONS = {
    UNEXPLORED: {UNEXPLORED, SEARCHED, FOUND, ABSENT, CONFLICTING, CORROBORATED, RESOLVED},
    SEARCHED: {SEARCHED, FOUND, ABSENT, CONFLICTING, CORROBORATED, RESOLVED},
    FOUND: {FOUND, CORROBORATED, CONFLICTING},
    ABSENT: {ABSENT, FOUND, CONFLICTING, CORROBORATED},
    CONFLICTING: {CONFLICTING, RESOLVED},
    CORROBORATED: {CORROBORATED, CONFLICTING},
    RESOLVED: {RESOLVED, CONFLICTING},
}
CONFIDENCE = {CORROBORATED: "high", RESOLVED: "high", FOUND: "medium", ABSENT: "absent",
              CONFLICTING: "conflicting", SEARCHED: "unknown", UNEXPLORED: "unknown"}


def empty(v) -> bool:
    return v is None or v == "" or v == [] or v == {}


def refs(x) -> list[str]:
    """A scope or source list in any accepted form -> sorted unique strings.
    Accepted: "addr", ["addr", ...], {"doc": ["part", ...]} (-> "doc#part"), [{"src": "addr"}, ...]."""
    if empty(x):
        return []
    if isinstance(x, str):
        return [x]
    out = []
    if isinstance(x, dict):
        for doc, parts in x.items():
            parts = parts if isinstance(parts, list) else [parts] if parts else []
            out += [f"{doc}#{p}" for p in parts] or [str(doc)]
    elif isinstance(x, list):
        for e in x:
            if isinstance(e, dict):
                e = e.get("src") or e.get("source") or e.get("address") or e.get("ref")
            if isinstance(e, str) and e.strip():
                out.append(e.strip())
    return sorted(set(out))


def doc_of(ref: str) -> str:
    """The document a reference points into: the address without `ref:` and without `#part`."""
    r = ref[4:] if ref.startswith("ref:") else ref
    return r.split("#", 1)[0]


def same_value(a, b) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def candidates_of(st: dict) -> list[dict]:
    out = []
    for c in st.get("candidates") or []:
        out.append(c if isinstance(c, dict) and "v" in c else {"v": c})
    return out


def effective_scope(st: dict) -> list[str]:
    srcs = refs(st.get("sources")) + [c["src"] for c in candidates_of(st) if isinstance(c.get("src"), str)]
    return sorted(set(refs(st.get("scope")) + srcs))


def problems(st: dict, value, ledger=None) -> list[str]:
    """Invariant violations of one cell state (empty list = valid). `ledger.has(ref)` says
    whether a reference was actually inspected; without a ledger, references are not checked."""
    if not isinstance(st, dict):
        return ["the state must be an object like {\"status\": \"FOUND\", \"sources\": [...]}"]
    status = st.get("status", UNEXPLORED)
    if status not in STATUSES:
        return [f"status {status!r} is not one of {', '.join(STATUSES)}"]
    out = []
    scope, sources, cands = effective_scope(st), refs(st.get("sources")), candidates_of(st)
    unknown = (lambda xs: [x for x in xs if not ledger.has(x)]) if ledger is not None else (lambda xs: [])
    if status != UNEXPLORED and not scope:
        out.append(f"{status} needs a scope: the stored results or files you looked in")
    if status in (UNEXPLORED, SEARCHED) and not empty(value):
        out.append(f"has a value but status {status}; mark it FOUND with the source it came from")
    if status == ABSENT:
        if not empty(value):
            out.append("ABSENT but the cell has a value; clear the value or mark it FOUND")
        bad = unknown(scope)
        if bad:
            out.append(f"ABSENT claims places that were never inspected: {bad[:5]} (scope entries must be "
                       f"stored addresses like $.server.tool.name_ab12cd, or file:<path>)")
    if status in (FOUND, CORROBORATED):
        if empty(value):
            out.append(f"{status} but the cell has no value")
        if not sources:
            out.append(f"{status} needs sources: the stored addresses or files the value came from")
        bad = unknown(sources)
        if bad:
            out.append(f"sources were never inspected: {bad[:5]}")
    if status == CORROBORATED and len({doc_of(s) for s in sources}) < 2:
        out.append("CORROBORATED needs sources from two distinct documents; with one, mark it FOUND")
    if status in (CONFLICTING, RESOLVED):
        distinct = {json.dumps(c["v"], sort_keys=True, default=str) for c in cands}
        if len(distinct) < 2:
            out.append(f"{status} needs at least two candidates with different values "
                       f"(candidates: [{{\"v\": ..., \"src\": ...}}, ...])")
        bad = unknown([c["src"] for c in cands if isinstance(c.get("src"), str)])
        if bad:
            out.append(f"candidate sources were never inspected: {bad[:5]}")
    if status == RESOLVED:
        if not st.get("rule"):
            out.append("RESOLVED needs the rule that settled the conflict (e.g. latest_restatement)")
        if cands and not any(same_value(c["v"], value) for c in cands):
            out.append("RESOLVED value is not one of the candidates")
    return out


def transition_problem(old: str | None, new: str) -> str | None:
    old = old or UNEXPLORED
    if new not in STATUSES:
        return f"status {new!r} is not one of {', '.join(STATUSES)}"
    if new not in TRANSITIONS.get(old, set()):
        return (f"cannot go from {old} to {new} (allowed from {old}: {', '.join(sorted(TRANSITIONS[old]))}); "
                f"a state never moves back to one with less evidence")
    return None


def terminal(st: dict | None, value, *, corroboration: bool = False, ledger=None) -> bool:
    if not st:
        return False
    status = st.get("status", UNEXPLORED)
    ok = {CORROBORATED, RESOLVED, ABSENT} | (set() if corroboration else {FOUND})
    return status in ok and not problems(st, value, ledger)
