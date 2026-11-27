"""Harness and store infrastructure regressions found in the P3 dev check."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bench.codexrun.driver import Invocation, classify  # noqa: E402

OPEN_STORE = """
import sys, time
sys.path.insert(0, sys.argv[3])
from pathlib import Path
from compass.store.store import Store
t0 = float(sys.argv[2])
while time.time() < t0:
    pass
try:
    Store(Path(sys.argv[1])); print("ok")
except Exception as e:
    print("FAIL", repr(e))
"""


class StoreRace(unittest.TestCase):
    def test_concurrent_first_open(self):
        """Six relays opening a brand-new store at once (before the fix: ~18% failed)."""
        out = []
        with tempfile.TemporaryDirectory() as tmp:
            for k in range(12):
                d = Path(tmp) / str(k)
                t0 = time.time() + 0.4
                procs = [subprocess.Popen([sys.executable, "-c", OPEN_STORE, str(d), str(t0), str(ROOT)],
                                          stdout=subprocess.PIPE, text=True) for _ in range(6)]
                out += [p.communicate()[0].strip() for p in procs]
        self.assertEqual([x for x in out if x != "ok"], [])


class Classify(unittest.TestCase):
    def _inv(self, **kw):
        inv = Invocation(argv=[])
        inv.exit_code = 1
        for k, v in kw.items():
            setattr(inv, k, v)
        return inv

    def test_mcp_startup_failure_is_infra(self):
        with tempfile.TemporaryDirectory() as tmp:
            err = Path(tmp) / "exec.err"
            err.write_text("ERROR codex_core::session: Failed to create session: required MCP servers failed to "
                           "initialize: google_cloud: handshaking with MCP server failed: connection closed\n")
            reason, detail = classify(self._inv(), err)
            self.assertEqual(reason, "startup_failed")
            self.assertIn("google_cloud", detail)
            # once the model has been called, a failure is the run's own outcome
            reason, _ = classify(self._inv(usage={"input_tokens": 10}), err)
            self.assertEqual(reason, "error")


class CompactionNotice(unittest.TestCase):
    """SessionStart(compact) digest: size-aware advice and the thrash warning."""
    HOOK = ROOT / "compass" / "hooks" / "session_start.py"

    def _fire(self, state: Path, cwd: Path) -> str:
        p = subprocess.run([sys.executable, str(self.HOOK), "--state", str(state)], input=json.dumps(
            {"source": "compact", "cwd": str(cwd)}), capture_output=True, text=True, check=True)
        return json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"]

    def test_thrash_warning_and_bulk_advice(self):
        from compass.store.store import Store
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            state, ws = run / "compass", run / "workspace"
            ws.mkdir(parents=True)
            store = Store(state)
            for i in range(40):
                store.put_tool_result("canvas", "list_announcements", {"course_id": i}, [{"text": "x" * 4000}])
            store.save("exam_rows", [{"course": "CS101"}])
            (state / "config.json").write_text(json.dumps({"context_window": 48000}))
            (run / "requests").mkdir()
            index = run / "requests" / "index.jsonl"
            index.write_text("{}\n" * 30)
            first = self._fire(state, ws)
            self.assertIn("never print them in bulk", first)
            self.assertIn("$.saved.exam_rows", first)
            self.assertNotIn("Warning: this is compaction", first)
            index.write_text("{}\n" * 36)  # 6 requests later: a thrash
            second = self._fire(state, ws)
            self.assertIn("Warning: this is compaction 2, only 6 requests after the previous one", second)
            index.write_text("{}\n" * 80)  # a healthy gap
            self.assertNotIn("Warning", self._fire(state, ws))


if __name__ == "__main__":
    unittest.main()


class DiskHelpers(unittest.TestCase):
    def test_prune_codex_db_keeps_rollout(self):
        import tempfile
        from bench.core.scheduler import prune_codex_db
        with tempfile.TemporaryDirectory() as d:
            ch = Path(d) / "harness" / "codex_home"
            (ch / "sessions").mkdir(parents=True)
            for n in ("thread_history_1.sqlite", "thread_history_1.sqlite-wal", "state_5.sqlite",
                      "logs_2.sqlite-shm"):
                (ch / n).write_bytes(b"x" * 10)
            (ch / "model_catalog.json").write_text("{}")
            (ch / "sessions" / "rollout.jsonl").write_text("{}\n")
            self.assertEqual(prune_codex_db(Path(d)), 40)
            self.assertEqual(sorted(p.name for p in ch.iterdir()), ["model_catalog.json", "sessions"])
            self.assertTrue((ch / "sessions" / "rollout.jsonl").exists())

    def test_adapt_gets_git_ceiling(self):
        from bench.core.methods import Shared, build_command
        argv, env = build_command("adapt", Shared(), prompt="p", seed_dir=None, mcp_json=Path("/x/m.json"),
                                  wall_clock_s=60, task_id="t", runs_root=Path("/x/runs"), follow_ups=[])
        self.assertEqual(env["GIT_CEILING_DIRECTORIES"], "/x/runs")


class NoCodeMethod(unittest.TestCase):
    def test_codex_nocode_turns_code_only_off(self):
        from bench.core.methods import Shared, build_command
        kw = dict(prompt="p", seed_dir=None, mcp_json=Path("/x/m.json"), wall_clock_s=3600, task_id="t",
                  runs_root=Path("/x/runs"), follow_ups=[])
        argv, _ = build_command("codex-nocode", Shared(), **kw)
        self.assertIn("bench.codexrun", argv)
        self.assertIn("--no-code-only", argv)
        plain, _ = build_command("codex", Shared(), **kw)
        self.assertNotIn("--no-code-only", plain)
        self.assertEqual([x for x in argv if x != "--no-code-only"], plain)

    def test_no_code_only_catalog(self):
        from bench.codexrun import config as cfgmod
        from bench.core.methods import PROJECT
        info = PROJECT / "model_info" / "gpt-6-luna.json"
        on = cfgmod.model_catalog(info, slug="gpt-6-luna", context_window=48000)["models"][0]
        off = cfgmod.model_catalog(info, slug="gpt-6-luna", context_window=48000, no_code_only=True)["models"][0]
        self.assertEqual(on.get("tool_mode"), "code_mode_only")
        self.assertIsNone(off["tool_mode"])
        self.assertFalse(off["supports_search_tool"])
        self.assertEqual({k: v for k, v in on.items() if k not in ("tool_mode", "supports_search_tool")},
                         {k: v for k, v in off.items() if k not in ("tool_mode", "supports_search_tool")})


class InfraRetry(unittest.TestCase):
    """score['infra'] from an adapter re-queues the job without using an attempt, pausing new starts,
    and gives up (never scored) after MAX_INFRA_RETRIES outage retries."""
    def test_flagged_run_is_retried_then_given_up(self):
        import tempfile
        from unittest import mock
        from bench.core import scheduler as S
        from bench.core.methods import Shared
        from bench.core.task import Prepared, Task

        class Fake:
            def prepare(self, task, job_dir, seed):
                return Prepared(prompt="p", seed_dir=None, mcp_servers={}, state={})

            def score(self, task, prep, run_dir):
                return {"primary": 0.0, "infra": "arxiv_unavailable: all 2 searches failed"}

        with tempfile.TemporaryDirectory() as d:
            def fake_launch(method, sh, *, job_dir, **kw):
                rd = job_dir / "runs" / "r"
                rd.mkdir(parents=True)
                (rd / "run.json").write_text(json.dumps({"exit_reason": "completed"}))
                return rd, "completed"
            with mock.patch.object(S, "launch", fake_launch), \
                    mock.patch.object(S.outcomes, "classify_run", lambda rd: "answered"):
                sch = S.Scheduler(Path(d), "x", Fake(), Shared(), concurrency=1, max_attempts=2,
                                  usage_limit_backoff_s=0)
                sch.enqueue([Task("complit", "t1")], ["codex"], [1])
                sch.run(log=lambda *a: None)
                (status, attempts, score), = sch._db().execute("SELECT status, attempts, score FROM jobs")
            self.assertEqual(status, "gave_up")
            self.assertEqual(attempts, 1)  # outages never used up an attempt
            self.assertIn("infra", json.loads(score))
            folders = sorted(p.name for p in (Path(d) / "jobs" / "t1" / "codex-s1").iterdir())
            self.assertEqual(len(folders), S.MAX_INFRA_RETRIES + 1)  # every flagged attempt kept


class SnapshotMethod(unittest.TestCase):
    def test_compass_at_tag_puts_the_snapshot_first(self):
        from bench.core.methods import PROJECT, Shared, build_command
        root = PROJECT / "results" / "compass_v3_pkg"
        if not (root / "compass" / "__init__.py").is_file():
            self.skipTest("no v3 snapshot extracted")
        argv, env = build_command("compass@v3", Shared(), prompt="p", seed_dir=None, mcp_json=Path("/x/m.json"),
                                  wall_clock_s=60, task_id="t", runs_root=Path("/x/runs"), follow_ups=[])
        self.assertEqual(env["PYTHONPATH"].split(os.pathsep)[0], str(root))
        self.assertIn("compass", argv)
        # End to end: launched the way launch() launches it, Python must import the snapshot's package
        # (round 8's first attempt imported the project's compass/ because `-m` puts the cwd first).
        from bench.core.methods import LAUNCH_CWD
        cwd = env.pop(LAUNCH_CWD)
        out = subprocess.run([sys.executable, "-c", "import compass, compass.hooks.config as h; print(compass.__file__); print(h.HERE)"],
                             cwd=cwd, env=env, capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertTrue(all(x.startswith(str(root)) for x in out), out)
        with self.assertRaises(KeyError):
            build_command("compass@nope", Shared(), prompt="p", seed_dir=None, mcp_json=Path("/x/m.json"),
                          wall_clock_s=60, task_id="t", runs_root=Path("/x/runs"), follow_ups=[])
