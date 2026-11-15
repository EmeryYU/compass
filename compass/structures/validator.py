"""Checks data_structures/ after every tool call (ADAPT-equivalent convention).

Each structure <name> is data_structures/<name>.jsonl (one JSON object per entry) with a
descriptor <name>.resource.json: a Frictionless Data Resource with "ctx:kind" in
{list, table, map, tree, graph} and a "schema" with "fields" and a "primaryKey".

Every problem is *reported*, never raised: a malformed descriptor (e.g. a JSON-Schema-style
list type ["string", "null"]) is a violation for the agent to fix, not a crash.
"""
from __future__ import annotations

import json
from pathlib import Path

KINDS = {"list", "table", "map", "tree", "graph"}
TYPES = {"string", "number", "integer", "boolean", "object", "array", "date", "time", "datetime", "year",
         "yearmonth", "duration", "geopoint", "geojson", "any"}
MAX_REPORTED = 12


def check(workspace: Path) -> list[str]:
    d = Path(workspace) / "data_structures"
    if not d.exists():
        return []
    issues: list[str] = []
    for desc_path in sorted(d.glob("*.resource.json")):
        name = desc_path.name[: -len(".resource.json")]
        try:
            desc = json.loads(desc_path.read_text())
        except ValueError as e:
            issues.append(f"{desc_path.name}: not valid JSON ({e})")
            continue
        kind = desc.get("ctx:kind")
        if kind not in KINDS:
            issues.append(f"{name}: ctx:kind must be one of {sorted(KINDS)}, got {kind!r}")
        schema = desc.get("schema") or {}
        fields = schema.get("fields") or []
        names = []
        for f in fields:
            fname, ftype = f.get("name"), f.get("type", "any")
            names.append(fname)
            if not isinstance(ftype, str):
                issues.append(f"{name}.{fname}: field type must be one string such as \"string\" "
                              f"(nullability is implicit), got {ftype!r}")
            elif ftype not in TYPES:
                issues.append(f"{name}.{fname}: unknown field type {ftype!r}")
        pk = schema.get("primaryKey")
        pk = [pk] if isinstance(pk, str) else (pk or [])
        if not pk:
            issues.append(f"{name}: schema.primaryKey is missing")
        for k in pk:
            if k not in names:
                issues.append(f"{name}: primaryKey field {k!r} is not declared in schema.fields")
        if kind == "tree" and "parent" not in names:
            issues.append(f"{name}: a tree needs a field 'parent'")
        if kind == "graph" and not {"start", "end", "type"} <= set(names):
            issues.append(f"{name}: a graph's entries are edges with fields start, end, type")
        data = d / f"{name}.jsonl"
        if not data.exists():
            continue
        seen = set()
        for i, line in enumerate(data.read_text().splitlines(), 1):
            if not line.strip():
                continue
            try:
                e = json.loads(line)
            except ValueError:
                issues.append(f"{name}.jsonl line {i}: not valid JSON")
                continue
            if not isinstance(e, dict):
                issues.append(f"{name}.jsonl line {i}: each entry must be a JSON object")
                continue
            extra = [k for k in e if k not in names and not k.startswith("_")]
            if extra and names:
                issues.append(f"{name}.jsonl line {i}: undeclared fields {extra}")
            if pk:
                key = tuple(json.dumps(e.get(k), sort_keys=True) for k in pk)
                if key in seen:
                    issues.append(f"{name}.jsonl line {i}: duplicate primary key {[e.get(k) for k in pk]}")
                seen.add(key)
            if len(issues) > MAX_REPORTED:
                break
    return issues[:MAX_REPORTED]
