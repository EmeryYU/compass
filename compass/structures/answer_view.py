"""The answer view: a deliverable rendered from the working data, available at any time.

Every data structure becomes a Markdown table. For epistemic structures (C1), each required cell
is annotated with its state unless `annotate=False` (for scorers that want bare values):
  CORROBORATED / RESOLVED -> value (high)       FOUND -> value (medium)
  ABSENT  -> "not available (searched: ...)"     CONFLICTING -> "conflicting: a [src] / b [src]"
  SEARCHED / UNEXPLORED -> "unknown (searched: ...)" / "unknown (not searched)"
Used as the answer when a run reaches its time limit.
"""
from __future__ import annotations

import json
from pathlib import Path

MAX_ROWS = 500


def _cell(v) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s.replace("|", "\\|").replace("\n", " ")


def _scope(st: dict, n: int = 3) -> str:
    from compass.epistemic.states import effective_scope
    sc = effective_scope(st)
    return ", ".join(sc[:n]) + (f" +{len(sc) - n}" if len(sc) > n else "")


def _annotated(v, st: dict | None) -> str:
    from compass.epistemic.states import CONFIDENCE, candidates_of
    st = st or {"status": "UNEXPLORED"}
    status = st.get("status", "UNEXPLORED")
    if status == "ABSENT":
        return f"not available (searched: {_scope(st)})"
    if status == "CONFLICTING":
        return "conflicting: " + " / ".join(f"{_cell(c['v'])} [{c.get('src', '?')}]" for c in candidates_of(st)[:4])
    if status in ("SEARCHED", "UNEXPLORED"):
        return f"unknown (searched: {_scope(st)})" if status == "SEARCHED" else "unknown (not searched)"
    return f"{_cell(v)} ({CONFIDENCE.get(status, '?')})"


def render(workspace: Path, state_dir: Path | None = None, *, annotate: bool = True, timed_out: bool = True) -> str | None:
    d = Path(workspace) / "data_structures"
    epistemic = {}
    if annotate:
        from compass.epistemic.cells import load
        epistemic = {s.name: s for s in load(workspace)}
    parts = []
    for data in sorted(d.glob("*.jsonl")) if d.exists() else []:
        rows = []
        for line in data.read_text().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict):
                rows.append(e)
        if not rows:
            continue
        s = epistemic.get(data.stem)
        cols = list(dict.fromkeys(k for r in rows for k in r if not k.startswith("_")))
        if s:
            cols = list(dict.fromkeys(s.pk + [c for c in s.fields if c in cols or c in s.required] + cols))

        def show(r, c):
            if s and c in s.required:
                return _annotated(r.get(c), (r.get("_state") or {}).get(c) if isinstance(r.get("_state"), dict) else None)
            return _cell(r.get(c, ""))
        table = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
        table += ["| " + " | ".join(show(r, c) for c in cols) + " |" for r in rows[:MAX_ROWS]]
        more = f"\n\n({len(rows) - MAX_ROWS} more rows in {data.name})" if len(rows) > MAX_ROWS else ""
        if s and s.expected_rows and len(rows) < s.expected_rows:
            more += f"\n\n({s.expected_rows - len(rows)} expected entries were not found.)"
        parts.append(f"### {data.stem}\n\n" + "\n".join(table) + more)
    if not parts:
        return None
    head = ("The run reached its time limit; this answer is rendered from the working data the agent recorded."
            if timed_out else "Answer rendered from the working data.")
    if epistemic:
        head += (" Confidence: high = two sources agree or a conflict was resolved by a rule; medium = one source; "
                 "'not available' = searched and not found.")
    return head + "\n\n" + "\n\n".join(parts)
