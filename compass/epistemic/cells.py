"""C1: epistemic data structures in data_structures/ — coverage, gaps, invariants, and `mark`.

A structure is epistemic when its descriptor (<name>.resource.json) has "ctx:epistemic": true.
Descriptor extensions (all optional):
  "ctx:corroboration": true        FOUND is not terminal; CORROBORATED (two documents) is needed
  "ctx:expected_rows": 40          entries still missing count as unexplored cells
  field "ctx:required": false      exclude a field (default: every non-key field is required)
  field "ctx:weight": 2.0          its weight in coverage (default 1)

  "ctx:coverage": true             a coverage table (design.py): every member of a listed set
  "ctx:size_source" / "ctx:size_quote"   where a coverage table's expected_rows comes from: the
                                   stored listing of the whole set, and the text in it stating the
                                   count. Checked by `size_problem`; an unsupported size is one open gap.

  coverage = sum(weight * terminal) / sum(weight) over required cells (incl. missing expected rows)
"""
from __future__ import annotations

import fcntl
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import states as S

STATUS_RANK = {S.CONFLICTING: 0, S.SEARCHED: 1, S.UNEXPLORED: 2}  # gap order among equal weights


@dataclass
class Structure:
    name: str
    desc: dict
    pk: list[str]
    fields: list[str]
    required: dict[str, float]
    corroboration: bool
    expected_rows: int | None
    rows: list[dict] = field(default_factory=list)
    bad_lines: int = 0

    def key(self, row: dict) -> str:
        return "|".join(str(row.get(k)) for k in self.pk)


def _desc_fields(desc: dict) -> tuple[list[str], list[str], dict[str, float]]:
    schema = desc.get("schema") or {}
    fs = [f for f in schema.get("fields") or [] if isinstance(f, dict) and f.get("name")]
    pk = schema.get("primaryKey")
    pk = [pk] if isinstance(pk, str) else list(pk or [])
    req = {}
    for f in fs:
        if f["name"] in pk or f["name"].startswith("_"):
            continue
        if f.get("ctx:required", True):
            try:
                req[f["name"]] = float(f.get("ctx:weight", 1.0))
            except (TypeError, ValueError):
                req[f["name"]] = 1.0
    return [f["name"] for f in fs], pk, req


def load(workspace: Path) -> list[Structure]:
    d = Path(workspace) / "data_structures"
    out = []
    for desc_path in sorted(d.glob("*.resource.json")) if d.exists() else []:
        try:
            desc = json.loads(desc_path.read_text())
        except ValueError:
            continue
        if not isinstance(desc, dict) or not desc.get("ctx:epistemic"):
            continue
        name = desc_path.name[: -len(".resource.json")]
        names, pk, req = _desc_fields(desc)
        exp = desc.get("ctx:expected_rows")
        s = Structure(name, desc, pk, names, req, bool(desc.get("ctx:corroboration")),
                      int(exp) if isinstance(exp, (int, float)) and exp > 0 else None)
        data = d / f"{name}.jsonl"
        for line in data.read_text().splitlines() if data.exists() else []:
            if not line.strip():
                continue
            try:
                e = json.loads(line)
            except ValueError:
                s.bad_lines += 1
                continue
            if isinstance(e, dict):
                s.rows.append(e)
        out.append(s)
    return out


def _state(row: dict, f: str) -> dict:
    st = (row.get("_state") or {}).get(f) if isinstance(row.get("_state"), dict) else None
    return st if isinstance(st, dict) else {"status": S.UNEXPLORED}


_NUM = re.compile(r"\d[\d,]*")


def _counts(v) -> set[int]:
    """Item counts a stored listing supports: its length, or the lengths of its list fields."""
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return set()
    if isinstance(v, list):
        return {len(v)}
    if isinstance(v, dict):
        return {len(x) for x in v.values() if isinstance(x, list)}
    return set()


def _text(v) -> str:
    parts: list[str] = []

    def walk(x):
        if isinstance(x, str):
            parts.append(x)
        elif isinstance(x, dict):
            for y in x.values():
                walk(y)
        elif isinstance(x, list):
            for y in x:
                walk(y)
    walk(v)
    return "\n".join(parts) + "\n" + (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str))


def size_problem(desc: dict, expected: int, ledger) -> str | None:
    """None if a coverage table's expected_rows is supported by its cited source, else why not.
    Supported: the source listing's length (or one of its list fields'), the sum of several
    per-part listings, or a number in `size_quote` when that text appears in the source. The
    agent's own computed count is not a source: this is what catches a set listed incompletely."""
    src = desc.get("ctx:size_source")
    srcs = [src] if isinstance(src, str) else [s for s in src or [] if isinstance(s, str)]
    if "task" in srcs:   # the task text itself states the number (design.py)
        return None
    if not srcs:
        return ("size not verified: record expected_rows together with size_source (the stored address of the "
                "listing that returns the whole set) and, if the count is stated in its text, size_quote")
    values = []
    for s in srcs:
        try:
            values.append(ledger.value(s))
        except KeyError:
            return f"size_source {s} is not a stored result or a workspace file"
    supported: set[int] = set()
    for v in values:
        supported |= _counts(v)
    each = [_counts(v) for v in values]
    if len(values) > 1 and all(len(c) == 1 for c in each):
        supported.add(sum(next(iter(c)) for c in each))
    quote = desc.get("ctx:size_quote")
    if isinstance(quote, str) and quote.strip():
        q = " ".join(quote.split())
        if not any(q in " ".join(_text(v).split()) for v in values):
            return f"size_quote {quote[:80]!r} does not appear in size_source"
        supported |= {int(x.replace(",", "")) for x in _NUM.findall(q)}
    if expected in supported:
        return None
    shown = ", ".join(map(str, sorted(supported)[:6]))
    return (f"expected_rows {expected} is not supported by size_source "
            + (f"(it lists or states: {shown}); list the whole set, then record its size again" if shown else
               "(no count found in it: quote the text that states the count as size_quote)"))


def evaluate(workspace: Path, ledger=None, *, k_gaps: int = 20) -> dict:
    """Coverage, invariant violations and top gaps over every epistemic structure."""
    total = done = 0.0
    n_req = n_term = 0
    violations, gaps, per = [], [], []
    counts: dict[str, int] = {}
    for s in load(workspace):
        st_total = st_done = 0.0
        for row in s.rows:
            key = s.key(row)
            for f, w in s.required.items():
                st = _state(row, f)
                status = st.get("status", S.UNEXPLORED)
                counts[status] = counts.get(status, 0) + 1
                probs = S.problems(st, row.get(f), ledger)
                for p in probs:
                    violations.append(f"{s.name}[{key}].{f}: {p}")
                term = S.terminal(st, row.get(f), corroboration=s.corroboration, ledger=ledger)
                st_total += w
                n_req += 1
                if term:
                    st_done += w
                    n_term += 1
                else:
                    label = row.get("description")  # e.g. a requirement's text (compass/epistemic/design.py)
                    gaps.append({"cell": f"{s.name}[{key}].{f}", "structure": s.name, "key": key, "field": f,
                                 "status": status, "weight": w, "scope": S.effective_scope(st)[:6],
                                 **({"label": label[:160]} if isinstance(label, str) and label else {}),
                                 **({"problem": probs[0]} if probs else {})})
        # Entries the objective expects that do not exist yet.
        missing = max(0, (s.expected_rows or 0) - len(s.rows))
        if missing and s.required:
            w = sum(s.required.values())
            st_total += missing * w
            n_req += missing * len(s.required)
            counts[S.UNEXPLORED] = counts.get(S.UNEXPLORED, 0) + missing * len(s.required)
            gaps.append({"cell": f"{s.name}[<{missing} entries not found yet>]", "structure": s.name, "key": None,
                         "field": None, "status": S.UNEXPLORED, "weight": missing * w, "scope": []})
        # A coverage table's recorded size must be backed by the listing it came from.
        if s.desc.get("ctx:coverage") and s.expected_rows and s.required and ledger is not None:
            prob = size_problem(s.desc, s.expected_rows, ledger)
            if prob:
                st_total += 1.0
                n_req += 1
                counts[S.UNEXPLORED] = counts.get(S.UNEXPLORED, 0) + 1
                gaps.append({"cell": f"{s.name}[<size not verified>]", "structure": s.name, "key": None,
                             "field": None, "status": S.UNEXPLORED, "weight": 1.0, "scope": [], "label": prob})
        # A coverage table (design.py) with no entries and no known size: the set was never listed.
        if s.desc.get("ctx:coverage") and not s.rows and not s.expected_rows and s.required:
            st_total += 1.0
            n_req += 1
            counts[S.UNEXPLORED] = counts.get(S.UNEXPLORED, 0) + 1
            gaps.append({"cell": f"{s.name}[<set not listed yet>]", "structure": s.name, "key": None,
                         "field": None, "status": S.UNEXPLORED, "weight": 1.0, "scope": [],
                         "label": "list the items, record expected_rows, add an entry per item"})
        if s.bad_lines:
            violations.append(f"{s.name}.jsonl: {s.bad_lines} lines are not valid JSON")
        total += st_total
        done += st_done
        per.append({"structure": s.name, "entries": len(s.rows), "expected_entries": s.expected_rows,
                    "required_fields": list(s.required), "coverage": round(st_done / st_total, 4) if st_total else None})
    gaps.sort(key=lambda g: (-g["weight"], STATUS_RANK.get(g["status"], 3), g["cell"]))
    return {"epistemic_structures": len(per), "required_cells": n_req, "terminal_cells": n_term,
            "coverage": round(done / total, 4) if total else None,
            "complete": bool(per) and n_req > 0 and n_term == n_req,
            "status_counts": counts, "structures": per, "violations": violations, "gaps": gaps[:k_gaps],
            "open_gaps": len(gaps)}


def snapshot(workspace: Path) -> dict[str, str]:
    """{cell: status} for transition checks between two moments."""
    out = {}
    for s in load(workspace):
        for row in s.rows:
            for f in s.required:
                out[f"{s.name}[{s.key(row)}].{f}"] = _state(row, f).get("status", S.UNEXPLORED)
    return out


def transition_violations(before: dict[str, str], after: dict[str, str]) -> list[str]:
    out = []
    for cell, new in after.items():
        old = before.get(cell)
        if old and old != new:
            p = S.transition_problem(old, new)
            if p:
                out.append(f"{cell}: {p}")
    return out


# -- mark --------------------------------------------------------------------------------------

def _key_dict(s: Structure, key) -> dict:
    if isinstance(key, dict):
        missing = [k for k in s.pk if k not in key]
        if missing:
            raise ValueError(f"key is missing primary-key fields {missing} of {s.name}")
        return {k: key[k] for k in s.pk}
    if len(s.pk) == 1:
        return {s.pk[0]: key}
    parts = str(key).split("|")
    if len(parts) != len(s.pk):
        raise ValueError(f"{s.name} has a composite key {s.pk}; pass key as an object")
    return dict(zip(s.pk, parts))


def _match(row: dict, kd: dict) -> bool:
    return all(str(row.get(k)) == str(v) for k, v in kd.items())


def mark(workspace: Path, structure: str, key, field_name: str, status: str, *, value=None, set_value: bool = False,
         scope=None, sources=None, candidates=None, rule: str | None = None, note: str | None = None,
         ledger=None) -> dict:
    """Set one cell's epistemic state (creating the entry if needed). Scopes, sources and
    candidates accumulate; the transition and the invariants are checked before anything is
    written, so `mark` never leaves an invalid cell."""
    d = Path(workspace) / "data_structures"
    by = {s.name: s for s in load(workspace)}
    if structure not in by:
        raise ValueError(f"no epistemic structure {structure!r}; declare one with declare_objective(design=...) "
                         f"(known: {sorted(by)})")
    s = by[structure]
    if field_name not in s.fields:
        raise ValueError(f"{structure} has no field {field_name!r} (fields: {s.fields})")
    if field_name in s.pk:
        raise ValueError(f"{field_name!r} is a primary-key field; mark a non-key field")
    kd = _key_dict(s, key)
    path = d / f"{structure}.jsonl"
    with open(str(path) + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        lines = path.read_text().splitlines() if path.exists() else []
        rows, idx = [], None
        for i, line in enumerate(lines):
            try:
                e = json.loads(line) if line.strip() else None
            except ValueError:
                e = None
            rows.append(e)
            if idx is None and isinstance(e, dict) and _match(e, kd):
                idx = i
        created = idx is None
        row = dict(kd) if created else dict(rows[idx])
        old = _state(row, field_name)
        p = S.transition_problem(old.get("status"), status)
        if p:
            raise ValueError(p)
        new = {"status": status}
        new["scope"] = sorted(set(S.refs(old.get("scope")) + S.refs(scope)))
        new["sources"] = sorted(set(S.refs(old.get("sources")) + S.refs(sources)))
        cands = S.candidates_of(old)
        for c in S.candidates_of({"candidates": candidates or []}):
            if not any(S.same_value(c, o) for o in cands):
                cands.append(c)
        if cands:
            new["candidates"] = cands
        if rule or old.get("rule"):
            new["rule"] = rule or old.get("rule")
        if note:
            new["note"] = note
        new = {k: v for k, v in new.items() if v not in ([], None)}
        if set_value:
            row[field_name] = value
        elif status == S.ABSENT:
            row[field_name] = None
        probs = S.problems(new, row.get(field_name), ledger)
        if probs:
            raise ValueError("; ".join(probs))
        row.setdefault("_state", {})
        row["_state"] = {**(row["_state"] if isinstance(row["_state"], dict) else {}), field_name: new}
        out_line = json.dumps(row, ensure_ascii=False)
        if created:
            lines.append(out_line)
        else:
            lines[idx] = out_line
        tmp = path.with_suffix(".jsonl.tmp")
        tmp.write_text("\n".join(lines) + "\n")
        os.replace(tmp, path)
    term = S.terminal(new, row.get(field_name), corroboration=s.corroboration, ledger=ledger)
    return {"cell": f"{structure}[{s.key(row)}].{field_name}", "status": status, "terminal": term,
            "created_entry": created, "state": new}


# -- design (agent-supplied; see declare_objective) ---------------------------------------------

def write_design(workspace: Path, design: dict) -> dict:
    """Create (or extend) an epistemic structure from a compact design:
      {"name": "ceo", "kind": "table", "primaryKey": ["company"], "description": "...",
       "fields": [{"name": "company", "type": "string"},
                  {"name": "ceo", "type": "string", "required": true, "weight": 1}],
       "corroboration": false, "expected_rows": 12}
    An existing descriptor keeps its fields; new fields are appended."""
    name = design.get("name")
    if not name or not isinstance(name, str) or "/" in name:
        raise ValueError("design.name must be a simple name")
    d = Path(workspace) / "data_structures"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{name}.resource.json"
    desc = json.loads(p.read_text()) if p.exists() else {"name": name, "path": f"{name}.jsonl", "format": "jsonl"}
    desc["ctx:kind"] = design.get("kind") or desc.get("ctx:kind") or "table"
    desc["ctx:epistemic"] = True
    if design.get("description"):
        desc["description"] = design["description"]
    if "corroboration" in design:
        desc["ctx:corroboration"] = bool(design["corroboration"])
    if design.get("expected_rows"):
        desc["ctx:expected_rows"] = int(design["expected_rows"])
    if design.get("coverage"):
        desc["ctx:coverage"] = True
    if design.get("size_source"):
        desc["ctx:size_source"] = design["size_source"]
    if design.get("size_quote"):
        desc["ctx:size_quote"] = str(design["size_quote"])
    schema = desc.setdefault("schema", {})
    fields = schema.setdefault("fields", [])
    have = {f.get("name") for f in fields}
    for f in design.get("fields") or []:
        if isinstance(f, str):
            f = {"name": f}
        if not f.get("name") or f["name"] in have:
            continue
        t = f.get("type", "string")
        nf = {"name": f["name"], "type": t if isinstance(t, str) else "string"}
        if f.get("description"):
            nf["description"] = f["description"]
        if "required" in f:
            nf["ctx:required"] = bool(f["required"])
        if "weight" in f:
            nf["ctx:weight"] = float(f["weight"])
        fields.append(nf)
        have.add(f["name"])
    pk = design.get("primaryKey") or schema.get("primaryKey")
    if not pk:
        raise ValueError("design.primaryKey is required (the field or fields that identify an entry)")
    schema["primaryKey"] = [pk] if isinstance(pk, str) else list(pk)
    for k in schema["primaryKey"]:
        if k not in have:
            fields.insert(0, {"name": k, "type": "string"})
            have.add(k)
    p.write_text(json.dumps(desc, indent=1, ensure_ascii=False))
    data = d / f"{name}.jsonl"
    if not data.exists():
        data.write_text("")
    return desc
