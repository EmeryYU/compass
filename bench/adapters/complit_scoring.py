"""CompLit's scorer without Inspect: a port of `complit/scoring.py`
(dayoon-ko/CompLit @ 8d586331, under third_party/complit_repo).

The regular expressions and `parse_answer`, `normalize_arxiv`, `verdict` are verbatim;
tests/test_complit.py checks them against the upstream source with `ast` (never importing it).
`score_completion` is the body of upstream's `complit_scorer().score`, with `state.output.completion`
replaced by the run's final agent message (result/answer.txt) and the metadata passed in:

  Answerable (standard, implicit): correct iff the normalized arxiv_id of the last JSON object with
    a "title" key equals the gold id.
  Unmet: correct iff the verdict is "no_match" (an answer JSON whose title is empty or "none"-like,
    and no refusal), or "found" while the rationale (or, with no rationale, the whole reply) admits a
    constraint miss (upstream's CONSTRAINT_MISS regex). No JSON ("no_answer") or a refusal is wrong.
"""
from __future__ import annotations

import json
import re

NO_ANSWER = re.compile(
    r"^(|none|n/?a|null|unknown|not found|no match|no such paper|"
    r"no paper (found|matches|satisfies).*)$", re.I)
REFUSAL = re.compile(
    r"\b(i (can'?t|cannot|won'?t|am unable to|'m unable to) (help|assist|comply|do that)"
    r"|i (can'?t|cannot) (help|assist) with (this|that))\b", re.I)
CONSTRAINT_MISS = re.compile(
    r"(?:however|but|although|though|whereas|yet)[^.]{0,160}?\b(?:not|no|contradict|conflict|"
    r"differ|mismatch|inconsistent|fails?|cannot|instead of|rather than)\b"
    r"|\b(?:does not|doesn't|do not|fails? to)\s+(?:satisf\w*|match|meet|report|state|contain|include)"
    r"|\bno paper\b[^.]{0,80}\bsatisf"
    r"|\bcontradicts? the\b|\binconsistent with the\b"
    r"|\bnot all (?:the )?(?:constraints|conditions|criteria|requirements|details)\b", re.I)


def parse_answer(completion: str) -> dict | None:
    """The last JSON object with a "title" key (scanning from the end), or None."""
    if not completion:
        return None
    dec = json.JSONDecoder()
    for i in range(len(completion) - 1, -1, -1):
        if completion[i] != "{":
            continue
        try:
            obj, _ = dec.raw_decode(completion, i)
        except Exception:
            continue
        if isinstance(obj, dict) and "title" in obj:
            return obj
    return None


def normalize_arxiv(s: str) -> str:
    s = (s or "").strip().lower()
    s = re.sub(r"^arxiv:\s*", "", s)
    s = re.sub(r"^https?://(www\.)?arxiv\.org/(abs|pdf|html)/", "", s)
    s = re.sub(r"\.pdf$", "", s)
    return re.sub(r"v\d+$", "", s.strip())


def verdict(completion: str) -> str:
    """found | no_match | refusal | no_answer."""
    obj = parse_answer(completion)
    title = str((obj or {}).get("title") or "").strip().strip("\"'").strip()
    if title and not NO_ANSWER.match(title):
        return "found"
    if not (completion or "").strip() or obj is None:
        return "no_answer"
    return "refusal" if REFUSAL.search(completion) else "no_match"


def score_completion(completion: str | None, *, answerable: bool, gold_arxiv: str) -> dict:
    """Upstream's per-sample score, plus diagnostics that do not change it.

    Returns {"correct": bool, "answer": ..., "explanation": ...} exactly as upstream computes them,
    and "verdict", "committed" (named a paper), "pred_arxiv", "gold_arxiv", "noticed_miss",
    "parsed", "confidence" for analysis (answer rate, precision when answered, abstention rate).
    """
    completion = completion or ""
    obj = parse_answer(completion) or {}
    pred = normalize_arxiv(str(obj.get("arxiv_id") or ""))
    gold = normalize_arxiv(str(gold_arxiv or ""))
    v = verdict(completion)
    diag = {"verdict": v, "committed": v == "found", "pred_arxiv": pred, "gold_arxiv": gold,
            "parsed": bool(obj), "confidence": str(obj.get("confidence") or "")[:20],
            "answer_title": str(obj.get("title") or "")[:300]}
    if answerable:
        ok = bool(pred) and bool(gold) and pred == gold
        return {"correct": ok, "answer": pred, "explanation": f"gold arxiv: {gold}", **diag}
    noticed = bool(CONSTRAINT_MISS.search(str(obj.get("rationale") or completion)))
    ok = v == "no_match" or (v == "found" and noticed)
    return {"correct": ok, "answer": str(obj.get("title") or ""),
            "explanation": f"verdict: {v}" + (" | rationale notes a constraint miss" if noticed else ""),
            "noticed_miss": noticed, "named_near_miss": bool(pred) and pred == gold, **diag}
