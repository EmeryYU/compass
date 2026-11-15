"""C1: the automatic structure design at run start (COMPASS_PLAN.md §3.6, C1).

The plan has `declare_objective` design the epistemic structure with its own model call. P3 left
the design to the agent, and on LOCA's dev split the agent never made one (PHASE3_REPORT.md), so
C1 stayed inactive. Here, one model call before Codex starts reads the task text, the names of the
tool servers, and the seed workspace's file list, and returns:

  requirements   what the task asks the agent to produce, change, send or determine: one entry
                 per checkable deliverable or action. Written as the epistemic structure
                 `requirements` (key `id`; one required cell `result` per entry).
  coverage tables  one per set of items a deliverable must cover completely (courses, scenario
                 tables, customers, replies...): one entry per item, one required field per thing to
                 establish or do for it. The agent records the set's size once it has listed it
                 (expected_rows); until then the table is one open gap. Items never listed or never
                 handled stay open, which makes a partial pass visible to gaps() and the stop gate.
                 (v1 allowed only small `item_tables` (<= 60 rows, rarely); on the dev split the
                 designer made none, and most failures were partial passes. See PHASE3_REPORT.md.)

The structures go to data_structures/ through cells.write_design, so the agent's `mark`, `gaps`,
coverage, the budget recommendation and the stop gate's settle check all apply to them. The agent
is told about them in its developer instructions (`instructions`). Off with --ablate autodesign
(or with --ablate epistemic). A failed or invalid design call leaves the run as without it.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import cells

PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "design.md"
MAX_REQUIREMENTS = 12
MAX_TABLES = 3
MAX_ROWS = 5000   # sanity cap on a stated expected_rows
MAX_FILES = 40
REQUIREMENTS = "requirements"

_TABLE = {"type": "object", "properties": {
    "name": {"type": "string"}, "description": {"type": "string"},
    "primaryKey": {"type": "array", "items": {"type": "string"}},
    "outcome": {"type": "string"},
    "info_fields": {"type": "array", "items": {"type": "string"}},
    "expected_rows": {"type": ["integer", "null"]}},
    "required": ["name", "primaryKey", "outcome"]}
OUTCOME = "outcome"
MAX_INFO = 3
SCHEMA = {"type": "object", "properties": {
    "requirements": {"type": "array", "items": {"type": "object", "properties": {
        "id": {"type": "string"}, "description": {"type": "string"}, "evidence": {"type": "string"}},
        "required": ["id", "description", "evidence"]}},
    "coverage_tables": {"type": "array", "items": _TABLE},
    "abstention_allowed": {"type": "boolean"},
    "notes": {"type": "string"}},
    "required": ["requirements", "coverage_tables"]}


def workspace_listing(ws: Path, limit: int = MAX_FILES) -> list[str]:
    out = []
    for p in sorted(Path(ws).rglob("*")):
        rel = p.relative_to(ws)
        if any(part.startswith(".") for part in rel.parts) or not p.is_file():
            continue
        out.append(f"{rel} ({p.stat().st_size} bytes)")
        if len(out) >= limit:
            out.append("...")
            break
    return out


def user_message(task: str, servers: list[str], files: list[str]) -> str:
    return (f"Task (the user's message to the agent):\n<task>\n{task.strip()}\n</task>\n\n"
            f"Tool servers available to the agent: {', '.join(servers) or '(none)'}\n"
            f"Files in the agent's workspace at the start: {'; '.join(files) or '(none)'}")


def _slug(s: str) -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", str(s).strip().lower()).strip("_")
    return s[:40] or "items"


def normalize(raw: dict) -> tuple[dict, list[str]]:
    """Clean a design reply; -> (design, dropped-item notes). Never raises on content."""
    dropped, reqs, seen = [], [], set()
    for i, r in enumerate(raw.get("requirements") or []):
        if not isinstance(r, dict) or not str(r.get("description") or "").strip():
            dropped.append(f"requirement {i + 1}: no description")
            continue
        rid = re.sub(r"\s+", "", str(r.get("id") or f"R{len(reqs) + 1}"))[:12] or f"R{len(reqs) + 1}"
        if rid in seen:
            rid = f"R{len(reqs) + 1}"
        seen.add(rid)
        reqs.append({"id": rid, "description": str(r["description"]).strip()[:400],
                     "evidence": str(r.get("evidence") or "").strip()[:400]})
    if len(reqs) > MAX_REQUIREMENTS:
        dropped.append(f"{len(reqs) - MAX_REQUIREMENTS} requirements beyond {MAX_REQUIREMENTS}")
        reqs = reqs[:MAX_REQUIREMENTS]
    tables, names = [], {REQUIREMENTS}
    for t in raw.get("coverage_tables") or raw.get("item_tables") or []:
        if not isinstance(t, dict):
            continue
        name = _slug(t.get("name"))
        exp = t.get("expected_rows")
        exp = int(exp) if isinstance(exp, (int, float)) and exp > 0 else None
        pk = t.get("primaryKey")
        pk = [pk] if isinstance(pk, str) else [_slug(k) for k in pk or [] if k]
        outcome = str(t.get("outcome") or "").strip()
        info = [_slug(f.get("name") if isinstance(f, dict) else f) for f in t.get("info_fields") or []]
        info = [f for f in dict.fromkeys(info) if f not in pk and f != OUTCOME][:MAX_INFO]
        if name in names:
            dropped.append(f"table {name}: duplicate name")
        elif exp and exp > MAX_ROWS:
            dropped.append(f"table {name}: {exp} expected rows > {MAX_ROWS}")
        elif not pk or not outcome:
            dropped.append(f"table {name}: needs a primaryKey and an outcome")
        elif len(tables) >= MAX_TABLES:
            dropped.append(f"table {name}: more than {MAX_TABLES} tables")
        else:
            names.add(name)
            tables.append({"name": name, "kind": "table", "coverage": True,
                           "description": str(t.get("description") or "")[:400],
                           "primaryKey": pk, "expected_rows": exp, "outcome": outcome[:200],
                           "fields": [{"name": k} for k in pk]
                           + [{"name": f, "required": False} for f in info]
                           + [{"name": OUTCOME, "required": True, "description": outcome[:200]}]})
    return {"requirements": reqs, "item_tables": tables, "abstention_allowed": raw.get("abstention_allowed") is True,
            "notes": str(raw.get("notes") or "")[:400]}, dropped


def write(ws: Path, design: dict) -> list[str]:
    """Create the structures in data_structures/; -> names written."""
    written = []
    if design["requirements"]:
        cells.write_design(ws, {
            "name": REQUIREMENTS, "kind": "list",
            "description": "What the task asks for (designed by COMPASS from the task text before the run). "
                           "Each entry's `result` is settled when the requirement is done (FOUND, with sources) "
                           "or cannot be done (ABSENT, with the scope checked).",
            "primaryKey": ["id"],
            "fields": [{"name": "id"},
                       {"name": "description", "required": False},
                       {"name": "evidence", "required": False, "description": "what shows it is done"},
                       {"name": "result", "required": True,
                        "description": "one line: what was produced, sent or determined"}]})
        path = Path(ws) / "data_structures" / f"{REQUIREMENTS}.jsonl"
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in design["requirements"]))
        written.append(REQUIREMENTS)
    for t in design["item_tables"]:
        cells.write_design(ws, {**t, **({"size_source": "task"} if t.get("expected_rows") else {})})
        written.append(t["name"])
    return written


def instructions(design: dict) -> str:
    """The developer-instruction section that tells the agent about its structures."""
    if not design["requirements"] and not design["item_tables"]:
        return ""
    L = ["Task structure. Before you started, COMPASS read the task and set up your checklist "
         "(it may be imperfect; fix it if so)."]
    if design["requirements"]:
        L.append("data_structures/requirements.jsonl lists what the task asks for:")
        L += [f"- {r['id']}: {r['description']}" for r in design["requirements"]]
        L.append(
            "When a requirement is done, mark its `result`, in the same program that did the work or right after it: "
            "`tools.mcp__compass__mark({structure: \"requirements\", key: \"R1\", field: \"result\", status: \"FOUND\", "
            "value: \"<one line: what was produced, sent or determined>\", sources: [<the stored address on the last "
            "line of the tool result that did it, or \"file:<path>\" of the file you wrote>]})`. If a requirement "
            "cannot or should not be done, mark it `ABSENT` with the `scope` you checked and a `note` saying why, and "
            "say so in your final answer. If an entry is not actually asked for, delete its line from the file; if "
            "something the task asks for is missing, mark it under a new key. The entries are settled when every "
            "`result` is FOUND or ABSENT; `tools.mcp__compass__gaps()` lists the open ones.")
    for t in design["item_tables"]:
        key = "/".join(t["primaryKey"])
        info = [f["name"] for f in t["fields"] if f["name"] not in t["primaryKey"] and f["name"] != OUTCOME]
        size = (f"The task states {t['expected_rows']} items." if t["expected_rows"] else
                f"As soon as you have listed the full set, record its size and where the count comes from: "
                f"`tools.mcp__compass__declare_objective({{objective: \"cover every {key}\", design: {{name: "
                f"\"{t['name']}\", expected_rows: N, size_source: \"<the stored address of the listing that "
                f"returns the whole set>\", size_quote: \"<the text in it that states the count, e.g. Total rows: "
                f"1995, when the count is stated rather than listed>\"}}}})`. COMPASS checks N against that listing; "
                f"a count you computed yourself is not a source. If the listing was cut off or paginated, get the "
                f"full count first. The table covers every member of the set, including those that need nothing "
                f"(their outcome says why).")
        example = ", ".join(f"\"{k}\": ..." for k in t["primaryKey"])
        L.append(
            f"data_structures/{t['name']}.jsonl is the coverage table for {t['description'] or 'the items to process'}: "
            f"one entry per {key}" + (f" (optional info fields: {', '.join(info)})" if info else "") +
            f", and one required cell per entry, `outcome`: {t['outcome']}. {size} Then record every item's outcome "
            f"(one line: what you did with it, or why nothing was needed) as FOUND with `sources` (the stored address "
            f"of the data you used, or `file:<the deliverable>`); an item that cannot be handled is ABSENT with the "
            f"scope you checked. With many items, write the entries from the program that does the work, in one go: "
            f"one JSON line per item, e.g. {{{example}, \"outcome\": \"...\", \"_state\": {{\"outcome\": "
            f"{{\"status\": \"FOUND\", \"sources\": [\"file:...\"]}}}}}} (the same checks apply). Items never "
            f"added or never settled stay open in gaps().")
    if design["requirements"]:
        L.append("Your final reply must follow the answer format the task specifies, exactly. The checklist is for "
                 "tracking: do not add other entries' results to the final answer unless the task asks for them.")
    if design.get("abstention_allowed"):
        L.append("The task allows answering that nothing qualifies. Give that answer only after a search aimed at "
                 "each condition the task states has come up empty, or every candidate you found fails one of the "
                 "conditions; then say which condition each candidate fails.")
    return "\n".join(L)


def run(state_dir: Path, ws: Path, *, base_url: str, model: str, task: str, servers: list[str],
        complete=None, effort: str = "medium") -> dict:
    """Design, write and record (state_dir/design.json). -> the record; `instructions` is "" when
    nothing was designed or the call failed."""
    from compass import llm
    complete = complete or llm.complete
    rec: dict = {"t": time.time(), "model": model, "effort": effort, "servers": servers}
    try:
        files = workspace_listing(ws)
        res = complete(base_url, model=model, system=PROMPT.read_text(), user=user_message(task, servers, files),
                       schema=SCHEMA, schema_name="task_structure", effort=effort, purpose="design")
        design, dropped = normalize(res["json"] if isinstance(res.get("json"), dict) else {})
        u = res.get("usage") or {}
        usage = {"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
                 "cached_tokens": (u.get("input_tokens_details") or {}).get("cached_tokens")}
        rec.update(ok=True, latency_s=res.get("latency_s"), usage=usage, raw=res.get("json"),
                   design=design, dropped=dropped, written=write(ws, design), instructions=instructions(design))
        if design["requirements"]:
            p = Path(state_dir) / "objectives.json"
            objs = json.loads(p.read_text()) if p.exists() else []
            objs.append({"objective": "Complete every requirement in data_structures/requirements.jsonl",
                         "t": time.time(), "design": REQUIREMENTS, "auto": True})
            p.write_text(json.dumps(objs, indent=1))
    except Exception as e:  # never block the run on the design call
        rec.update(ok=False, error=repr(e)[:1000], instructions="")
    (Path(state_dir) / "design.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False, default=str))
    return rec
