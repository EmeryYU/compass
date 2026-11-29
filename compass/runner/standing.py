"""Extract standing rules from a request and check quotes against the original text."""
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
    parts = re.split(r"(?<=[.!?;:])\s+|\n+", text)
    return [sentence for sentence in map(_norm, parts) if sentence]


def _in_request(rule: str, flat: str, sentences: list[str]) -> tuple[str | None, bool]:
    """Return the original wording and whether the quote required repair."""
    if rule in flat:
        return rule, False
    matched = []
    for sentence in _sentences(rule):
        if sentence in flat:
            matched.append(sentence)
            continue
        matches = ((difflib.SequenceMatcher(None, sentence, candidate).ratio(), candidate) for candidate in sentences)
        score, closest = max(matches, key=lambda match: match[0], default=(0.0, None))
        if closest is None or score < MIN_SIMILARITY:
            return None, True
        matched.append(closest)
    return " ".join(matched) or None, True


def verify(rules: list, text: str) -> tuple[list[str], list[str]]:
    """Return verified quotes and notes about repairs and omissions."""
    flat = _norm(text)
    sentences = _sentences(text)
    kept, notes = [], []
    for raw in rules:
        if not isinstance(raw, str):
            continue
        quote = _norm(raw)
        if not quote:
            continue
        rule, changed = _in_request(quote, flat, sentences)
        if rule is None:
            notes.append(f"dropped (not in the request): {quote[:120]}")
            continue
        if changed:
            notes.append(f"replaced by the request's wording: {quote[:80]}")
        if any(rule in prior for prior in kept):
            continue
        kept = [prior for prior in kept if prior not in rule]
        if len(rule) > MAX_RULE_CHARS:
            notes.append(f"dropped (longer than {MAX_RULE_CHARS} characters): {rule[:80]}")
            continue
        kept.append(rule)

    verified = []
    total = 0
    for rule in kept:
        if len(verified) >= MAX_RULES or total + len(rule) > MAX_TOTAL_CHARS:
            notes.append(f"dropped (over the size limit): {rule[:80]}")
            continue
        verified.append(rule)
        total += len(rule)
    return verified, notes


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
    """Normalize the reply to a single index line."""
    if not isinstance(raw, str):
        return ""
    names = _norm(raw)
    if len(names) <= MAX_DEFINES_CHARS:
        return names
    return names[:MAX_DEFINES_CHARS].rsplit(",", 1)[0].rstrip() + ", …"


def extract(text: str, *, base_url: str, model: str, complete=None, effort: str = "medium",
            defines: bool = False) -> dict:
    """Extract and verify quotes, optionally collecting names for the request index."""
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
