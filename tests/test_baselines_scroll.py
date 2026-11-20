"""codex+scroll's request loop (bench/baselines/scroll.py): the release ScrollContextManager driven by
synthetic Codex requests. No network: the continuation-summary call is replaced by a stub."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

HAVE_TIKTOKEN = importlib.util.find_spec("tiktoken") is not None


def msg(role, text, mid):
    kind = "output_text" if role == "assistant" else "input_text"
    return {"type": "message", "id": mid, "role": role, "content": [{"type": kind, "text": text}]}


def reasoning(rid):
    return {"type": "reasoning", "id": rid, "summary": [], "encrypted_content": "enc-" + rid}


def call(cid, code):
    return {"type": "function_call", "id": f"fc_{cid}", "call_id": cid, "namespace": "mcp__scroll",
            "name": "repl_exec", "arguments": json.dumps({"code": code})}


def out(cid, text):
    return {"type": "function_call_output", "id": f"fco_{cid}", "call_id": cid, "output": text}


PREFIX = [{"type": "additional_tools", "id": "at_1", "role": "developer", "tools": []},
          msg("developer", "You are Codex.", "m0"),
          msg("user", "<environment_context>cwd</environment_context>", "m1"),
          msg("user", "Find the answer.", "m2")]

SUMMARY = """## Active Task
Find the answer
Status: in_progress

## Current State
- read several large outputs

## Constraints
(none)

## Decisions
(none)

## Open Work
- keep reading
"""


@unittest.skipUnless(HAVE_TIKTOKEN, "needs third_party/baselines_venv (tiktoken)")
class ScrollLoop(unittest.TestCase):
    def setUp(self):
        from bench.baselines import scroll
        self.scroll = scroll
        self.tmp = tempfile.TemporaryDirectory()
        self.m = scroll.ScrollManager(Path(self.tmp.name) / "scroll", session_id="s1", base_url_fn=lambda: "",
                                      model="m")
        self.m.summarize = lambda system, user: SUMMARY
        self.hist = list(PREFIX)

    def tearDown(self):
        self.m.history.close()
        self.tmp.cleanup()

    def send(self, *new):
        self.hist.extend(new)
        return self.m.transform({"model": "m", "input": list(self.hist)}, {"n": len(self.hist)})

    def round(self, k, text_len, say=0):
        return (reasoning(f"rs{k}"), msg("assistant", f"step {k} " + "note " * say, f"a{k}"),
                call(f"c{k}", f"x{k} = read()"),
                out(f"c{k}", f"result {k}: " + ("word " * text_len)))

    def test_rounds_are_kept_verbatim_below_the_trigger(self):
        self.assertEqual(self.send()["input"], PREFIX)
        r = self.send(*self.round(1, 50))
        self.assertEqual(r["input"], self.hist)          # reasoning kept, nothing changed
        rows = self.m.stats()["history_rows"]
        self.assertGreaterEqual(rows, 2)                 # model_turn row + tool_result row

    def test_pressure_folds_then_evicts_into_the_index(self):
        self.send()
        for k in range(1, 12):
            r = self.send(*self.round(k, 4000))          # ~4K tokens per result
        texts = json.dumps(r["input"])
        st = self.m.stats()
        self.assertGreater(st.get("folded", 0) + st.get("evicted", 0), 0)
        self.assertIn("[scroll folded]", texts) if st.get("folded") else None
        if st.get("evictions"):
            self.assertIn("[context compressed]", texts)
            self.assertIn("## Active Task", texts)
        # The prefix is pinned and every call keeps its output.
        self.assertEqual(r["input"][:4], PREFIX)
        from bench.baselines import items as I
        self.assertEqual(I.sanitize_pairs(r["input"]), r["input"])
        # The newest round is always live and verbatim.
        self.assertEqual(r["input"][-1], self.hist[-1])

    def test_eviction_keeps_under_trigger(self):
        self.send()
        for k in range(1, 40):
            self.send(*self.round(k, 300, say=1500))   # long notes: folding cannot help, so evict
        st = self.m.stats()
        self.assertGreaterEqual(st["evictions"], 1)
        self.assertLessEqual(st["final_tokens"], self.scroll.CONTEXT_SIZE * self.scroll.TRIGGER_RATIO + 2000)

    def test_calibration_offset(self):
        self.send()
        n = len(self.hist)
        local, _ = self.m.sent[n]
        self.m.on_response(n, None, 200, {"input_tokens": local + 9000})
        self.assertEqual(self.m.delta, 9000)

    def test_continue_is_a_continuation_not_a_turn(self):
        self.send()
        self.send(*self.round(1, 10))
        self.send(msg("user", "continue", "u9"))
        last = self.m.agent.state.context[-1]
        self.assertEqual(last.metadata.get("qwenpaw_tag"), "auto_continue")
        self.assertEqual(self.m.mgr._active_turn_tail(self.m.agent), [])   # each round is a finished turn

    def test_instructions(self):
        t = self.scroll.scroll_instructions()
        self.assertTrue(t.startswith("### Tools"))
        self.assertIn("RETRIEVAL HEADLINE", t)
        self.assertIn("## CodeAct execution rules", t)
        self.assertNotIn("{project_dir}", t)


if __name__ == "__main__":
    unittest.main()
