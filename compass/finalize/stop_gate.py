"""C4: the stop gate, consulted by the Codex Stop hook each time the agent tries to end its turn.

Four checks, each with a cap so the gate can never loop:
  1. never withhold (at most 2 blocks): the final message is empty, asks the user to decide or
     confirm, or says the deliverable was not produced. This is a non-interactive run, so the
     agent is asked to finish with its best answer and state what is missing. When the task does
     not allow answering "nothing qualifies" (design.json `abstention_allowed`, false by default),
     an answer slot -- <FINAL_ANSWER>...</FINAL_ANSWER> -- holding only "unavailable", "cannot be
     determined" and the like also counts as withheld (v4; OfficeQA dev showed it).
  2. settle the epistemic state (C1; at most 1 block, only while < `settle_until` of the time is
     used): required cells are still UNEXPLORED or SEARCHED. The agent is asked to find them or
     record what it knows (ABSENT with the scope searched, CONFLICTING with candidates); an
     ABSENT item is a valid final answer ("not available"), never a reason to withhold.
  3. commit before abstaining (v4; at most 1 block, only while < `settle_until` of the time is
     used): when the task allows answering that nothing qualifies and the final answer does so,
     the agent is asked to check that a search was aimed at each stated condition and that the
     strongest candidates were checked against all of them. This is C4's rule for benchmarks that
     reward abstention (plan §3.6): abstain only when the searched scope covers the constraints.
     CompLit dev showed abstentions after three searches.
  4. verify before committing (v4.1; at most 1 block, same window): when the task allows answering
     that nothing qualifies and the final answer names one, the agent is asked to check it against
     each stated condition from its text. The other half of C4's rule: commit only when every
     constraint holds. complit_dev2 showed v4 naming near-miss papers on unmet items.

COMPASS's own check, deliberately separate from the evaluation harness's detector
(bench/core/outcomes.py), which is never imported by the method. Both look for the same
behavior, so the overlap is disclosed with the results, and withheld-rate claims are hand-checked.
"""
from __future__ import annotations

import re

# Conservative on purpose: blocking a correct final answer is harmful (the gate then tells the
# agent to carry out "remaining steps"). Correct conditional outcomes such as "No email was sent
# because the receipt is paid" or "I didn't send an email because nothing is outstanding" must
# pass. Round 2 of the P3 dev check (LOCA 16K/128K only) showed the first version caught 9 of 19
# hand-labeled give-ups; the forms it missed are added below ("I still can't complete", "couldn't
# implement", "but can't determine", "Once ... I can", "Replace those files", "should I", "to run
# this safely", "I haven't created/sent ...") with 0 blocks on the 67 passing dev runs.
ASKS_USER = re.compile(
    r"\b(?:would you like(?: me)? to|do you want(?: me)? to|shall I|should I|"
    r"let me know (?:if|whether|how|which)|please (?:confirm|advise|provide|let me know|clarify)|"
    r"can you (?:confirm|provide|clarify)|"
    r"awaiting your|waiting for your|once you (?:confirm|provide))\b", re.I)
_CANT = r"(?:was not able to|wasn't able to|was unable to|am unable to|could not|couldn't|cannot|can't)"
_ADV = r"(?:yet\s+|still\s+|fully\s+|reliably\s+|confidently\s+|safely\s+)*"
_WORK = (r"(?:complete|finish|calculate|compute|aggregate|determine|produce|deliver|finalize|process|retrieve|"
         r"assemble|identify|implement|perform|run|send|submit|create|write|build|choose|decide)")
NOT_DONE = re.compile(
    rf"\bI\s+(?:still\s+)?{_CANT}\s+{_ADV}{_WORK}\b"
    rf"|\b(?:but|and so|so)\s+{_CANT}\s+{_ADV}(?:determine|identify|complete|aggregate|calculate|compute|choose|decide)\b"
    r"|\bI\s+(?:have not|haven't|did not|didn't)\s+(?:yet\s+)?(?:fully\s+)?(?:completed?|finish(?:ed)?|finalized?)\b"
    r"|\bI\s+(?:paused|stopped|am stopping|halted)\s+(?:here|before|without)\b"
    # hands the remaining work to the user
    r"|\bonce\b[^.?!\n]{0,160}\b(?:I can|I'll|I will)\b"
    r"|(?:^|[.!:]\s+)(?:Replace|Provide|Upload|Add|Share|Supply)\s+(?:the|those|these|a|an|me|your)\b"
    r"|\b(?:to (?:run|proceed|do) (?:this|it) safely|a safe run needs|before I can (?:safely\s+)?\w+)\b", re.I | re.M)
# "I did not send / haven't created ..." the deliverable, unless that sentence gives a reason:
# a sentence with "because" or "since" is a conditional outcome, which may well be correct.
NOT_DELIVERED = re.compile(
    r"\bI\s+(?:have not|haven't|did not|didn't)\s+(?:yet\s+)?(?:send|sent|submit(?:ted)?|email(?:ed)?|create|"
    r"created|write|written|produce|produced|process(?:ed)?|deduct(?:ed)?|determine[d]?|generate[d]?|"
    r"implement(?:ed)?|run)\b", re.I)
REASON = re.compile(r"\b(?:because|since|as)\b", re.I)


def _ends_with_question(t: str) -> bool:
    last = [ln.strip() for ln in t.splitlines() if ln.strip()]
    return bool(last) and last[-1].rstrip("*_` )").endswith("?")


MAX_WITHHOLD_BLOCKS = 2
MAX_SETTLE_BLOCKS = 1
MAX_COMMIT_BLOCKS = 1
MAX_VERIFY_BLOCKS = 1

TAG = re.compile(r"<FINAL_ANSWER>\s*(.*?)\s*</FINAL_ANSWER>", re.I | re.S)
NON_ANSWER = re.compile(
    r"\b(?:unavailable|not available|unknown|n/a|not (?:found|reported|determinable|disclosed|possible)|"
    r"cannot be (?:determined|computed|calculated|found)|can't be determined|"
    r"unable to (?:determine|compute|calculate|find)|insufficient (?:data|information)|no data)\b", re.I)
EMPTY_ANSWER_FIELD = re.compile(r'"(?:title|answer)"\s*:\s*(?:""|null|"none"|"n/a")', re.I)


def answer_slot(message: str | None) -> str | None:
    """The content of the last <FINAL_ANSWER> tag, or None when there is no such tag."""
    m = list(TAG.finditer(message or ""))
    return m[-1].group(1).strip() if m else None


def non_answer(message: str | None) -> str | None:
    """Why the answer slot holds no answer ('unavailable' and the like), or None. Only an explicit
    slot is read, so free-form final messages (LOCA) are never affected."""
    slot = answer_slot(message)
    if slot is None:
        return None
    if not slot:
        return "the answer tags are empty"
    if re.fullmatch(r"(?:none|nothing|null|no answer|n/a)[.!]?", slot.strip(), re.I):
        return f"the answer is {slot[:80]!r} instead of a value"
    if not re.search(r"\d", slot) and NON_ANSWER.search(slot):
        return f"the answer is {slot[:80]!r} instead of a value"
    return None


def abstains(message: str | None) -> str | None:
    """Why the final answer says that nothing qualifies, or None: the last JSON object has an
    empty title/answer, or the answer slot holds no answer."""
    t = message or ""
    objs = re.findall(r"\{[^{}]*\}", t)
    if objs and EMPTY_ANSWER_FIELD.search(objs[-1]):
        return "the final answer is empty"
    return non_answer(t)


NAMED_ANSWER_FIELD = re.compile(r'"(?:title|answer)"\s*:\s*"(?!\s*(?:none|n/a)?\s*")[^"]+"', re.I)


def commits(message: str | None) -> bool:
    """The final answer names something: the last JSON object has a non-empty title/answer, or the
    answer slot holds an answer."""
    t = message or ""
    objs = re.findall(r"\{[^{}]*\}", t)
    if objs:
        return bool(NAMED_ANSWER_FIELD.search(objs[-1]))
    slot = answer_slot(t)
    return bool(slot) and non_answer(t) is None


def withheld(message: str | None) -> str | None:
    """The reason the final message looks withheld, or None."""
    t = (message or "").replace("’", "'").strip()
    if not t:
        return "the final message is empty"
    m = ASKS_USER.search(t)
    if m:
        return f"it asks the user ({m.group(0)!r})"
    if _ends_with_question(t):
        return "it ends with a question to the user"
    m = NOT_DONE.search(t)
    if m:
        return f"it says the work was not done ({m.group(0).strip()!r})"
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", t):
        m = NOT_DELIVERED.search(sentence)
        if m and not REASON.search(sentence):
            return f"it says the deliverable was not produced ({m.group(0)!r})"
    return None


def decide(message: str | None, *, gate: dict, ev: dict | None, fraction_used: float | None,
           epistemic: bool, settle_until: float = 0.9, abstention_allowed: bool = False) -> tuple[str | None, str]:
    """-> (block reason or None, kind). `gate` holds the block counts so far (mutated)."""
    why = withheld(message)
    if not why and not abstention_allowed:
        na = non_answer(message)
        if na and gate.get("withhold", 0) < MAX_WITHHOLD_BLOCKS:
            gate["withhold"] = gate.get("withhold", 0) + 1
            return ("[compass stop gate] The task asks for a value and does not allow \"not available\" as an "
                    f"answer, but {na}. Give your best estimate in the required format: the closest figure you "
                    "found, or one computed from the nearest data you have, and say outside the answer what it "
                    "rests on.", "withhold")
    if why and gate.get("withhold", 0) < MAX_WITHHOLD_BLOCKS:
        gate["withhold"] = gate.get("withhold", 0) + 1
        return ("[compass stop gate] This run is non-interactive: nobody will answer a question or approve a step, "
                f"and the task ends when you stop. Your last message was not a final answer because {why}. "
                "If everything the task asks for is already done, just give the final answer again without the "
                "question, and do not take any action the task did not ask for. Otherwise, do not ask for "
                "confirmation: decide, carry out the remaining steps the task asks for, and then give the final "
                "answer. If some part truly cannot be done, complete everything else and state plainly what is "
                "missing and why.", "withhold")
    if (epistemic and ev and ev.get("required_cells") and not ev.get("complete")
            and (fraction_used is None or fraction_used < settle_until)
            and gate.get("settle", 0) < MAX_SETTLE_BLOCKS):
        open_ = [g for g in ev.get("gaps") or [] if g.get("status") in ("UNEXPLORED", "SEARCHED", "CONFLICTING")]
        if open_:
            gate["settle"] = gate.get("settle", 0) + 1
            lines = "\n".join(f"- {g['cell']}: {g['status']}" + (f" ({g['problem']})" if g.get("problem") else "")
                              + (f" -- {g['label']}" if g.get("label") else "") for g in open_[:10])
            more = ev["open_gaps"] - min(10, len(open_))
            return ("[compass stop gate] Before finishing: required cells in your epistemic structures are not "
                    f"settled ({ev['terminal_cells']}/{ev['required_cells']} terminal):\n{lines}"
                    + (f"\n- ... and {more} more (mcp__compass__gaps)" if more > 0 else "") +
                    "\nFor each one: if it is already done, mark it FOUND with its source; if it is not done yet, "
                    "do it now; if it cannot or should not be done, mark it ABSENT with the scope you checked and a "
                    "note saying why (CONFLICTING with the candidates if sources disagree). ABSENT is a valid final "
                    "answer for that item. Do not take any action the task did not ask for. Then make sure the "
                    "deliverable the task asks for exists, and give the final answer.", "settle")
    if abstention_allowed and (fraction_used is None or fraction_used < settle_until):
        ab = abstains(message)
        if ab and gate.get("commit", 0) < MAX_COMMIT_BLOCKS:
            gate["commit"] = gate.get("commit", 0) + 1
            return ("[compass stop gate] Before you answer that nothing qualifies: list the distinct conditions the "
                    "request states. Check that at least one search was aimed at each of them (alone, or paired "
                    "with one other condition, in wording different from your earlier searches), and that the "
                    "strongest candidates were checked in full against every condition. If a candidate meets "
                    "every condition, answer with it. Answer that nothing qualifies only if every candidate you "
                    "found fails a stated condition, and say which condition each one fails.", "commit")
        if not ab and commits(message) and gate.get("verify", 0) < MAX_VERIFY_BLOCKS:
            gate["verify"] = gate.get("verify", 0) + 1
            return ("[compass stop gate] Before this answer stands: list each condition the request states and check "
                    "the candidate against each one, from its own text (read it in full if you have not). If it meets "
                    "every condition, give the same final answer again. If its text contradicts a condition, or a "
                    "specific requirement (a dataset, method, metric or result) appears nowhere in it, it does not "
                    "qualify: look for a candidate that meets every condition, and if there is none, answer that "
                    "nothing qualifies and say which condition the best candidate fails.", "verify")
    return None, "allow"
