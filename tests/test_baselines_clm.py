"""codex+CLM's request loop (bench/baselines/clm.py) on synthetic Codex requests. No network."""
import json
import tempfile
import unittest
from pathlib import Path

from bench.baselines import clm, items as I
from bench.baselines.proxy import SYNTHETIC


def msg(role, text, mid):
    kind = "output_text" if role == "assistant" else "input_text"
    return {"type": "message", "id": mid, "role": role, "content": [{"type": kind, "text": text}]}


def call(cid, cmd):
    return {"type": "function_call", "id": f"fc_{cid}", "call_id": cid, "name": "shell_command",
            "arguments": json.dumps({"command": cmd})}


def out(cid, text):
    return {"type": "function_call_output", "id": f"fco_{cid}", "call_id": cid, "output": text}


PREFIX = [{"type": "additional_tools", "id": "at_1", "role": "developer", "tools": []},
          msg("developer", "You are Codex.", "m0"),
          msg("user", "<environment_context>cwd</environment_context>", "m1"),
          msg("user", "Find the answer.", "m2")]


class ClmLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mgr = clm.ClmManager(Path(self.tmp.name) / "ctx", budget_tokens=48000, require_tiktoken=False)
        self.hist = list(PREFIX)

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, *new):
        self.hist.extend(new)
        return self.mgr.transform({"model": "m", "input": list(self.hist)}, {"n": len(self.hist)})

    def test_prefix_pinned_and_round_appended(self):
        r = self.send()
        self.assertEqual(r["input"], PREFIX)
        self.assertEqual(Path(self.mgr.ctx_file).read_text(), "")
        r = self.send({"type": "reasoning", "id": "rs1", "summary": [], "encrypted_content": "x"},
                      msg("assistant", "Looking.", "a1"), call("c1", "ls"), out("c1", "Exit code: 0\nOutput:\nfile.txt"))
        types = [it["type"] for it in r["input"]]
        self.assertNotIn("reasoning", types)          # not part of CLM's context
        self.assertEqual(r["input"][:4], PREFIX)
        last = r["input"][-1]
        self.assertEqual(last["type"], "function_call_output")
        self.assertIn("file.txt", last["output"])
        self.assertRegex(last["output"], r"\[context: ~\d+/45952 tokens\]")
        mirror = Path(self.mgr.ctx_file).read_text()
        self.assertIn("[[CTX_TURN 1 role=assistant]]", mirror)
        self.assertIn("[[CTX_TURN 2 role=tool]]", mirror)

    def test_accepted_edit_becomes_context(self):
        self.send()
        self.send(msg("assistant", "Reading.", "a1"), call("c1", "cat big"), out("c1", "X" * 4000))
        p = Path(self.mgr.ctx_file)
        s = p.read_text()
        s = s.replace("X" * 4000, "[big file: 4000 X characters, nothing useful]")
        p.write_text(s)
        r = self.send(msg("assistant", "Compacting.", "a2"), call("c2", f"python3 edit {self.mgr.ctx_file}"),
                      out("c2", "Exit code: 0\nOutput:\n"))
        texts = json.dumps(r["input"])
        self.assertNotIn("X" * 4000, texts)
        self.assertIn("nothing useful", texts)
        self.assertIn("edit applied", r["input"][-1]["output"])
        self.assertEqual(self.mgr.env.n_ctx_syncs, 1)
        # Every call still has its output (the edited turns became plain messages).
        self.assertEqual(I.sanitize_pairs(r["input"]), r["input"])

    def test_untouched_mirror_command_gets_no_change_note(self):
        self.send()
        r = self.send(msg("assistant", "x", "a1"), call("c1", f"sed -i s/zzz/y/ {self.mgr.ctx_file}"),
                      out("c1", "Exit code: 0\nOutput:\n"))
        self.assertIn("NO change", r["input"][-1]["output"])

    def test_nudge_at_quarter_budget(self):
        self.send()
        self.send(msg("assistant", "x", "a1"), call("c1", "cat"), out("c1", "y" * 30000))
        r = self.send(msg("assistant", "x", "a2"), call("c2", "cat"), out("c2", "y" * 30000))
        self.assertIn("CONTEXT BUDGET NUDGE", json.dumps(r["input"][-1]))
        self.assertGreaterEqual(self.mgr.budget.n_nudges, 1)

    def test_overflow_rolls_back_then_stops(self):
        self.send()
        for k in range(1, 6):
            r = self.send(msg("assistant", "x", f"a{k}"), call(f"c{k}", "cat"), out(f"c{k}", "z" * 39000))
        self.assertGreaterEqual(self.mgr.budget.n_retry_on_limit, 1)
        self.assertIn("ROLLED BACK", json.dumps(r["input"]))
        self.mgr.budget.max_num_retry_on_limit = self.mgr.budget.n_retry_on_limit   # retries used up
        for k in range(6, 12):
            r = self.send(msg("assistant", "x", f"a{k}"), call(f"c{k}", "cat"), out(f"c{k}", "z" * 39000))
            if SYNTHETIC in r:
                break
        self.assertIn(SYNTHETIC, r)
        self.assertTrue(self.mgr.stopped)

    def test_calibration_from_provider_usage(self):
        self.send()
        n = len(self.hist)
        before = self.mgr.budget.tok_ratio
        raw = self.mgr.c.tk.count_tokens(self.mgr.msgs)[0]
        self.mgr.on_response(n, None, 200, {"input_tokens": int(raw * 1.3) + 1})
        self.assertNotEqual(before, self.mgr.budget.tok_ratio)

    def test_resent_history_is_not_duplicated(self):
        self.send()
        self.send(msg("assistant", "x", "a1"), call("c1", "ls"), out("c1", "ok"))
        n_msgs = len(self.mgr.msgs)
        # A resumed Codex process re-sends the same history, then "continue".
        r = self.mgr.transform({"model": "m", "input": list(self.hist) + [msg("user", "continue", "u9")]}, {"n": 99})
        self.assertEqual(len(self.mgr.msgs), n_msgs + 1)
        self.assertEqual(r["input"][-1]["content"][0]["text"], "continue")

    def test_instructions_point_at_the_run_file(self):
        t = clm.clm_instructions("/tmp/clm-run/LIVE_CTX_MAIN.txt", "45952 tokens")
        self.assertTrue(t.startswith("## Managing your context"))
        self.assertIn("/tmp/clm-run/LIVE_CTX_MAIN.txt", t)
        self.assertNotIn("/tmp/.live_ctx", t)
        self.assertNotIn("{{", t)


if __name__ == "__main__":
    unittest.main()
