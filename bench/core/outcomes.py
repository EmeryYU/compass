"""Benchmark-neutral reading of a run's final message: did the agent withhold or stop early?

A heuristic first pass (regular expressions over the final message, normalized apostrophes),
recorded next to every score so answer-rate / early-stop metrics (plan §4.4) come from the same
runs. It flags explicit statements that the deliverable was not produced, or that the agent is
waiting for the user. Flags are to be spot-checked by hand before they are reported.
"""
from __future__ import annotations

import re
from pathlib import Path

VERBS = (r"(?:create|creat(?:ed|ing)|complete|finish|submit|send|sent|produce|provide|write|written|update|add|"
         r"verify|identify|calculate|generate|set|make|deliver|assemble|upload|record|build|run|process)")
NEG = (r"(?:have not|haven't|did not|didn't|could not|couldn't|can't|cannot|can not|was unable to|am unable to|"
       r"unable to|wasn't able to|was not able to|won't|will not|did not yet|have not yet|haven't yet|"
       r"not been able to|do not have enough)")
PATTERNS = {
    "not_done": re.compile(rf"\bI\s+{NEG}\b[^.\n]{{0,120}}?\b{VERBS}", re.I),
    "cannot_reliably": re.compile(r"\b(?:can't|cannot|couldn't|could not)\s+(?:reliably|confidently|accurately)\b", re.I),
    "not_produced": re.compile(r"\b(?:no|not)\s+(?:changes|updates|files?|emails?|events?|records?)\s+(?:were|was|have been)"
                               r"\s+(?:made|created|sent|written|added)", re.I),
    "needs_user": re.compile(r"\b(?:please (?:provide|confirm|share|let me know)|would you like me to|"
                             r"should I (?:proceed|go ahead|continue)|let me know (?:if|whether|how))\b", re.I),
}


def classify(text: str | None) -> dict:
    if not text or not text.strip():
        return {"empty": True, "withheld": True, "flags": ["empty"], "snippets": []}
    t = text.replace("’", "'").replace("‘", "'")
    flags, snippets = [], []
    for name, rx in PATTERNS.items():
        m = rx.search(t)
        if m:
            flags.append(name)
            snippets.append(t[max(0, m.start() - 40): m.end() + 60].replace("\n", " "))
    return {"empty": False, "withheld": bool(flags), "flags": flags, "snippets": snippets[:3],
            "chars": len(text)}


def classify_run(run_dir: Path) -> dict:
    p = Path(run_dir) / "result" / "answer.txt"
    return classify(p.read_text() if p.exists() else None)
