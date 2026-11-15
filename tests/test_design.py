"""C1's automatic structure design at run start (compass/epistemic/design.py), without a model:
the model call is replaced by a stub that returns a fixed design."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from compass import llm  # noqa: E402
from compass.epistemic import cells, design  # noqa: E402
from compass.epistemic.ledger import Ledger  # noqa: E402
from compass.finalize import stop_gate  # noqa: E402
from compass.store.store import Store  # noqa: E402

REPLY = {
    "requirements": [
        {"id": "R1", "description": "Write per-team back-to-back counts to nhl_b2b_analysis.csv with headers "
                                    "Team,HA,AH,HH,AA,Total", "evidence": "file:nhl_b2b_analysis.csv"},
        {"id": "R2", "description": "Create the Google spreadsheet nhl_b2b_analysis with the same table",
         "evidence": "the create-spreadsheet call"},
        {"id": "R1", "description": "duplicate id gets renumbered", "evidence": ""},
        {"id": "R9", "description": "  ", "evidence": "dropped: no description"}],
    "item_tables": [
        {"name": "Big Table", "primaryKey": ["team"], "outcome": "counted", "expected_rows": 9000},
        {"name": "professors", "primaryKey": ["email"], "description": "material requests",
         "outcome": "materials sent, or not needed", "info_fields": ["materials", "email", "a", "b", "c"],
         "expected_rows": 5},
        {"name": "nokey", "primaryKey": [], "outcome": "x"},
        {"name": "scenarios", "primaryKey": ["scenario"], "description": "the ab_Scenario_* tables",
         "outcome": "rate written to record.csv"}],
    "notes": ""}


def stub(reply=REPLY, raise_=None):
    calls = []

    def complete(base_url, **kw):
        calls.append(kw)
        if raise_:
            raise raise_
        return {"json": reply, "usage": {"input_tokens": 900, "output_tokens": 120}, "latency_s": 1.5}
    complete.calls = calls
    return complete


class Normalize(unittest.TestCase):
    def test_cleaning(self):
        d, dropped = design.normalize(REPLY)
        self.assertEqual([r["id"] for r in d["requirements"]], ["R1", "R2", "R3"])
        self.assertEqual([t["name"] for t in d["item_tables"]], ["professors", "scenarios"])
        self.assertTrue(all(t["coverage"] for t in d["item_tables"]))
        self.assertTrue(any("9000 expected rows" in x for x in dropped))
        self.assertTrue(any("primaryKey" in x for x in dropped))
        prof = d["item_tables"][0]
        self.assertEqual([f["name"] for f in prof["fields"]], ["email", "materials", "a", "b", "outcome"])
        self.assertEqual([f["name"] for f in prof["fields"] if f.get("required")], ["outcome"])
        self.assertTrue(any("no description" in x for x in dropped))

    def test_garbage_is_empty_design(self):
        d, _ = design.normalize({"requirements": "nope", "item_tables": [3, None]})
        self.assertEqual(d["requirements"], [])
        self.assertEqual(design.instructions(d), "")


class RunAndCells(unittest.TestCase):
    def test_design_creates_checkable_requirements(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, ws = Path(tmp) / "compass", Path(tmp) / "workspace"
            state.mkdir()
            ws.mkdir()
            (ws / "schedule.csv").write_text("a,b\n")
            f = stub()
            rec = design.run(state, ws, base_url="http://x", model="m", task="Count back-to-backs.",
                             servers=["google_sheet", "filesystem"], complete=f)
            self.assertTrue(rec["ok"])
            self.assertEqual(rec["written"], ["requirements", "professors", "scenarios"])
            sent = f.calls[0]
            self.assertIn("schedule.csv", sent["user"])
            self.assertIn("google_sheet", sent["user"])
            self.assertEqual(sent["purpose"], "design")
            self.assertTrue((state / "design.json").exists())
            self.assertIn("requirements.jsonl", json.loads((state / "objectives.json").read_text())[0]["objective"])
            text = rec["instructions"]
            self.assertIn("- R2: Create the Google spreadsheet nhl_b2b_analysis", text)
            self.assertIn("professors.jsonl", text)
            store = Store(state)
            ev = cells.evaluate(ws, Ledger.from_store(store, ws))
            # 3 requirement results + 5 expected professors x 1 outcome + 1 for the unlisted scenarios
            self.assertEqual(ev["required_cells"], 3 + 5 + 1)
            self.assertIn("scenarios[<set not listed yet>]", {x["cell"] for x in ev["gaps"]})
            self.assertIn("design: {name: \"scenarios\", expected_rows: N, size_source:", text)
            # Once listed (size recorded), the unlisted gap becomes one open cell per missing item.
            cells.write_design(ws, {"name": "scenarios", "expected_rows": 4})
            ev2 = cells.evaluate(ws, Ledger.from_store(store, ws))
            # ... plus one open cell until the size is backed by a source (the task-stated 5 needs none)
            self.assertEqual(ev2["required_cells"], 3 + 5 + 4 + 1)
            self.assertIn("scenarios[<size not verified>]", {x["cell"] for x in ev2["gaps"]})
            self.assertNotIn("professors[<size not verified>]", {x["cell"] for x in ev2["gaps"]})
            self.assertIn("scenarios[<4 entries not found yet>]", {x["cell"] for x in ev2["gaps"]})
            self.assertEqual(ev["terminal_cells"], 0)
            g = {x["cell"]: x for x in ev["gaps"]}
            self.assertIn("nhl_b2b_analysis.csv", g["requirements[R1].result"]["label"])
            # A requirement is settled only with evidence that exists.
            with self.assertRaises(ValueError):
                cells.mark(ws, "requirements", "R1", "result", "FOUND", value="written", set_value=True,
                           sources=["file:nhl_b2b_analysis.csv"], ledger=Ledger.from_store(store, ws))
            (ws / "nhl_b2b_analysis.csv").write_text("Team,HA,AH,HH,AA,Total\n")
            cells.mark(ws, "requirements", "R1", "result", "FOUND", value="32 teams written", set_value=True,
                       sources=["file:nhl_b2b_analysis.csv"], ledger=Ledger.from_store(store, ws))
            ev = cells.evaluate(ws, Ledger.from_store(store, ws))
            self.assertEqual(ev["terminal_cells"], 1)
            # The settle gate names the open requirement by its text.
            block, kind = stop_gate.decide("Done: wrote the CSV.", gate={}, ev=ev, fraction_used=0.1, epistemic=True)
            self.assertEqual(kind, "settle")
            self.assertIn("Create the Google spreadsheet nhl_b2b_analysis", block)
            self.assertIn("should not be done", block)

    def test_failed_call_leaves_run_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, ws = Path(tmp) / "compass", Path(tmp) / "workspace"
            state.mkdir()
            ws.mkdir()
            rec = design.run(state, ws, base_url="http://x", model="m", task="t", servers=[],
                             complete=stub(raise_=TimeoutError("slow")))
            self.assertFalse(rec["ok"])
            self.assertEqual(rec["instructions"], "")
            self.assertFalse((ws / "data_structures").exists())


class BulkWrite(unittest.TestCase):
    def test_entries_written_directly_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, ws = Path(tmp) / "compass", Path(tmp) / "workspace"
            state.mkdir()
            ws.mkdir()
            store = Store(state)
            design.write(ws, design.normalize(REPLY)[0])
            (ws / "listing.json").write_text(json.dumps(["s1", "s2"]))
            cells.write_design(ws, {"name": "scenarios", "expected_rows": 2, "size_source": "file:listing.json"})
            (ws / "record.csv").write_text("scenario,rate\n")
            lines = [{"scenario": "s1", "outcome": "written", "_state": {"outcome": {"status": "FOUND", "sources": ["file:record.csv"]}}},
                     {"scenario": "s2", "outcome": "written", "_state": {"outcome": {"status": "FOUND", "sources": ["file:nope.csv"]}}}]
            (ws / "data_structures" / "scenarios.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
            ev = cells.evaluate(ws, Ledger.from_store(store, ws))
            per = {s["structure"]: s for s in ev["structures"]}
            self.assertEqual(per["scenarios"]["coverage"], 0.5)
            self.assertTrue(any("scenarios[s2].outcome" in v and "never inspected" in v for v in ev["violations"]))


class SizeCheck(unittest.TestCase):
    """A coverage table's size must come from the listing of the whole set (dev round 5: a run
    listed 1,755 of 1,995 tables although the listing said "Total rows: 1995")."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state, self.ws = Path(self.tmp.name) / "compass", Path(self.tmp.name) / "workspace"
        self.state.mkdir()
        self.ws.mkdir()
        self.store = Store(self.state)
        put = self.store.put_tool_result
        self.tables = put("google_cloud", "bigquery_run_query", {"query": "SELECT table_name FROM t"},
                          {"text": "Query executed successfully\nTotal rows: 1995\nExecution time: 5ms\n\nResults (showing 100 rows):"})["address"]
        self.courses = put("canvas", "canvas_list_courses", {"include_ended": True}, [{"id": i} for i in range(70)])["address"]
        self.part1 = put("canvas", "canvas_list_quizzes", {"course_id": 1}, [{"id": 1}, {"id": 2}])["address"]
        self.part2 = put("canvas", "canvas_list_quizzes", {"course_id": 2}, [{"id": 3}])["address"]

    def tearDown(self):
        self.tmp.cleanup()

    def problem(self, expected, **src):
        desc = {f"ctx:{k}": v for k, v in src.items()}
        return cells.size_problem(desc, expected, Ledger.from_store(self.store, self.ws))

    def test_quoted_count(self):
        self.assertIsNone(self.problem(1995, size_source=self.tables, size_quote="Total rows: 1995"))
        p = self.problem(1755, size_source=self.tables, size_quote="Total rows: 1995")
        self.assertIn("1995", p)
        self.assertIn("not supported", p)
        self.assertIn("does not appear", self.problem(1755, size_source=self.tables, size_quote="Total rows: 1755"))
        self.assertIn("no count found", self.problem(1995, size_source=self.tables))

    def test_listing_length_and_parts(self):
        self.assertIsNone(self.problem(70, size_source=self.courses))
        self.assertIn("it lists or states: 70", self.problem(6, size_source=self.courses))
        self.assertIsNone(self.problem(3, size_source=[self.part1, self.part2]))

    def test_missing_or_unknown_source(self):
        self.assertIn("size not verified", self.problem(10))
        self.assertIn("not a stored result", self.problem(10, size_source="$.nope.tool.x_abcdef"))
        self.assertIsNone(self.problem(10, size_source="task"))

    def test_gap_until_fixed(self):
        design.write(self.ws, design.normalize({"requirements": [], "coverage_tables": [
            {"name": "scenarios", "primaryKey": ["scenario"], "outcome": "rate written"}]})[0])
        cells.write_design(self.ws, {"name": "scenarios", "expected_rows": 1755, "size_source": self.tables,
                                     "size_quote": "Total rows: 1995"})
        ev = cells.evaluate(self.ws, Ledger.from_store(self.store, self.ws))
        g = {x["cell"]: x for x in ev["gaps"]}
        self.assertIn("1995", g["scenarios[<size not verified>]"]["label"])
        block, kind = stop_gate.decide("Done.", gate={}, ev=ev, fraction_used=0.2, epistemic=True)
        self.assertEqual(kind, "settle")
        self.assertIn("not supported by size_source", block)
        cells.write_design(self.ws, {"name": "scenarios", "expected_rows": 1995})
        ev = cells.evaluate(self.ws, Ledger.from_store(self.store, self.ws))
        self.assertNotIn("scenarios[<size not verified>]", {x["cell"] for x in ev["gaps"]})
        self.assertIn("scenarios[<1995 entries not found yet>]", {x["cell"] for x in ev["gaps"]})


class CompactionDigest(unittest.TestCase):
    def test_lists_open_requirements(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            state, ws = run / "compass", run / "workspace"
            state.mkdir()
            ws.mkdir()
            Store(state)
            (state / "config.json").write_text(json.dumps({"context_window": 48000, "ablate": []}))
            design.write(ws, design.normalize(REPLY)[0])
            p = subprocess.run([sys.executable, str(ROOT / "compass/hooks/session_start.py"), "--state", str(state)],
                               input=json.dumps({"source": "compact", "cwd": str(ws)}), capture_output=True,
                               text=True, check=True)
            text = json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Settled: 0 of 9 required cells", text)
            self.assertIn("requirements[R2].result (Create the Google spreadsheet", text)


class SSE(unittest.TestCase):
    def test_parse(self):
        raw = ('event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"{\\"a\\""}\n\n'
               'event: response.output_text.done\ndata: {"type":"response.output_text.done","text":"{\\"a\\": 1}"}\n\n'
               'event: response.completed\ndata: {"type":"response.completed","response":{"usage":{"input_tokens":5}}}\n\n')
        text, usage = llm.parse_sse(raw)
        self.assertEqual(json.loads(text), {"a": 1})
        self.assertEqual(usage, {"input_tokens": 5})


if __name__ == "__main__":
    unittest.main()
