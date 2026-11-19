"""DataSpace adapter: official prompt contract, official evaluator, task split, isolation."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bench.adapters import dataspace as D  # noqa: E402

HAVE_DATA = D.ZIP.exists() and (D.DATA / "input").is_dir() and D.EVALUATOR.exists()


class Prompt(unittest.TestCase):
    @unittest.skipUnless((D.REPO / "baseline").is_dir(), "DataSpace repository not present")
    def test_matches_official_contract(self):
        src = (D.REPO / "baseline/src/dataspace_baselines/core/prompt.py").read_text()
        self.assertIn(f'PROMPT_CONTRACT_VERSION = "{D.PROMPT_CONTRACT_VERSION}"', src)
        body = re.search(r'return f"""(.*?)"""', src, re.S).group(1)
        body = (body.replace("{task.task_id}", "{task_id}").replace("{task.question}", "{question}")
                .replace("/opt/dataspace/TOOLS.md", "{tools_path}"))
        self.assertEqual(body, D.PROMPT)

    def test_render(self):
        p = D.render_prompt("task_1", "How many?", "/x/input/context")
        self.assertIn("All task input artifacts are located under:\n/x/input/context", p)
        self.assertIn("Write the complete requested relation to:\n./prediction.csv", p)
        self.assertIn(str(D.TOOLS_MD), p)
        self.assertEqual(D.language("统计公司数目"), "zh")
        self.assertEqual(D.language("Count the companies"), "en")


@unittest.skipUnless(HAVE_DATA, "DataSpace data not present")
class WithData(unittest.TestCase):
    def test_tasks_and_split(self):
        all_ = D.ADAPTER.tasks({})
        self.assertEqual(len(all_), 60)
        dev, test = D.ADAPTER.tasks({"split": "dev"}), D.ADAPTER.tasks({"split": "test"})
        self.assertEqual(len(dev) + len(test), 60)
        self.assertFalse({t.id for t in dev} & {t.id for t in test})
        self.assertEqual([t.id for t in D.ADAPTER.tasks({"ids": ["task_10"]})], ["dataspace-task_10"])
        self.assertEqual(set(all_[0].strata), {"video", "lang"})

    def _job(self, tmp: str, task_id: str = "task_10"):
        task = D.ADAPTER.tasks({"ids": [task_id]})[0]
        job = Path(tmp) / "job"
        prep = D.ADAPTER.prepare(task, job, 1)
        run = Path(tmp) / "run"
        (run / "workspace").mkdir(parents=True)
        (run / "harness").mkdir()
        return task, prep, run

    def test_prepare_isolates_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            task, prep, run = self._job(tmp)
            ctx = Path(prep.state["context"])
            self.assertTrue(ctx.is_dir() and any(ctx.iterdir()))
            self.assertEqual(sorted(p.name for p in ctx.iterdir()),
                             sorted(p.name for p in (D.DATA / "input" / "task_10" / "context").iterdir()))
            self.assertNotIn("dataspace_data.nosync", prep.prompt)
            self.assertTrue(prep.env["PATH"].startswith(str(D.WORKBENCH / "bin")))
            self.assertEqual(prep.env["CODEXRUN_LOGIN_SHELL"], "0")
            self.assertEqual(prep.mcp_servers, {})

    def test_official_evaluator_on_gold_and_on_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            task, prep, run = self._job(tmp)
            with zipfile.ZipFile(D.ZIP) as z:
                gold = z.read(f"{D.ROOT_IN_ZIP}/output/task_10/gold.csv")
            (run / "workspace" / "prediction.csv").write_bytes(gold)
            s = D.ADAPTER.score(task, prep, run)
            self.assertEqual((s["primary"], s["error_code"], s["gold_access"]), (1.0, None, []))
            header = gold.decode("utf-8-sig").splitlines()[0] + "\n"
            (run / "workspace" / "prediction.csv").write_text(header)
            self.assertEqual(D.ADAPTER.score(task, prep, run)["primary"], 0.0)
            (run / "workspace" / "prediction.csv").unlink()
            s = D.ADAPTER.score(task, prep, run)
            self.assertEqual((s["primary"], s["prediction_exists"]), (0.0, False))

    def test_gold_access_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            task, prep, run = self._job(tmp)
            (run / "harness" / "exec.jsonl").write_text(json.dumps(
                {"item": {"type": "command_execution", "command": "find / -name gold.csv"}}) + "\n")
            s = D.ADAPTER.score(task, prep, run)
            self.assertEqual((s["gold_access"], s["suspect"]), (["gold.csv"], "gold_access"))


class CodexShell(unittest.TestCase):
    def test_login_shell_switch(self):
        from bench.codexrun import config as C
        kw = dict(model="m", reasoning_effort="medium", context_window=48000, catalog_path=Path("/x"),
                  workspace=Path(tempfile.gettempdir()), mcp_servers={}, relay_cmd=None, relay_log_dir=None)
        self.assertNotIn("allow_login_shell", C.build_config(**kw))
        self.assertIs(C.build_config(**kw, login_shell=False)["allow_login_shell"], False)


if __name__ == "__main__":
    unittest.main()
