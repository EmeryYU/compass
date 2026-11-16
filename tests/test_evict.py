"""Request eviction (compass/runner/evict.py and its wiring in the layer), without a model."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from compass.runner import evict  # noqa: E402
from compass.runner.layer import CompassLayer  # noqa: E402
from compass.store.store import Store  # noqa: E402

P = ["# Build the first cut\n\n" + "spec one " * 400,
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


if __name__ == "__main__":
    unittest.main()
