"""Request eviction (compass/runner/evict.py and its wiring in the layer), without a model."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from compass.runner import evict, standing  # noqa: E402
from compass.runner.layer import CompassLayer  # noqa: E402
from compass.store.store import Store  # noqa: E402

NOTE = ("Execution environment: The project is in /app in a persistent Linux container. Use the terminal MCP "
        "bash tool for all project file reads, edits, builds and tests. Your local workspace is separate.")
P = ["# Build the first cut\n\n" + "spec one " * 400 + "\n\n" + NOTE,
     "# Add a SQLite source\n\n" + "spec two " * 400,
     "# Add a join stage\n\n" + "spec three " * 400]


def user(text):
    return {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}


def request(*texts):
    return {"model": "m", "input": [
        {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "system"}]},
        *[user(t) for t in texts],
        {"type": "function_call_output", "call_id": "c1", "output": "ok"}]}


class Evict(unittest.TestCase):
    def test_single_request_is_unchanged(self):
        self.assertEqual(evict.evict(request(P[0]), P[:1]), (None, []))
        self.assertEqual(evict.evict(request(P[0]), P), (None, []))   # first turn of a multi-turn run

    def test_earlier_requests_become_pointers(self):
        req = request(P[0], P[1], "<environment_context>\n  <cwd>/w</cwd>", P[2],
                      "Another language model started to solve this problem and produced a summary")
        new, old = evict.evict(req, P)
        self.assertEqual(old, [0, 1])
        texts = [evict.message_text(it) for it in new["input"]]
        self.assertIn("$.requests.r1", texts[1])
        self.assertIn("Build the first cut", texts[1])
        self.assertIn("$.requests.r2", texts[2])
        self.assertEqual(texts[3:6], [evict.message_text(it) for it in req["input"][3:6]])   # env, current, summary
        self.assertEqual(new["input"][0], req["input"][0])
        self.assertEqual(new["input"][-1], req["input"][-1])
        self.assertLess(len(json.dumps(new)), len(json.dumps(req)) // 2)
        self.assertEqual(evict.message_text(req["input"][1]), P[0])   # the input request is not modified

    def test_deterministic_for_the_prompt_cache(self):
        a, _ = evict.evict(request(P[0], P[1]), P)
        b, _ = evict.evict(request(P[0], P[1], P[2]), P)
        self.assertEqual(a["input"][1], b["input"][1])   # request 1's pointer is the same in later turns

    def test_shortened_message_is_still_recognized(self):
        cut = P[0][:900] + "\n…1200 tokens truncated…\n"
        new, old = evict.evict(request(cut, P[1]), P)
        self.assertEqual(old, [0])
        self.assertIn("$.requests.r1", evict.message_text(new["input"][1]))

    def test_other_user_messages_are_kept(self):
        note = "continue"
        new, old = evict.evict(request(P[0], note, P[1]), P)
        self.assertEqual(old, [0])
        self.assertEqual(evict.message_text(new["input"][2]), note)


class Wiring(unittest.TestCase):
    def test_layer_stores_text_before_dropping_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            layer = CompassLayer(mode="full", login=Path(tmp) / "auth.json", task=P[0], enable={"evict"}, prompts=P)
            layer.state_dir = Path(tmp)
            self.assertIsNone(layer._transform(request(P[0]), {}))
            self.assertFalse((Path(tmp) / "store.sqlite").exists())      # a later request is not stored early
            new = layer._transform(request(P[0], P[1]), {})
            self.assertIn("$.requests.r1", evict.message_text(new["input"][1]))
            store = Store(Path(tmp))
            self.assertEqual(store.ref("$.requests.r1", "text"), P[0])
            with self.assertRaises(KeyError):
                store.ref("$.requests.r2")                               # the current request stays in the window
            self.assertEqual(layer.record()["evict"], {"requests_rewritten": 1, "requests_evicted": [1]})

    def test_off_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            layer = CompassLayer(mode="full", login=Path(tmp) / "auth.json", task=P[0], prompts=P)
            layer.state_dir = Path(tmp)
            self.assertIsNone(layer._transform(request(P[0], P[1]), {}))
            self.assertIsNone(layer.record()["evict"])


def fake_model(reply=None, fail=0):
    """Stands in for compass.llm.complete; `reply(text) -> list of quotes`."""
    calls = []

    def complete(base_url, *, user, **kw):
        calls.append(user)
        if len(calls) <= fail:
            raise TimeoutError("no reply")
        return {"json": {"standing": (reply or (lambda t: [NOTE] if NOTE in t else []))(user)},
                "usage": {"input_tokens": 10, "output_tokens": 5}, "latency_s": 0.1}
    complete.calls = calls
    return complete


class Rules(unittest.TestCase):
    def test_only_text_of_the_request_is_kept(self):
        text = P[0]
        reworded = NOTE.replace("Use the terminal MCP bash tool", "Use the terminal MCP  bash\ntool").replace(
            "is separate", "is separated")
        kept, notes = standing.verify([reworded, "Never push to the main branch.", NOTE[:60]], text)
        self.assertEqual(kept, [standing._norm(NOTE)])          # the request's own wording, once
        self.assertTrue(any("not in the request" in n for n in notes))

    def test_size_limits(self):
        text = " ".join(f"Rule number {i} applies to all work in this project." for i in range(20))
        kept, _ = standing.verify([f"Rule number {i} applies to all work in this project." for i in range(20)], text)
        self.assertEqual(len(kept), standing.MAX_RULES)

    def test_pointer_keeps_the_rules(self):
        new, old = evict.evict(request(P[0], P[1]), P, {0: [NOTE]})
        text = evict.message_text(new["input"][1])
        self.assertIn(NOTE, text)
        self.assertIn("$.requests.r1", text)
        self.assertLess(len(text), len(P[0]) // 3)
        self.assertEqual(evict.evict(request(P[0], P[1]), P, {}, keep={0}), (None, []))

    def layer(self, tmp, complete):
        layer = CompassLayer(mode="full", login=Path(tmp) / "auth.json", task=P[0], enable={"evict", "rules"},
                             prompts=P, model="m")
        layer.state_dir = Path(tmp)
        layer._base_url, layer._complete = "http://unused", complete
        return layer

    def test_layer_extracts_once_and_stores(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = fake_model()
            layer = self.layer(tmp, model)
            self.assertIsNone(layer._transform(request(P[0]), {}))
            self.assertEqual(model.calls, [])
            a = layer._transform(request(P[0], P[1]), {})
            self.assertIn(NOTE, evict.message_text(a["input"][1]))
            b = layer._transform(request(P[0], P[1], P[2]), {})
            self.assertEqual(a["input"][1], b["input"][1])              # stable for the prompt cache
            self.assertNotIn("still apply", evict.message_text(b["input"][2]))   # request 2 has no rules
            self.assertEqual(len(model.calls), 2)                       # one call per evicted request
            store = Store(Path(tmp))
            self.assertEqual(store.ref("$.requests.r1", "standing"), [standing._norm(NOTE)])
            self.assertEqual(store.ref("$.requests.r1", "text"), P[0])
            rec = layer.record()["evict"]
            self.assertEqual(rec["rules"], {"1": [standing._norm(NOTE)], "2": []})
            self.assertEqual(rec["kept_in_full"], [])

    def test_failed_call_keeps_the_request_in_full(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = fake_model(fail=1)
            layer = self.layer(tmp, model)
            self.assertIsNone(layer._transform(request(P[0], P[1]), {}))    # call failed: nothing leaves
            self.assertFalse(layer._evicted)
            new = layer._transform(request(P[0], P[1]), {})                 # second attempt succeeds
            self.assertIn(NOTE, evict.message_text(new["input"][1]))
        with tempfile.TemporaryDirectory() as tmp:
            model = fake_model(fail=99)
            layer = self.layer(tmp, model)
            for _ in range(4):
                self.assertIsNone(layer._transform(request(P[0], P[1]), {}))
            self.assertEqual(len(model.calls), standing.ATTEMPTS)           # then no more calls
            new = layer._transform(request(P[0], P[1], P[2]), {})           # request 2 fails too: both stay
            self.assertIsNone(new)
            self.assertEqual(layer.record()["evict"]["kept_in_full"], [1, 2])

    def test_block_survives_codex_dropping_the_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = fake_model()
            layer = CompassLayer(mode="full", login=Path(tmp) / "auth.json", task=P[0], enable={"evict", "block"},
                                 prompts=P, model="m")
            layer.state_dir = Path(tmp)
            layer._base_url, layer._complete = "http://unused", model
            self.assertIsNone(layer._transform(request(P[0]), {}))               # first turn: unchanged
            a = layer._transform(request(P[0], P[1]), {})
            self.assertEqual(a["input"][0]["role"], "developer")                 # Codex's own instructions stay first
            blk = a["input"][1]
            self.assertEqual(blk["role"], "developer")
            text = blk["content"][0]["text"]
            self.assertIn(standing._norm(NOTE), text)
            self.assertIn("$.requests.r1", text)
            self.assertNotIn("$.requests.r2", text)                              # the current request is not listed
            self.assertNotIn(NOTE, evict.message_text(a["input"][2]))            # the pointer itself is one short line
            self.assertLess(len(evict.message_text(a["input"][2])), 300)
            b = layer._transform(request(P[0], P[1]), {})
            self.assertEqual(a["input"][:3], b["input"][:3])                     # same in every request of a turn
            # turn 3, after Codex dropped requests 1 and 2 from its own history at a compaction
            c = layer._transform(request(P[2]), {})
            text = c["input"][1]["content"][0]["text"]
            self.assertIn(standing._norm(NOTE), text)
            self.assertIn("$.requests.r1", text)
            self.assertIn("$.requests.r2", text)
            self.assertEqual(evict.message_text(c["input"][2]), P[2])
            # a request with no user request in it (Codex kept only a summary) still gets the block
            d = layer._transform({"model": "m", "input": [user("summary of the work so far")]}, {})
            self.assertIn(standing._norm(NOTE), d["input"][0]["content"][0]["text"])
            self.assertEqual(len(model.calls), 2)
            rec = layer.record()["evict"]
            self.assertEqual(rec["requests_with_block"], 4)
            self.assertEqual(Store(Path(tmp)).ref("$.requests.r2", "text"), P[1])

    def test_block_leaves_a_request_whose_call_failed_in_full(self):
        with tempfile.TemporaryDirectory() as tmp:
            layer = CompassLayer(mode="full", login=Path(tmp) / "auth.json", task=P[0], enable={"evict", "block"},
                                 prompts=P, model="m")
            layer.state_dir = Path(tmp)
            layer._base_url, layer._complete = "http://unused", fake_model(fail=99)
            self.assertIsNone(layer._transform(request(P[0], P[1]), {}))

    def test_standalone_keeps_requests_as_files(self):
        """Mode passthrough with evict,block: no store and no tool; the block names text files."""
        with tempfile.TemporaryDirectory() as tmp:
            layer = CompassLayer(mode="passthrough", login=Path(tmp) / "auth.json", task=P[0],
                                 enable={"evict", "block"}, prompts=P, model="m")
            layer.state_dir = Path(tmp)
            layer._base_url, layer._complete = "http://unused", fake_model()
            self.assertIsNone(layer._transform(request(P[0]), {}))
            a = layer._transform(request(P[0], P[1]), {})
            text = a["input"][1]["content"][0]["text"]
            f = Path(tmp) / "requests_text" / "r1.md"
            self.assertEqual(f.read_text(), P[0])                                # the full text is on disk
            self.assertIn(standing._norm(NOTE), text)                            # the rule stays in the window
            self.assertIn(str(f.parent), text)
            self.assertNotIn("mcp__compass__", text)                             # no tool is mentioned
            self.assertNotIn("$.requests", text)
            ptr = evict.message_text(a["input"][2])
            self.assertIn("r1.md", ptr)
            self.assertNotIn(str(f.parent), ptr)                                 # the directory is named once, in the block
            self.assertLess(len(ptr), 300)
            self.assertFalse((Path(tmp) / "store.sqlite").exists() or list(Path(tmp).glob("*.db")))
            c = layer._transform(request(P[2]), {})                              # Codex dropped requests 1 and 2
            text = c["input"][1]["content"][0]["text"]
            self.assertIn(standing._norm(NOTE), text)
            self.assertIn("r2.md", text)
            self.assertEqual((f.parent / "r2.md").read_text(), P[1])

    def test_index_lists_what_each_request_defines(self):
        """`index`: the same call returns the names a request introduces; the list shows them."""
        with tempfile.TemporaryDirectory() as tmp:
            calls = []

            def model(base_url, *, user, system, schema, **kw):
                calls.append((system, schema))
                return {"json": {"standing": [NOTE] if NOTE in user else [],
                                 "defines": "--audit-log,  textual non-object rejects" if "spec one" in user else "x" * 900},
                        "usage": {}, "latency_s": 0.1}
            layer = CompassLayer(mode="passthrough", login=Path(tmp) / "auth.json", task=P[0],
                                 enable={"evict", "block", "index"}, prompts=P, model="m")
            layer.state_dir = Path(tmp)
            layer._base_url, layer._complete = "http://unused", model
            a = layer._transform(request(P[0], P[1]), {})
            text = a["input"][1]["content"][0]["text"]
            self.assertIn('(~', text)
            self.assertIn("Defines: --audit-log, textual non-object rejects", text)
            self.assertIn("defines", calls[0][1]["required"])
            self.assertIn("`defines`", calls[0][0])
            c = layer._transform(request(P[2]), {})
            line = [ln for ln in c["input"][1]["content"][0]["text"].splitlines() if ln.startswith("- r2.md")][0]
            self.assertLess(len(line), 700)                                       # an over-long list is cut
        with self.assertRaises(AssertionError):
            CompassLayer(mode="full", task=P[0], prompts=P, enable={"evict", "index"})

    def test_passthrough_alone_is_unchanged(self):
        layer = CompassLayer(mode="passthrough", task=P[0], prompts=P, model="m")
        self.assertEqual(layer.enable, set())
        with self.assertRaises(AssertionError):
            CompassLayer(mode="passthrough", task=P[0], prompts=P, enable={"evict"})

    def test_rules_need_evict(self):
        with self.assertRaises(AssertionError):
            CompassLayer(mode="full", login=Path("x"), task=P[0], enable={"rules"}, prompts=P)


if __name__ == "__main__":
    unittest.main()
