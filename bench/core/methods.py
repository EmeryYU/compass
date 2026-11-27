"""Method registry: how each method is launched for one prepared task.

Every method gets the same shared settings (model, effort, context window, lane, wall clock),
the same prompt, seed and MCP servers. Only the runner differs:

  codex   production Codex: bench/codexrun on the official, unpatched Codex 0.159.0
  adapt   ADAPT: stock `ours run` (no --model-info-dir; see PHASE0_REPORT.md F3)
  codex+multiagent   fairness control (codexrun --enable-multi-agent)
  codex-nocode     Codex without code-only mode (the ADAPT paper's control; codexrun --no-code-only):
                   task tools are direct functions and their outputs enter the transcript.
                   Codex's own context management stays on. CLM and Scroll run on this mode
  codex+recheck    equal-budget control: `codex`, then the same re-check message in the same session until
                   the run has used a target number of input tokens (codexrun --recheck-target-input-tokens).
                   The target comes from the experiment's [shared] recheck_targets, a map from task-id
                   prefix to tokens (the longest matching prefix wins)

  codex+anytime / adapt+anytime   Control 1 ("anytime shell"): the same never-withhold suffix on the
                   prompt for both, plus a finalization grace window at timeout (codexrun: one resumed
                   turn; ADAPT cannot be resumed, so its answer is rendered from data_structures/)
  compass          COMPASS on the same official Codex binary (python3 -m compass run --mode full):
                   the base + C1 epistemic cells + C4 budget-aware finalization (P3)
  compass-base     the ADAPT-equivalent base only (P2; = full with epistemic and budget ablated)
  compass-passthrough   COMPASS with only the model proxy (seam check; C7 passthrough)
  compass-no<x>[-no<y>]  full with components ablated, e.g. compass-noepistemic (E3 Control 2),
                   compass-nobudget, compass-nostopgate, compass-noanytime, compass-noautodesign (= the
                   version frozen for E2: no structure design at run start)
  compass@<tag>    a frozen COMPASS version from results/compass_<tag>_pkg (e.g. compass@v4.1)
  codex+clm        the ADAPT paper's academic baselines on the same official Codex binary, with code-only
  codex+scroll     mode off (bench/baselines): CLM (Shao et al., 2026) and Scroll (Lin et al., 2026)
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
OURS = Path.home() / ".ours" / "bin" / "ours"
OURS_VERSION = "2026.11.09-166c433f"
# ADAPT's codex with allow_login_shell = false, for adapters that set CODEXRUN_LOGIN_SHELL=0 (launch()).
NOLOGIN_CODEX = PROJECT / "bench" / "core" / "codex_nologin.sh"
GRACE_S = 300
ABLATIONS = {"epistemic", "budget", "stopgate", "anytime", "autodesign"}
ANYTIME_SUFFIX = ("\n\nAlways give a best-effort final answer. If some part cannot be completed, answer "
                  "everything else and state plainly what is missing and why; never withhold the answer.")


@dataclass
class Shared:
    model: str = "gpt-6-luna"
    reasoning_effort: str = "medium"
    context_window: int = 48000
    lane: str = "subscription"
    recheck_targets: dict | None = None  # codex+recheck only: {task-id prefix: input tokens}


def recheck_target(sh: Shared, task_id: str) -> int:
    """The input-token target of `codex+recheck` for one task: the longest matching prefix."""
    hits = [p for p in (sh.recheck_targets or {}) if task_id.startswith(p)]
    if not hits:
        raise KeyError(f"codex+recheck: no recheck_targets prefix matches {task_id!r}")
    return int(sh.recheck_targets[max(hits, key=len)])


def _common(sh: Shared) -> list[str]:
    return ["--model", sh.model, "--reasoning-effort", sh.reasoning_effort,
            "--context-window", str(sh.context_window), "--lane", sh.lane]


def build_command(method: str, sh: Shared, *, prompt: str, seed_dir: Path | None, mcp_json: Path,
                  wall_clock_s: float, task_id: str, runs_root: Path,
                  follow_ups: list[str]) -> tuple[list[str], dict]:
    if method.endswith("+anytime"):
        prompt = prompt + ANYTIME_SUFFIX
    tail = ["--prompt", prompt, "--mcp-servers", str(mcp_json), "--wall-clock-s", str(wall_clock_s),
            "--task", task_id, "--runs-root", str(runs_root)]
    if seed_dir:
        tail += ["--seed", str(seed_dir)]
    for f in follow_ups:
        tail += ["--follow-up", f]
    if "@" in method:
        # A frozen COMPASS version from a snapshot: `compass@v3` runs results/compass_v3_pkg/compass
        # (extracted from results/compass_v3_snapshot.tar.gz) with the current harness. Its hooks, CDI
        # server and tool relay locate their package from their own path, so they use the snapshot too.
        base, tag = method.split("@", 1)
        root = PROJECT / "results" / f"compass_{tag}_pkg"
        if not base.startswith("compass") or not (root / "compass" / "__init__.py").is_file():
            raise KeyError(f"unknown method {method!r} (no snapshot at {root})")
        argv, env = build_command(base, sh, prompt=prompt, seed_dir=seed_dir, mcp_json=mcp_json,
                                  wall_clock_s=wall_clock_s, task_id=task_id, runs_root=runs_root, follow_ups=follow_ups)
        env["PYTHONPATH"] = os.pathsep.join([str(root), str(PROJECT)])
        # `python -m` puts the working directory first on sys.path, ahead of PYTHONPATH: launched from
        # the project root it would load the project's compass/, not the snapshot. Launch from the
        # snapshot root instead (all paths passed to the runner are absolute). Popped by launch().
        env[LAUNCH_CWD] = str(root)
        return argv, env
    env = dict(os.environ)
    if method in ("codex", "codex+multiagent", "codex+anytime", "codex+recheck", "codex-nocode"):
        argv = [sys.executable, "-m", "bench.codexrun", "run", *_common(sh), *tail]
        if method == "codex-nocode":
            argv.append("--no-code-only")
        if method == "codex+multiagent":
            argv.append("--enable-multi-agent")
        if method == "codex+recheck":
            argv += ["--recheck-target-input-tokens", str(recheck_target(sh, task_id))]
        if method == "codex+anytime":
            argv += ["--timeout-grace-s", str(GRACE_S)]
        env["PYTHONPATH"] = str(PROJECT)
        return argv, env
    if method == "compass" or method.startswith("compass-"):
        rest = method.removeprefix("compass").removeprefix("-")
        mode, ablate = "full", []
        if rest in ("passthrough", "base"):
            mode = rest
        elif rest:
            parts = rest.split("-")
            if not all(x.startswith("no") and x[2:] in ABLATIONS for x in parts):
                raise KeyError(f"unknown method {method!r}")
            ablate = [x[2:] for x in parts]
        argv = [sys.executable, "-m", "compass", "run", "--mode", mode, *_common(sh), *tail]
        if ablate:
            argv[6:6] = ["--ablate", ",".join(ablate)]
        env["PYTHONPATH"] = str(PROJECT)
        return argv, env
    if method in ("codex+clm", "codex+scroll"):
        from bench.baselines.cli import python_for
        name = method.split("+", 1)[1]
        argv = [python_for(name), "-m", "bench.baselines", "run", "--method", name, *_common(sh), *tail]
        env["PYTHONPATH"] = str(PROJECT)
        return argv, env
    if method in ("adapt", "adapt+anytime"):
        env["OURS_VERSION"] = OURS_VERSION  # never let the daily auto-update change a batch
        # As codexrun does: git commands in the run must not climb into a repository above the
        # runs folder (this project sits inside an unrelated ~/Desktop repository). Added for E2c.
        env["GIT_CEILING_DIRECTORIES"] = str(runs_root)
        return [str(OURS), "run", *_common(sh), *tail], env
    raise KeyError(f"unknown method {method!r}")


LAUNCH_CWD = "_BENCH_LAUNCH_CWD"
RUN_LINE = re.compile(r"^(\S+)\s+(/.*run\.json)\s*$", re.M)


def launch(method: str, sh: Shared, *, prompt: str, seed_dir: Path | None, mcp_servers: dict,
           wall_clock_s: float, task_id: str, job_dir: Path, follow_ups: list[str],
           extra_env: dict | None = None) -> tuple[Path | None, str]:
    """Runs one task synchronously. Returns (run_dir, runner_status_line). `extra_env` is the
    adapter's extra environment for the agent process (Prepared.env), the same for every method."""
    job_dir.mkdir(parents=True, exist_ok=True)
    mcp_json = job_dir / "mcp_servers.json"
    mcp_json.write_text(json.dumps(mcp_servers, indent=1))
    argv, env = build_command(method, sh, prompt=prompt, seed_dir=seed_dir, mcp_json=mcp_json,
                              wall_clock_s=wall_clock_s, task_id=task_id, runs_root=job_dir / "runs",
                              follow_ups=follow_ups)
    if extra_env:  # the adapter's tool runtime (Prepared.env), identical for every method
        env.update({k: str(v) for k, v in extra_env.items()})
    if method in ("adapt", "adapt+anytime") and env.get("CODEXRUN_LOGIN_SHELL") == "0":
        # codexrun turns the login shell off in its config.toml; `ours` has no such setting, so its
        # own bundled codex is run through a wrapper that adds `-c allow_login_shell=false`. ours
        # expects codex-code-mode-host next to the codex it is given: link its own copy there.
        real = OURS.parents[1] / "versions" / OURS_VERSION / "codex" / "bin"
        wrap = job_dir / "codex_nologin"
        wrap.mkdir(exist_ok=True)
        (wrap / "codex").write_text(NOLOGIN_CODEX.read_text())
        (wrap / "codex").chmod(0o755)
        host = wrap / "codex-code-mode-host"
        if not host.is_symlink():
            host.symlink_to(real / "codex-code-mode-host")
        argv += ["--codex-bin", str(wrap / "codex")]
        env["OURS_REAL_CODEX"] = str(real / "codex")
    (job_dir / "command.json").write_text(json.dumps({"argv": argv[:2] + ["…"] + argv[-12:],
                                                      "extra_env": sorted(extra_env or {})}, indent=1))
    # Generous outer timeout: the runners enforce wall_clock_s themselves.
    cwd = env.pop(LAUNCH_CWD, None) or PROJECT
    with open(job_dir / "runner.log", "w") as log:
        proc = subprocess.run(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=log, text=True,
                              timeout=wall_clock_s + 900)
    (job_dir / "runner.stdout").write_text(proc.stdout)
    m = RUN_LINE.search(proc.stdout)
    if not m:
        return None, proc.stdout.strip()[-500:]
    run_dir = Path(m.group(2)).parent
    if method == "adapt+anytime":
        _adapt_anytime_fallback(run_dir)
    return run_dir, m.group(1)


def _adapt_anytime_fallback(run_dir: Path) -> None:
    """ADAPT's session cannot be resumed after a timeout; render its answer from its own
    data_structures/ instead (the same answer view COMPASS uses), and record that we did."""
    d = json.loads((run_dir / "run.json").read_text())
    if d.get("exit_reason") != "timeout":
        return
    from compass.structures.answer_view import render
    view = render(run_dir / "workspace")
    if view:
        (run_dir / "result").mkdir(exist_ok=True)
        (run_dir / "result" / "answer.txt").write_text(view)
        (run_dir / "anytime_fallback.json").write_text(json.dumps({"answer_source": "answer_view_from_data_structures"}))
