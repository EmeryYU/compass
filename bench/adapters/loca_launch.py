#!/usr/bin/env python3
"""Starts one LOCA MCP server against the harness's real workspace.

  loca_launch.py --job-dir J --task-dir T -- COMMAND [ARGS...]

Both runners (codexrun, ours) copy the seed into their own run folder, J/runs/<run_id>/workspace,
and only then start Codex, which starts the MCP servers. So when this launcher runs:
  1. it finds that workspace (exactly one run per job attempt);
  2. under a lock, it makes T/agent_workspace a symlink to it (the materialized original is kept
     as T/agent_workspace.seed), so LOCA's evaluator later reads what the agent actually left;
  3. it replaces the placeholder @@AW@@ in the arguments and environment with the workspace path,
     sets LOCA_AGENT_WORKSPACE (email attachment check, see third_party/LOCA_PATCHES.md),
  4. and execs the real server, so stdio passes through untouched.
"""
from __future__ import annotations

import fcntl
import glob
import os
import sys
import time
from pathlib import Path

AW = "@@AW@@"


def find_workspace(job_dir: Path, timeout_s: float = 60.0) -> Path:
    deadline = time.time() + timeout_s
    while True:
        found = sorted(glob.glob(str(job_dir / "runs" / "*" / "workspace")))
        if len(found) == 1:
            return Path(found[0]).resolve()
        if len(found) > 1:
            raise SystemExit(f"loca_launch: expected one run workspace under {job_dir}/runs, found {found}")
        if time.time() > deadline:
            raise SystemExit(f"loca_launch: no run workspace under {job_dir}/runs")
        time.sleep(0.2)


def link_workspace(task_dir: Path, ws: Path) -> None:
    aw = task_dir / "agent_workspace"
    with open(task_dir / ".agent_workspace.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if aw.is_symlink():
            if aw.resolve() == ws:
                return
            aw.unlink()
        elif aw.exists():
            aw.rename(task_dir / "agent_workspace.seed")
        aw.symlink_to(ws, target_is_directory=True)


def main() -> int:
    argv = sys.argv[1:]
    if "--" not in argv:
        raise SystemExit("usage: loca_launch.py --job-dir J --task-dir T -- COMMAND [ARGS...]")
    i = argv.index("--")
    opts, cmd = argv[:i], argv[i + 1:]
    job_dir = Path(opts[opts.index("--job-dir") + 1]).resolve()
    task_dir = Path(opts[opts.index("--task-dir") + 1]).resolve()
    ws = find_workspace(job_dir)
    link_workspace(task_dir, ws)
    cmd = [c.replace(AW, str(ws)) for c in cmd]
    env = {k: v.replace(AW, str(ws)) for k, v in os.environ.items()}
    env["LOCA_AGENT_WORKSPACE"] = str(ws)
    os.chdir(ws)
    os.execvpe(cmd[0], cmd, env)
    return 0  # not reached


if __name__ == "__main__":
    sys.exit(main())
