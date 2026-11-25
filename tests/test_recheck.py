"""The equal-budget control `codex+recheck`: its token target and how codexrun counts tokens."""
import json
import tempfile
import unittest
from pathlib import Path

from bench.codexrun import record
from bench.core.methods import Shared, build_command, recheck_target

TARGETS = {"loca-8k-": 687940, "loca-16k-": 704583, "loca-": 1}


class RecheckTarget(unittest.TestCase):
    def test_longest_prefix_wins(self):
        sh = Shared(recheck_targets=TARGETS)
        self.assertEqual(recheck_target(sh, "loca-8k-ABTesting-s0"), 687940)
        self.assertEqual(recheck_target(sh, "loca-16k-NhlB2bAnalysis-s1"), 704583)
        self.assertEqual(recheck_target(sh, "loca-256k-ABTesting-s0"), 1)

    def test_no_match_fails_loudly(self):
        with self.assertRaises(KeyError):
            recheck_target(Shared(recheck_targets={"loca-8k-": 5}), "dataspace-task_1")
        with self.assertRaises(KeyError):
            recheck_target(Shared(), "loca-8k-x")

    def test_command_carries_the_target(self):
        argv, _ = build_command("codex+recheck", Shared(recheck_targets=TARGETS), prompt="p", seed_dir=None,
                                mcp_json=Path("/x/m.json"), wall_clock_s=3600, task_id="loca-8k-ABTesting-s0",
                                runs_root=Path("/x/runs"), follow_ups=[])
        i = argv.index("--recheck-target-input-tokens")
        self.assertEqual(argv[i + 1], "687940")
        self.assertIn("bench.codexrun", argv)
        plain, _ = build_command("codex", Shared(recheck_targets=TARGETS), prompt="p", seed_dir=None,
                                 mcp_json=Path("/x/m.json"), wall_clock_s=3600, task_id="loca-8k-ABTesting-s0",
                                 runs_root=Path("/x/runs"), follow_ups=[])
        self.assertNotIn("--recheck-target-input-tokens", plain)


class TokensSoFar(unittest.TestCase):
    def test_sums_token_usage_records_of_every_rollout(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            s = home / "sessions" / "2026" / "11" / "24"
            s.mkdir(parents=True)
            recs = [{"type": "session_meta", "payload": {"id": "t"}},
                    {"type": "token_usage_record", "payload": {"usage": {"input_tokens": 100}}},
                    {"type": "response_item", "payload": {"type": "message", "text": "token_usage_record"}},
                    {"type": "token_usage_record", "payload": {"usage": {"input_tokens": 250}}}]
            (s / "a.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n")
            (s / "b.jsonl").write_text(json.dumps({"type": "token_usage_record",
                                                   "payload": {"usage": {"input_tokens": 7}}}) + "\nnot json\n")
            self.assertEqual(record.input_tokens_so_far(home), 357)


if __name__ == "__main__":
    unittest.main()
