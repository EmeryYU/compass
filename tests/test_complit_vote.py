"""The CompLit equal-budget vote rule (bench/analysis/complit_vote.py, COMPLIT_SETUP.md §9)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bench.analysis.complit_vote import vote, vote_key  # noqa: E402


def found(pid, correct, title="T"):
    return {"verdict": "found", "pred_arxiv": pid, "answer_title": title, "correct": correct}


NONE_RIGHT = {"verdict": "no_match", "pred_arxiv": "", "correct": True}
REFUSAL = {"verdict": "refusal", "pred_arxiv": "", "correct": False}
NO_ANSWER = {"verdict": "no_answer", "pred_arxiv": "", "correct": False}


class Vote(unittest.TestCase):
    def test_keys(self):
        self.assertEqual(vote_key(found("2301.00001", True)), "found:2301.00001")
        self.assertEqual(vote_key(found("", False, "  A  Paper ")), "found:title:a paper")
        self.assertEqual(vote_key(NONE_RIGHT), "no_match")
        self.assertEqual(vote_key(REFUSAL), "refusal")
        self.assertIsNone(vote_key(NO_ANSWER))

    def test_majority_wins(self):
        runs = [(1, found("a", False)), (2, NONE_RIGHT), (3, NONE_RIGHT)]
        self.assertTrue(vote(runs)["correct"])

    def test_tie_goes_to_lowest_seed_group(self):
        runs = [(2, NONE_RIGHT), (1, found("a", False)), (3, found("a", False)), (4, NONE_RIGHT)]
        self.assertFalse(vote(runs)["correct"])          # {1, 3} vs {2, 4}: seed 1 wins

    def test_group_answer_is_lowest_seed_member(self):
        # same paper, scored differently (unmet: one rationale admits the miss): the lowest seed counts
        runs = [(3, found("a", True)), (1, found("a", False))]
        self.assertFalse(vote(runs)["correct"])

    def test_no_answer_does_not_vote(self):
        self.assertIsNone(vote([(1, NO_ANSWER), (2, NO_ANSWER)]))
        self.assertTrue(vote([(1, NO_ANSWER), (2, NONE_RIGHT)])["correct"])

    def test_refusal_and_no_match_are_different_votes(self):
        runs = [(1, REFUSAL), (2, NONE_RIGHT), (3, NONE_RIGHT)]
        self.assertTrue(vote(runs)["correct"])


if __name__ == "__main__":
    unittest.main()
