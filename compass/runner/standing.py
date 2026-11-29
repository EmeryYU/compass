"""Standing rules of an evicted request (`--enable evict,rules`).

Why (EvoCode data13 and sec15, 48K, 2026-11-17): a request holds two kinds of text. Most of it
specifies the feature of that turn. A few sentences are rules that stay in force for the rest of
the session ("the project is in /app in a container; use the terminal bash tool for all project
reads, edits, builds and tests"). Evicting the whole request took those rules out of the window
too. From the next compaction on, the agent edited files in its local workspace instead of the
container, and every later round failed (sec15: 501/502 over rounds 1-5, then 20/54 and below).
The same loss happens without eviction, later: Codex keeps at most ~20K tokens of user messages,
so the first request, which carries those rules, is the first to go (data13 P-48, round 6).

What it does: the first time a request is evicted, one model call quotes the sentences of it
that must keep applying. Each quote is checked against the request text, sentence by sentence:
a sentence that is not in the text is replaced by the closest sentence of the text, and the entry
is dropped when there is none, so what stays in the window is always the user's own words. The rules go into the pointer that replaces
the request, and into the store next to the text.

If the call fails, the request is not evicted (it stays in the window in full), and the call is
tried once more on a later model request.
"""
from __future__ import annotations

import difflib
import re
from pathlib import Path

PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "standing.md"
SCHEMA = {"type": "object", "properties": {"standing": {"type": "array", "items": {"type": "string"}}},
          "required": ["standing"]}
MAX_RULES = 6
MAX_RULE_CHARS = 900
MAX_TOTAL_CHARS = 2000   # about 500 tokens per evicted request, at most
MIN_SIMILARITY = 0.85
ATTEMPTS = 2


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _sentences(text: str) -> list[str]:
    return [x for x in (_norm(y) for y in re.split(r"(?<=[.!?;:])\s+|\n+", text)) if x]


def _in_request(rule: str, flat: str, sentences: list[str]) -> tuple[str | None, bool]:
    """-> (the rule in the request's own wording or None, whether it had to be changed)."""
    if rule in flat:
        return rule, False
    out = []
    for s in _sentences(rule):          # a long quote with one changed character: check it sentence by sentence
        if s not in flat:
            best = max(sentences, key=lambda p: difflib.SequenceMatcher(None, s, p).ratio(), default=None)
            if best is None or difflib.SequenceMatcher(None, s, best).ratio() < MIN_SIMILARITY:
                return None, True
            s = best
        out.append(s)
    return (" ".join(out) or None), True


def verify(rules: list, text: str) -> tuple[list[str], list[str]]:
    """-> (rules that are text of the request, notes on entries changed or dropped)."""
    flat = _norm(text)
    sentences = _sentences(text)
    kept, notes, total = [], [], 0
    for raw in rules:
        if not isinstance(raw, str) or not _norm(raw):
            continue
        r, changed = _in_request(_norm(raw), flat, sentences)
        if r is None:
            notes.append(f"dropped (not in the request): {_norm(raw)[:120]}")
            continue
        if changed:
            notes.append(f"replaced by the request's wording: {_norm(raw)[:80]}")
        if any(r in k for k in kept):
            continue
        kept = [k for k in kept if k not in r]          # a longer quote replaces the ones it contains
        if len(r) > MAX_RULE_CHARS:
            notes.append(f"dropped (longer than {MAX_RULE_CHARS} characters): {r[:80]}")
            continue
        kept.append(r)
    out = []
    for r in kept:
        if len(out) >= MAX_RULES or total + len(r) > MAX_TOTAL_CHARS:
            notes.append(f"dropped (over the size limit): {r[:80]}")
            continue
        out.append(r)
        total += len(r)
    return out, notes


DEFINES_PROMPT = """

Also return `defines`: one line that lets the agent tell, from the list of earlier requests alone, whether this
request is the one that defines something a later request mentions by name. List the names this request
introduces: flags and options, files, fields, formats, policies, modes, error categories, and named terms or
cases whose handling it specifies. Names only, comma-separated, copied as written in the request, most
important first, at most 40 words. No descriptions of behaviour and no values."""
DEFINES_SCHEMA = {"type": "object", "properties": {**SCHEMA["properties"], "defines": {"type": "string"}},
                  "required": ["standing", "defines"]}
MAX_DEFINES_CHARS = 400


def clean_defines(raw) -> str:
    """The `defines` line as one line of bounded length ("" when the reply has none)."""
    if not isinstance(raw, str):
        return ""
    d = _norm(raw)
    return d if len(d) <= MAX_DEFINES_CHARS else d[:MAX_DEFINES_CHARS].rsplit(",", 1)[0].rstrip() + ", …"


def extract(text: str, *, base_url: str, model: str, complete=None, effort: str = "medium",
            defines: bool = False) -> dict:
    """One model call. -> {"rules", "notes", "usage", "latency_s"} and, with `defines`, {"defines"}: the
    names the request introduces, for the list of earlier requests (`--enable index`). Raises when the call fails."""
    from compass import llm
    complete = complete or llm.complete
    res = complete(base_url, model=model, system=PROMPT.read_text() + (DEFINES_PROMPT if defines else ""),
                   user=f"<request>\n{text.strip()}\n</request>", schema=DEFINES_SCHEMA if defines else SCHEMA,
                   schema_name="standing_rules", effort=effort, purpose="standing")
    raw = res["json"].get("standing") if isinstance(res.get("json"), dict) else None
    if not isinstance(raw, list):
        raise ValueError("no `standing` list in the reply")
    rules, notes = verify(raw, text)
    u = res.get("usage") or {}
    return {"rules": rules, "notes": notes, "returned": len(raw), "latency_s": res.get("latency_s"),
            **({"defines": clean_defines(res["json"].get("defines"))} if defines else {}),
            "usage": {"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens")}}
