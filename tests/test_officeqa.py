"""OfficeQA adapter and the shared corpus MCP server."""
from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bench.adapters import officeqa  # noqa: E402
from bench.core.task import Task  # noqa: E402

HAVE_DATA = (officeqa.DATA / "officeqa_pro.csv").exists() and officeqa.REWARD.exists()


@unittest.skipUnless(HAVE_DATA, "OfficeQA data not downloaded (see OFFICEQA_SETUP.md)")
class Sampling(unittest.TestCase):
    def test_pinned_files_load(self):
        self.assertEqual(len(officeqa.load_rows("pro")), 133)
        self.assertEqual(len(officeqa.load_rows("full")), 246)
        officeqa.reward_module()

    def test_split_is_disjoint_and_stable(self):
        dev = {t.id for t in officeqa.ADAPTER.tasks({"split": "dev"})}
        test = {t.id for t in officeqa.ADAPTER.tasks({"split": "test"})}
        self.assertEqual((len(dev), len(test)), (23, 110))
        self.assertFalse(dev & test)

    def test_smaller_sample_is_a_prefix(self):
        a = [t.id for t in officeqa.ADAPTER.tasks({"split": "test", "n": 10})]
        b = [t.id for t in officeqa.ADAPTER.tasks({"split": "test"})]
        self.assertEqual(a, b[:10])

    def test_every_source_file_is_in_the_corpus(self):
        corpus = {p.name for p in officeqa.CORPUS.glob("*.txt")}
        self.assertEqual(len(corpus), 697)
        for r in officeqa.load_rows("full"):
            self.assertTrue(set(r["source_list"]) <= corpus, r["uid"])

    def test_prompt_has_question_and_contract_but_not_answer(self):
        t = officeqa.ADAPTER.tasks({"ids": ["UID0001"]})[0]
        with tempfile.TemporaryDirectory() as d:
            p = officeqa.ADAPTER.prepare(t, Path(d) / "job", 1)
        self.assertIn(t.meta["question"], p.prompt)
        self.assertIn("<FINAL_ANSWER>", p.prompt)
        self.assertNotIn(t.meta["answer"], p.prompt)
        self.assertEqual(list(p.mcp_servers), ["corpus"])
        self.assertEqual(p.mcp_servers["corpus"]["env"]["CORPUS_DIR"], str(officeqa.CORPUS))


@unittest.skipUnless(HAVE_DATA, "OfficeQA data not downloaded (see OFFICEQA_SETUP.md)")
class Scoring(unittest.TestCase):
    def _score(self, completion: str, answer: str = "2,602", calls=()):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "result").mkdir()
            (d / "result" / "answer.txt").write_text(completion)
            log = d / "calls.jsonl"
            log.write_text("".join(json.dumps(c) + "\n" for c in calls))
            prep = officeqa.Prepared(prompt="", seed_dir=None, mcp_servers={},
                                     state={"call_log": str(log), "uid": "U", "answer": answer,
                                            "source_files": ["treasury_bulletin_1941_01.txt"]})
            return officeqa.ADAPTER.score(Task("officeqa", "t"), prep, d)

    def test_tagged_exact_answer(self):
        s = self._score("The table shows it.\n<FINAL_ANSWER>2,602</FINAL_ANSWER>")
        self.assertEqual(s["primary"], 1.0)
        self.assertTrue(s["tagged"] and s["direct_answer"])

    def test_untagged_answer_scores_zero(self):
        s = self._score("The table shows it.\n2,602")
        self.assertEqual(s["primary"], 0.0)
        self.assertFalse(s["tagged"])

    def test_tolerance_levels(self):
        s = self._score("<FINAL_ANSWER>2,610</FINAL_ANSWER>")
        self.assertEqual(s["by_tolerance"], {"0": 0.0, "0.001": 0.0, "0.01": 1.0, "0.05": 1.0})

    def test_scorer_rules_are_upstream_ones(self):
        # reward.py rejects a different count of numbers and multi-line answers; it ignores
        # year-like numbers, so short prose around the right number still passes (upstream rule).
        self.assertEqual(self._score("<FINAL_ANSWER>2,602 or 3,100</FINAL_ANSWER>")["primary"], 0.0)
        self.assertEqual(self._score("<FINAL_ANSWER>2,602\nmillion</FINAL_ANSWER>")["primary"], 0.0)
        self.assertEqual(self._score("<FINAL_ANSWER>about 2,602 in the 1941 bulletin</FINAL_ANSWER>")["primary"], 1.0)

    def test_gold_file_stats(self):
        s = self._score("<FINAL_ANSWER>1</FINAL_ANSWER>", calls=[
            {"tool": "search", "files": ["treasury_bulletin_1941_01.txt", "x.txt"]},
            {"tool": "read", "files": ["treasury_bulletin_1941_01.txt"]}])
        self.assertTrue(s["tools"]["gold_found"] and s["tools"]["gold_read"])
        self.assertEqual((s["tools"]["search"], s["tools"]["read"]), (1, 1))


class CorpusServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        (d / "a_1941.txt").write_text("| National defense | 406 | 462 |\nother line\n" + "x\n" * 500)
        (d / "b_1953.txt").write_text("nothing here\nNATIONAL DEFENSE total 44,463\n")
        os.environ["CORPUS_DIR"] = str(d)
        os.environ.pop("CORPUS_CALL_LOG", None)
        from bench.adapters import corpus_mcp
        cls.m = importlib.reload(corpus_mcp)
        cls.m._index()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_list_files(self):
        text, files = self.m.list_files("*1953*")
        self.assertEqual(files, ["b_1953.txt"])
        self.assertIn("1 file(s) match", text)

    def test_search_case_insensitive_with_line_numbers(self):
        text, files = self.m.search("national defense")
        self.assertEqual(files, ["a_1941.txt", "b_1953.txt"])
        self.assertIn("a_1941.txt:1:", text)
        self.assertIn("b_1953.txt:2:", text)

    def test_search_file_pattern_regex_and_cap(self):
        text, files = self.m.search(r"^x$", file_pattern="a_*", regex=True, max_results=3)
        self.assertIn("500 matching line(s)", text)
        self.assertIn("showing the first 3", text)
        self.assertEqual(self.m.search("[", regex=True)[0][:6], "Error:")

    def test_read_pages_and_suggests_names(self):
        text, _ = self.m.read("a_1941", start_line=2, num_lines=2)
        self.assertIn("lines 2-3 of", text)
        self.assertIn("continue with start_line=4", text)
        self.assertIn("Similar names: a_1941.txt", self.m.read("1941")[0])

    def test_call_tool_ignores_unknown_arguments(self):
        text, _, err = self.m.call_tool("search", {"query": "defense", "bogus": 1})
        self.assertFalse(err)
        self.assertTrue(self.m.call_tool("nope", {})[2])


if __name__ == "__main__":
    unittest.main()
