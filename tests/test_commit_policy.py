"""v4: answer-format rule, abstention flag in the design, non-answer and commit checks in the stop gate."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from compass.epistemic import design  # noqa: E402
from compass.finalize import stop_gate  # noqa: E402

COMPLIT_ABSTAIN = ('I could not verify a paper.\n{"title": "", "arxiv_id": "", "rationale": "No candidate meets '
                   'the discrete-time model.", "confidence": "high"}')
COMPLIT_ANSWER = '{"title": "Resilient Consensus", "arxiv_id": "1811.00691", "rationale": "...", "confidence": "high"}'


class Design(unittest.TestCase):
    def test_abstention_flag_only_when_true(self):
        base = {"requirements": [{"id": "R1", "description": "Find the paper", "evidence": "id"}], "coverage_tables": []}
        self.assertTrue(design.normalize({**base, "abstention_allowed": True})[0]["abstention_allowed"])
        self.assertFalse(design.normalize({**base, "abstention_allowed": "yes"})[0]["abstention_allowed"])
        self.assertFalse(design.normalize(base)[0]["abstention_allowed"])

    def test_instructions_state_format_and_abstention_rule(self):
        d = design.normalize({"requirements": [{"id": "R1", "description": "Answer", "evidence": "x"}],
                              "coverage_tables": [], "abstention_allowed": True})[0]
        text = design.instructions(d)
        self.assertIn("follow the answer format the task specifies", text)
        self.assertIn("allows answering that nothing qualifies", text)
        d["abstention_allowed"] = False
        self.assertNotIn("nothing qualifies", design.instructions(d))

    def test_prompt_has_the_new_rules(self):
        p = design.PROMPT.read_text()
        self.assertIn("abstention_allowed", p)
        self.assertIn("steps toward it, not entries", p)


class NonAnswer(unittest.TestCase):
    def test_slot_reading(self):
        self.assertIsNone(stop_gate.non_answer("No email was sent because nothing is outstanding."))  # LOCA style
        self.assertIsNone(stop_gate.non_answer("<FINAL_ANSWER>44,393</FINAL_ANSWER>"))
        self.assertIsNone(stop_gate.non_answer("<FINAL_ANSWER>[2018, 2.87]</FINAL_ANSWER>"))
        self.assertIsNotNone(stop_gate.non_answer("<FINAL_ANSWER>GDP data unavailable</FINAL_ANSWER>"))
        self.assertIsNotNone(stop_gate.non_answer("<FINAL_ANSWER>[unavailable, unavailable]</FINAL_ANSWER>"))
        self.assertIsNotNone(stop_gate.non_answer("<FINAL_ANSWER>Cannot be determined from the corpus</FINAL_ANSWER>"))
        self.assertIsNotNone(stop_gate.non_answer("<FINAL_ANSWER> </FINAL_ANSWER>"))

    def test_blocks_when_abstention_not_allowed(self):
        g = {}
        block, kind = stop_gate.decide("<FINAL_ANSWER>unavailable</FINAL_ANSWER>", gate=g, ev=None,
                                       fraction_used=0.3, epistemic=True)
        self.assertEqual(kind, "withhold")
        self.assertIn("best estimate", block)
        stop_gate.decide("<FINAL_ANSWER>unavailable</FINAL_ANSWER>", gate=g, ev=None, fraction_used=0.3, epistemic=True)
        self.assertEqual(stop_gate.decide("<FINAL_ANSWER>unavailable</FINAL_ANSWER>", gate=g, ev=None,
                                          fraction_used=0.3, epistemic=True)[1], "allow")  # cap: 2 blocks

    def test_not_a_withhold_when_abstention_allowed(self):
        block, kind = stop_gate.decide("<FINAL_ANSWER>none</FINAL_ANSWER>", gate={"commit": 1}, ev=None,
                                       fraction_used=0.3, epistemic=True, abstention_allowed=True)
        self.assertEqual(kind, "allow")


class Commit(unittest.TestCase):
    def test_abstention_is_checked_once(self):
        g = {}
        block, kind = stop_gate.decide(COMPLIT_ABSTAIN, gate=g, ev=None, fraction_used=0.2, epistemic=True,
                                       abstention_allowed=True)
        self.assertEqual(kind, "commit")
        self.assertIn("each of them", block)
        self.assertEqual(stop_gate.decide(COMPLIT_ABSTAIN, gate=g, ev=None, fraction_used=0.2, epistemic=True,
                                          abstention_allowed=True)[1], "allow")

    def test_answers_and_disallowed_tasks_pass(self):
        self.assertEqual(stop_gate.decide(COMPLIT_ANSWER, gate={"verify": 1}, ev=None, fraction_used=0.2, epistemic=True,
                                          abstention_allowed=True)[1], "allow")  # v4.1: after its one verify block
        self.assertEqual(stop_gate.decide(COMPLIT_ABSTAIN, gate={}, ev=None, fraction_used=0.2, epistemic=True)[1],
                         "allow")  # no flag (e.g. design call off): v3 behavior

    def test_not_near_the_deadline(self):
        self.assertEqual(stop_gate.decide(COMPLIT_ABSTAIN, gate={}, ev=None, fraction_used=0.95, epistemic=True,
                                          abstention_allowed=True)[1], "allow")


if __name__ == "__main__":
    unittest.main()


class Verify(unittest.TestCase):
    """v4.1: a committed answer on an abstention-allowed task is checked once against each condition."""
    def test_committed_answer_is_checked_once(self):
        g = {}
        block, kind = stop_gate.decide(COMPLIT_ANSWER, gate=g, ev=None, fraction_used=0.2, epistemic=True,
                                       abstention_allowed=True)
        self.assertEqual(kind, "verify")
        self.assertIn("give the same final answer again", block)
        self.assertEqual(stop_gate.decide(COMPLIT_ANSWER, gate=g, ev=None, fraction_used=0.2, epistemic=True,
                                          abstention_allowed=True)[1], "allow")

    def test_only_on_abstention_tasks_and_named_answers(self):
        self.assertEqual(stop_gate.decide(COMPLIT_ANSWER, gate={}, ev=None, fraction_used=0.2, epistemic=True)[1],
                         "allow")  # OfficeQA/LOCA-style tasks: never
        self.assertFalse(stop_gate.commits(COMPLIT_ABSTAIN))
        self.assertTrue(stop_gate.commits(COMPLIT_ANSWER))
        self.assertFalse(stop_gate.commits('{"title": "none", "arxiv_id": ""}'))
        self.assertTrue(stop_gate.commits("<FINAL_ANSWER>44,463</FINAL_ANSWER>"))
        self.assertFalse(stop_gate.commits("No email was needed because everything is paid."))

    def test_abstention_then_answer_uses_separate_caps(self):
        g = {}
        self.assertEqual(stop_gate.decide(COMPLIT_ABSTAIN, gate=g, ev=None, fraction_used=0.2, epistemic=True,
                                          abstention_allowed=True)[1], "commit")
        self.assertEqual(stop_gate.decide(COMPLIT_ANSWER, gate=g, ev=None, fraction_used=0.2, epistemic=True,
                                          abstention_allowed=True)[1], "verify")

    def test_design_rule_is_limited_to_reply_only_tasks(self):
        p = design.PROMPT.read_text()
        self.assertIn("ONLY deliverable is one answer in the final reply", p)
        self.assertIn("keep one entry per deliverable", p)
