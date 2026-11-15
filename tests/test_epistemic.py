"""Unit tests for P3: C1 epistemic cells and C4 finalization.  python3 -m unittest discover -s tests"""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from compass.epistemic import cells, states as S  # noqa: E402
from compass.epistemic.ledger import Ledger  # noqa: E402
from compass.finalize import policy, stop_gate  # noqa: E402
from compass.store.store import Store  # noqa: E402
from compass.structures import answer_view, validator  # noqa: E402

A1, A2 = "$.sec.get_filing.acme_10k_aaaaaa", "$.sec.get_filing.acme_10q_bbbbbb"
LEDGER = Ledger({A1, A2, "$.web.search.acme_cccccc"}, args_text='{"url": "https://acme.com/ir"}')


class States(unittest.TestCase):
    def test_refs_forms(self):
        self.assertEqual(S.refs({"10K": ["Item7", "Item8"], "10Q": []}), ["10K#Item7", "10K#Item8", "10Q"])
        self.assertEqual(S.refs([{"src": "b"}, "a", "a"]), ["a", "b"])
        self.assertEqual(S.refs(None), [])

    def test_valid_states(self):
        self.assertEqual(S.problems({"status": "UNEXPLORED"}, None, LEDGER), [])
        self.assertEqual(S.problems({"status": "SEARCHED", "scope": [A1]}, None, LEDGER), [])
        self.assertEqual(S.problems({"status": "FOUND", "sources": [A1]}, 5, LEDGER), [])
        self.assertEqual(S.problems({"status": "ABSENT", "scope": [A1, A2 + "#Item7"]}, None, LEDGER), [])
        self.assertEqual(S.problems({"status": "CORROBORATED", "sources": [A1, A2]}, 5, LEDGER), [])
        c = [{"v": 1, "src": A1}, {"v": 2, "src": A2}]
        self.assertEqual(S.problems({"status": "CONFLICTING", "candidates": c}, None, LEDGER), [])
        self.assertEqual(S.problems({"status": "RESOLVED", "candidates": c, "rule": "latest"}, 2, LEDGER), [])

    def test_invariants(self):
        p = lambda st, v=None: " ".join(S.problems(st, v, LEDGER))  # noqa: E731
        self.assertIn("needs a scope", p({"status": "SEARCHED"}))
        self.assertIn("never inspected", p({"status": "ABSENT", "scope": ["$.sec.get_filing.other_zzzzzz"]}))
        self.assertIn("has a value", p({"status": "ABSENT", "scope": [A1]}, 3))
        self.assertIn("no value", p({"status": "FOUND", "sources": [A1]}))
        self.assertIn("needs sources", p({"status": "FOUND", "scope": [A1]}, 3))
        self.assertIn("two distinct documents", p({"status": "CORROBORATED", "sources": [A1, A1 + "#p2"]}, 3))
        self.assertIn("two candidates", p({"status": "CONFLICTING", "candidates": [{"v": 1, "src": A1}, {"v": 1, "src": A2}]}))
        self.assertIn("needs the rule", p({"status": "RESOLVED", "candidates": [{"v": 1, "src": A1}, {"v": 2, "src": A2}]}, 1))
        self.assertIn("not one of the candidates", p({"status": "RESOLVED", "rule": "r",
                                                      "candidates": [{"v": 1, "src": A1}, {"v": 2, "src": A2}]}, 3))
        self.assertIn("has a value but status SEARCHED", p({"status": "SEARCHED", "scope": [A1]}, 3))
        self.assertIn("is not one of", p({"status": "MAYBE"}))

    def test_transitions(self):
        self.assertIsNone(S.transition_problem(None, "FOUND"))
        self.assertIsNone(S.transition_problem("SEARCHED", "ABSENT"))
        self.assertIsNone(S.transition_problem("ABSENT", "FOUND"))
        self.assertIsNone(S.transition_problem("CONFLICTING", "RESOLVED"))
        self.assertIsNotNone(S.transition_problem("FOUND", "SEARCHED"))
        self.assertIsNotNone(S.transition_problem("FOUND", "UNEXPLORED"))
        self.assertIsNotNone(S.transition_problem("CONFLICTING", "FOUND"))

    def test_terminal(self):
        f = {"status": "FOUND", "sources": [A1]}
        self.assertTrue(S.terminal(f, 1, ledger=LEDGER))
        self.assertFalse(S.terminal(f, 1, corroboration=True, ledger=LEDGER))
        self.assertFalse(S.terminal({"status": "ABSENT", "scope": ["$.nope.x.y_000000"]}, None, ledger=LEDGER))
        self.assertTrue(S.terminal({"status": "ABSENT", "scope": [A1]}, None, ledger=LEDGER))
        self.assertFalse(S.terminal({"status": "SEARCHED", "scope": [A1]}, None, ledger=LEDGER))


class LedgerTest(unittest.TestCase):
    def test_has(self):
        with tempfile.TemporaryDirectory() as t:
            ws = Path(t)
            (ws / "notes.txt").write_text("x")
            led = Ledger({A1}, args_text='{"url": "https://acme.com/ir"}', workspace=ws)
            self.assertTrue(led.has(A1))
            self.assertTrue(led.has("ref:" + A1 + "#Item7"))
            self.assertTrue(led.has("$.sec.get_filing"))
            self.assertTrue(led.has("$.sec"))
            self.assertFalse(led.has("$.sec.get_filing.other_123456"))
            self.assertTrue(led.has("file:notes.txt"))
            self.assertFalse(led.has("file:missing.txt"))
            self.assertTrue(led.has("https://acme.com/ir"))
            self.assertFalse(led.has("https://other.com"))
            self.assertFalse(led.has("my memory"))

    def test_from_store(self):
        with tempfile.TemporaryDirectory() as t:
            st = Store(Path(t))
            a = st.put_tool_result("canvas", "list_courses", {"term": "fall"}, {"items": [1]})["address"]
            led = Ledger.from_store(st)
            self.assertTrue(led.has(a) and led.has("$.canvas.list_courses"))


class Cells(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        cells.write_design(self.ws, {"name": "ceo", "primaryKey": ["company"], "expected_rows": 3,
                                     "fields": [{"name": "company", "type": "string"},
                                                {"name": "ceo", "type": "string", "weight": 2},
                                                {"name": "since", "type": "integer"},
                                                {"name": "note", "type": "string", "required": False}]})

    def tearDown(self):
        self.tmp.cleanup()

    def mark(self, *a, **k):
        return cells.mark(self.ws, *a, ledger=LEDGER, **k)

    def test_design_is_valid_structure(self):
        self.assertEqual(validator.check(self.ws), [])
        desc = json.loads((self.ws / "data_structures" / "ceo.resource.json").read_text())
        self.assertTrue(desc["ctx:epistemic"])
        self.assertEqual(desc["schema"]["primaryKey"], ["company"])

    def test_mark_and_coverage(self):
        r = self.mark("ceo", "ACME", "ceo", "FOUND", value="Ann", set_value=True, sources=[A1])
        self.assertTrue(r["terminal"] and r["created_entry"])
        ev = cells.evaluate(self.ws, LEDGER)
        # 3 expected rows x (ceo w2 + since w1) = 9 weight; ACME.ceo terminal = 2
        self.assertAlmostEqual(ev["coverage"], 2 / 9, places=4)
        self.assertEqual(ev["required_cells"], 6)
        self.mark("ceo", "ACME", "since", "SEARCHED", scope=[A1])
        self.mark("ceo", "ACME", "since", "ABSENT", scope=[A2])
        row = json.loads((self.ws / "data_structures" / "ceo.jsonl").read_text().splitlines()[0])
        self.assertEqual(row["_state"]["since"]["scope"], sorted([A1, A2]))  # scopes accumulate
        self.assertIsNone(row["since"])
        ev = cells.evaluate(self.ws, LEDGER)
        self.assertAlmostEqual(ev["coverage"], 3 / 9, places=4)
        self.assertFalse(ev["complete"])
        self.assertEqual(validator.check(self.ws), [])  # _state is allowed by the base validator

    def test_mark_rejects_invalid(self):
        with self.assertRaisesRegex(ValueError, "never inspected"):
            self.mark("ceo", "ACME", "ceo", "ABSENT", scope=["$.made.up.place_000000"])
        with self.assertRaisesRegex(ValueError, "no value"):
            self.mark("ceo", "ACME", "ceo", "FOUND", sources=[A1])
        self.mark("ceo", "ACME", "ceo", "FOUND", value="Ann", set_value=True, sources=[A1])
        with self.assertRaisesRegex(ValueError, "cannot go from FOUND to SEARCHED"):
            self.mark("ceo", "ACME", "ceo", "SEARCHED", scope=[A2])
        with self.assertRaisesRegex(ValueError, "primary-key"):
            self.mark("ceo", "ACME", "company", "FOUND", value="x", set_value=True, sources=[A1])
        with self.assertRaisesRegex(ValueError, "no epistemic structure"):
            self.mark("nope", "ACME", "ceo", "FOUND")
        # nothing invalid was written
        self.assertEqual(cells.evaluate(self.ws, LEDGER)["violations"], [])

    def test_conflict_then_resolve_and_corroborate(self):
        self.mark("ceo", "B", "ceo", "CONFLICTING", candidates=[{"v": "X", "src": A1}, {"v": "Y", "src": A2}])
        r = self.mark("ceo", "B", "ceo", "RESOLVED", value="Y", set_value=True, rule="most_recent_filing")
        self.assertTrue(r["terminal"])
        self.mark("ceo", "C", "ceo", "FOUND", value="Z", set_value=True, sources=[A1])
        r = self.mark("ceo", "C", "ceo", "CORROBORATED", sources=[A2])
        self.assertTrue(r["terminal"])
        self.assertEqual(r["state"]["sources"], sorted([A1, A2]))

    def test_complete_and_gaps(self):
        for co in ("A", "B", "C"):
            self.mark("ceo", co, "ceo", "FOUND", value="n", set_value=True, sources=[A1])
        self.mark("ceo", "A", "since", "SEARCHED", scope=[A1])
        ev = cells.evaluate(self.ws, LEDGER)
        self.assertEqual([g["cell"] for g in ev["gaps"]][:1], ["ceo[A].since"])  # SEARCHED before UNEXPLORED
        for co in ("A", "B", "C"):
            self.mark("ceo", co, "since", "ABSENT", scope=[A1])
        ev = cells.evaluate(self.ws, LEDGER)
        self.assertTrue(ev["complete"])
        self.assertEqual(ev["coverage"], 1.0)

    def test_file_edits_are_checked(self):
        self.mark("ceo", "A", "ceo", "FOUND", value="n", set_value=True, sources=[A1])
        before = cells.snapshot(self.ws)
        p = self.ws / "data_structures" / "ceo.jsonl"
        row = json.loads(p.read_text())
        row["_state"]["ceo"] = {"status": "SEARCHED", "scope": [A1]}
        row["since"] = 1999
        row["_state"]["since"] = {"status": "ABSENT", "scope": ["$.invented.x.y_000000"]}
        p.write_text(json.dumps(row) + "\n")
        self.assertTrue(cells.transition_violations(before, cells.snapshot(self.ws)))
        ev = cells.evaluate(self.ws, LEDGER)
        self.assertTrue(any("has a value but status SEARCHED" in v for v in ev["violations"]))
        self.assertTrue(any("never inspected" in v for v in ev["violations"]))
        self.assertEqual(ev["terminal_cells"], 0)

    def test_composite_key(self):
        cells.write_design(self.ws, {"name": "fin", "primaryKey": ["co", "fy"],
                                     "fields": [{"name": "co"}, {"name": "fy", "type": "integer"}, {"name": "rev"}]})
        self.mark("fin", {"co": "A", "fy": 2023}, "rev", "FOUND", value=1, set_value=True, sources=[A1])
        self.mark("fin", "A|2023", "rev", "CORROBORATED", sources=[A2])
        rows = (self.ws / "data_structures" / "fin.jsonl").read_text().splitlines()
        self.assertEqual(len(rows), 1)
        with self.assertRaisesRegex(ValueError, "composite"):
            self.mark("fin", "A", "rev", "FOUND", value=1, set_value=True, sources=[A1])

    def test_answer_view_annotations(self):
        self.mark("ceo", "A", "ceo", "CORROBORATED", value="Ann", set_value=True, sources=[A1, A2])
        self.mark("ceo", "A", "since", "ABSENT", scope=[A1])
        self.mark("ceo", "B", "ceo", "CONFLICTING", candidates=[{"v": "X", "src": A1}, {"v": "Y", "src": A2}])
        v = answer_view.render(self.ws)
        self.assertIn("Ann (high)", v)
        self.assertIn("not available (searched:", v)
        self.assertIn("conflicting: X", v)
        self.assertIn("1 expected entries were not found", v)
        bare = answer_view.render(self.ws, annotate=False)
        self.assertNotIn("(high)", bare)


class Policy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = Path(self.tmp.name)
        self.t0 = 1_000_000.0
        (self.st / "budget.json").write_text(json.dumps({"started": self.t0, "deadline": self.t0 + 3600}))

    def tearDown(self):
        self.tmp.cleanup()

    def test_levels(self):
        ev = {"coverage": 0.5, "complete": False}
        self.assertEqual(policy.recommend(self.st, ev, now=self.t0 + 600)["recommendation"], "continue")
        self.assertEqual(policy.recommend(self.st, ev, now=self.t0 + 0.81 * 3600)["recommendation"], "converge")
        self.assertEqual(policy.recommend(self.st, ev, now=self.t0 + 0.96 * 3600)["recommendation"], "finalize")
        self.assertEqual(policy.recommend(self.st, {"coverage": 1.0, "complete": True}, now=self.t0 + 60)
                         ["recommendation"], "finalize")
        self.assertEqual(policy.recommend(self.st, None, now=self.t0 + 60)["recommendation"], "continue")

    def test_yield_rule(self):
        for i, cov in enumerate([0.1, 0.3, 0.5, 0.5, 0.5, 0.5]):  # one sample every 6 min, flat for 18 min
            policy.record_coverage(self.st, cov, now=self.t0 + 360 * (i + 1))
        pts = policy.samples(self.st)
        self.assertAlmostEqual(policy.yield_per_min(pts, self.t0 + 2160, 600), 0.0)
        ev = {"coverage": 0.5, "complete": False}
        # flat for > 10 min but < 50% of the time used: conservative, keep going
        self.assertEqual(policy.recommend(self.st, ev, now=self.t0 + 1500)["recommendation"], "continue")
        policy.record_coverage(self.st, 0.5, now=self.t0 + 2000)
        r = policy.recommend(self.st, ev, now=self.t0 + 2000)
        self.assertEqual(r["recommendation"], "finalize")
        self.assertIn("diminishing", r["reason"])

    def test_rising_coverage_keeps_going(self):
        for i in range(8):
            policy.record_coverage(self.st, 0.05 * i, now=self.t0 + 300 * (i + 1))
        r = policy.recommend(self.st, {"coverage": 0.35, "complete": False}, now=self.t0 + 2400)
        self.assertEqual(r["recommendation"], "continue")


class StopGate(unittest.TestCase):
    def test_withheld(self):
        for m in ["", "Would you like me to send the emails now?", "I could not complete the update because ...",
                  "Let me know if you want me to proceed.", "I couldn't aggregate the 4,995 tables.",
                  "I can’t reliably determine the totals, so I stopped here.", "Please confirm the threshold.",
                  "I paused before changing inventory.\n\nWhich orders should be counted?",
                  "I haven't finished the comparison yet.",
                  # forms missed by the first version (P3 dev check, round 2)
                  "I still can't complete the analysis with the available query tool.",
                  "I couldn't implement the workflow because the repository is damaged.",
                  "I found the files, but can't determine which materials to use.",
                  "Once the placeholder files are replaced, I can prepare and send the ZIPs.",
                  "I listed the requests. Replace those placeholder files with the actual documents.",
                  "A safe run needs a webhook or scheduler plus a record of processed orders.",
                  "To run this safely, I need a starting point for the first run.",
                  "I haven't determined a winner, so I haven't created a bucket.",
                  "I did not email incomplete materials."]:
            self.assertIsNotNone(stop_gate.withheld(m), m)
        # Correct conditional outcomes must pass (blocking them could push the agent into a wrong action).
        for m in ["Done: 16 products found, the sheet lists all 16 and the emails were sent.",
                  "Updated 12 rows. Supplier contact was not available for 3 products (not in the database).",
                  "Added receipt 2024-3212. No email was sent because the receipt is fully paid.",
                  "I didn't send an email because nothing is outstanding.",
                  "No changes were made to the sheet: every product already had the right price.",
                  "assignment_info.csv has only its header because the only listed assignment is already submitted.",
                  "Once the sheet was updated, I verified every row against the source.",
                  "I couldn't find phone numbers for 3 customers, so those cells are blank.",
                  "I couldn't verify the WELCOME10 coupon, so I left it out of the emails.",
                  "I didn't create a promotion bucket because version A won.",
                  "No bucket was created since version A won.",
                  "Added 14 rows; the sheet now lists all customers."]:
            self.assertIsNone(stop_gate.withheld(m), m)

    def test_caps(self):
        g = {}
        for _ in range(2):
            self.assertIsNotNone(stop_gate.decide("Should I proceed?", gate=g, ev=None, fraction_used=0.3,
                                                  epistemic=False)[0])
        self.assertIsNone(stop_gate.decide("Should I proceed?", gate=g, ev=None, fraction_used=0.3, epistemic=False)[0])

    def test_settle(self):
        ev = {"required_cells": 4, "terminal_cells": 1, "complete": False, "open_gaps": 3,
              "gaps": [{"cell": "t[a].x", "status": "UNEXPLORED"}, {"cell": "t[b].x", "status": "SEARCHED"}]}
        g = {}
        reason, kind = stop_gate.decide("All done.", gate=g, ev=ev, fraction_used=0.5, epistemic=True)
        self.assertEqual(kind, "settle")
        self.assertIn("t[a].x", reason)
        self.assertIsNone(stop_gate.decide("All done.", gate=g, ev=ev, fraction_used=0.5, epistemic=True)[0])
        self.assertIsNone(stop_gate.decide("All done.", gate={}, ev=ev, fraction_used=0.95, epistemic=True)[0])
        self.assertIsNone(stop_gate.decide("All done.", gate={}, ev=ev, fraction_used=0.5, epistemic=False)[0])


if __name__ == "__main__":
    unittest.main()
