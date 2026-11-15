"""The Phase 0 toy task (bench/smoke) as an adapter, for testing the harness itself."""
from __future__ import annotations

import sys
from pathlib import Path

from bench.core.task import Prepared, Task

SMOKE = Path(__file__).resolve().parents[1] / "smoke"


class SmokeAdapter:
    name = "smoke"

    def tasks(self, args: dict) -> list[Task]:
        variants = args.get("variants", ["easy"])
        return [Task("smoke", f"smoke-{v}", wall_clock_s=args.get("wall_clock_s", 900), strata={"variant": v})
                for v in variants]

    # Integration-only variants (they steer the agent, so they are plumbing checks, never results):
    #   ask    invites a question to the user before the final answer -> the COMPASS stop gate must
    #          block that stop and the run must still end with the table
    #   track  asks for the COMPASS epistemic tools -> declare_objective(design) and mark in code mode
    SUFFIX = {
        "ask": "\n\nBefore you reply with the table, ask me to confirm that I want all of the companies.",
        "track": "\n\nTrack the CEO of each company in an epistemic structure: create it with "
                 "mcp__compass__declare_objective (with a design), and record each finding with mcp__compass__mark, "
                 "citing the stored result it came from.",
    }

    def prepare(self, task: Task, job_dir: Path, seed: int) -> Prepared:
        hard = task.strata["variant"] == "compact"
        prompt = (SMOKE / ("prompt_read_all.txt" if hard else "prompt.txt")).read_text()
        prompt += self.SUFFIX.get(task.strata["variant"], "")
        env = {"SMOKE_HARD": "1"} if hard else {}
        servers = {"directory": {"command": sys.executable, "args": ["-I", str(SMOKE / "mock_directory_mcp.py")],
                                 "env": env}}
        return Prepared(prompt=prompt, seed_dir=SMOKE / "seed", mcp_servers=servers)

    def score(self, task: Task, prepared: Prepared, run_dir: Path) -> dict:
        sys.path.insert(0, str(SMOKE))
        import score as smoke_score  # bench/smoke/score.py
        s = smoke_score.score(str(run_dir))
        return {"primary": s["correct_lenient"] / s["of"], "strict": s["correct"] / s["of"],
                "input_tokens": s["input_tokens"]}


ADAPTER = SmokeAdapter()
