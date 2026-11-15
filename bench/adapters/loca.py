"""LOCA-bench adapter (hkust-nlp/LOCA-bench @ 8b6fac49, under third_party/).

Protocol (ADAPT paper §3.1 and Table 2): environment scales 8K…256K (512K needs extra configs),
14 of the 15 task classes, 3 environment seeds per task (LOCA's states 0-2: seeds 42, 123, 456).
Binary success from LOCA's own evaluator.

Per job: a fresh environment is materialized by LOCA's own code (loca_helper.py, run in LOCA's
venv). The ground truth is moved out of reach during the run. Every MCP server is started through
loca_launch.py, which points it at the runner's real workspace. After the run, the ground truth
is restored and LOCA's evaluator scores the on-disk state the agent left.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from bench.core.task import Prepared, Task

HERE = Path(__file__).resolve().parent
LOCA = HERE.parents[1] / "third_party" / "LOCA-bench"
VENV_PY = LOCA / ".venv" / "bin" / "python"
HELPER, LAUNCH = HERE / "loca_helper.py", HERE / "loca_launch.py"

ALL_TASKS = ['CanvasArrangeExamS2LEnv', 'CanvasListTestS2LEnv', 'CourseAssistantS2LEnv', 'ABTestingS2LEnv',
             'AcademicWarningS2LEnv', 'ApplyPhDEmailS2LEnv', 'MachineOperatingS2LEnv', 'SetConfCrDdlS2LEnv',
             'ExcelMarketResearchS2LEnv', 'FilterLowSellingProductsS2LEnv', 'UpdateMaterialInventoryS2LEnv',
             'WoocommerceNewWelcomeS2LEnv', 'WoocommerceStockAlertS2LEnv', 'NhlB2bAnalysisS2LEnv',
             'PayableInvoiceCheckerS2LEnv']
# ADAPT uses 14 of the 15 tasks without saying which one it dropped. We drop two, for every method:
#   ExcelMarketResearch: its setup installs packages over the network (least reproducible);
#   SetConfCrDdl: it hard-codes "today" as 2025-09-15 (hidden in its ground truth) while Codex gives
#     the agent the real date, so agents treat every deadline as past (PHASE1_REPORT.md).
DEFAULT_EXCLUDE = ["ExcelMarketResearchS2LEnv", "SetConfCrDdlS2LEnv"]


def _helper(cmd: str, task: Task, task_dir: Path, out: Path, log: Path, timeout: int) -> dict:
    m = task.meta
    with open(log, "a") as lf:
        subprocess.run([str(VENV_PY), str(HELPER), cmd, "--scale", m["scale"], "--name", m["name"],
                        "--state", str(m["state"]), "--task-dir", str(task_dir), "--out", str(out)],
                       cwd=LOCA, stdout=lf, stderr=lf, timeout=timeout, check=True)
    return json.loads(out.read_text())


# --- Environment cache (opt-in: benchmark_args.env_cache = true) --------------------------------
# Some environments take a long time to build (ABTesting at 256K: ~22 min alone, >30 min with six
# builds at once, ~3.3 GB each). With the cache, each (scale, task, state) is built once, and
# every job gets an APFS copy-on-write clone (`cp -c`): no rebuild, almost no extra disk, and all
# methods see byte-identical environments. Absolute paths of the cached copy are rewritten to the
# job's own directory, in the server specs and in the environment's small text files.

def _cache_dir(task: Task, root: Path) -> Path:
    """Resolved, so an experiment may share another's cache through a symlinked `_env_cache`: the
    path rewrite and the safety check below must use the path the cached files actually contain."""
    m = task.meta
    base = root / "_env_cache"
    base.mkdir(parents=True, exist_ok=True)
    entry = base / f"{m['scale']}-{m['name']}-s{m['state']}"
    return entry.resolve() if entry.is_symlink() else base.resolve() / entry.name


def ensure_cache(task: Task, root: Path, timeout: int) -> Path:
    import fcntl
    C = _cache_dir(task, root)
    C.mkdir(parents=True, exist_ok=True)
    with open(C / ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        if not (C / "complete").exists():
            E = C / f"state{task.meta['state']}"
            if E.exists():
                shutil.rmtree(E)
            _helper("materialize", task, E, C / "materialize.json", C / "loca_helper.log", timeout)
            (C / "complete").write_text("ok\n")
    return C


def _rewrite_paths(T: Path, old: str, new: str, limit: int = 50 * 2 ** 20) -> list[str]:
    """Text files only (no NUL byte), e.g. JSON configs and dotfiles like local_db/.canvas_env.
    Binary files (SQLite databases) are left alone; check the result with `grep -rl` on a clone."""
    changed, ob, nb = [], old.encode(), new.encode()
    for f in T.rglob("*"):
        if f.is_symlink() or not f.is_file() or f.stat().st_size > limit:
            continue
        b = f.read_bytes()
        if ob in b and b"\0" not in b:
            f.write_bytes(b.replace(ob, nb))
            changed.append(str(f.relative_to(T)))
    return changed


def clone_from_cache(task: Task, root: Path, T: Path, job_dir: Path, timeout: int) -> dict:
    C = ensure_cache(task, root, timeout)
    E = C / f"state{task.meta['state']}"
    T.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cp", "-c", "-R", "-p", str(E), str(T)], check=True)
    old, new = str(E), str(T)
    res = json.loads(json.dumps(json.loads((C / "materialize.json").read_text())).replace(
        json.dumps(old)[1:-1], json.dumps(new)[1:-1]))
    res["env_cache"] = {"source": str(C), "rewritten_files": _rewrite_paths(T, old, new)}
    # Safety: no file of the clone (binary ones included) may still point at the cache; otherwise
    # the task's servers would read or write the shared copy. Fall back to a fresh build.
    left = subprocess.run(["grep", "-rlF", "--", str(C.parent), str(T)], capture_output=True, text=True).stdout.split("\n")
    left = [x for x in left if x]
    if left:
        shutil.rmtree(T)
        res = _helper("materialize", task, T, job_dir / "materialize.json", job_dir / "loca_helper.log", timeout)
        res["env_cache"] = {"source": None, "fallback": "cache path left in " + ", ".join(left[:5])}
    (job_dir / "materialize.json").write_text(json.dumps(res, indent=1))
    return res


class LocaAdapter:
    name = "loca"

    def tasks(self, args: dict) -> list[Task]:
        scales = args.get("scales", ["8k"])
        names = args.get("tasks") or [t for t in ALL_TASKS if t not in args.get("exclude", DEFAULT_EXCLUDE)]
        states = args.get("states", [0, 1, 2])
        wall = args.get("wall_clock_s", 3600)
        return [Task("loca", f"loca-{sc}-{n.removesuffix('S2LEnv')}-s{st}", wall_clock_s=wall,
                     split=args.get("split", "test"),
                     strata={"scale": sc, "task_class": n.removesuffix("S2LEnv")},
                     meta={"scale": sc, "name": n, "state": st,
                           "cleanup_env_mb": args.get("cleanup_env_mb", 200),
                           "env_cache": bool(args.get("env_cache", False)),
                           "materialize_timeout_s": args.get("materialize_timeout_s", 1800)})
                for sc in scales for n in names for st in states]

    def prepare(self, task: Task, job_dir: Path, seed: int) -> Prepared:
        job_dir = job_dir.resolve()
        job_dir.mkdir(parents=True, exist_ok=True)
        T = job_dir / "env" / task.meta["name"] / f"state{task.meta['state']}"
        if T.exists():
            shutil.rmtree(T)
        timeout = task.meta.get("materialize_timeout_s", 1800)
        if task.meta.get("env_cache"):
            res = clone_from_cache(task, job_dir.parents[3], T, job_dir, timeout)
        else:
            res = _helper("materialize", task, T, job_dir / "materialize.json", job_dir / "loca_helper.log", timeout)
        ck = res["checks"]
        # Some tasks are scored from the service databases only (no groundtruth files); none has an
        # empty database.
        if not ck["local_db_files"]:
            raise RuntimeError(f"LOCA environment looks empty: {ck}")
        # Hide the ground truth (when the task has one) from the agent for the duration of the run.
        hidden = job_dir.parents[3] / "_hidden" / job_dir.relative_to(job_dir.parents[3]).as_posix().replace("/", "__")
        hidden.mkdir(parents=True, exist_ok=True)
        if (T / "groundtruth_workspace").exists():
            shutil.move(str(T / "groundtruth_workspace"), str(hidden / "groundtruth_workspace"))
        servers = {}
        for name, spec in res["servers"].items():
            servers[name] = {"command": str(VENV_PY),
                             "args": [str(LAUNCH), "--job-dir", str(job_dir), "--task-dir", str(T), "--",
                                      spec["command"], *spec["args"]],
                             "env": spec["env"]}
        return Prepared(prompt=res["prompt"], seed_dir=T / "agent_workspace", mcp_servers=servers,
                        state={"task_dir": str(T), "hidden": str(hidden), "job_dir": str(job_dir)})

    def score(self, task: Task, prepared: Prepared, run_dir: Path) -> dict:
        T, hidden = Path(prepared.state["task_dir"]), Path(prepared.state["hidden"])
        gt = hidden / "groundtruth_workspace"
        if gt.exists():
            shutil.move(str(gt), str(T / "groundtruth_workspace"))
        # Score what the agent actually left: point agent_workspace at the run's workspace.
        aw, ws = T / "agent_workspace", (run_dir / "workspace").resolve()
        if aw.is_symlink():
            aw.unlink()
        elif aw.exists():
            aw.rename(T / "agent_workspace.seed")
        aw.symlink_to(ws, target_is_directory=True)
        job_dir = Path(prepared.state["job_dir"])
        res = _helper("score", task, T, job_dir / "score.json", job_dir / "loca_helper.log", 1800)
        info = str(res.get("info"))
        # A scorer that cannot import its own modules has not judged the agent: raise, so the
        # scheduler keeps the run as `unscored` (rescored later with --rescore) instead of a failure.
        if "ModuleNotFoundError" in info or "No module named" in info:
            raise RuntimeError(f"LOCA scorer import failure: {info[:300]}")
        out = {"primary": res["reward"], "success": res["success"], "feedback": info[:2000]}
        # Large materialized environments (e.g. ABTesting at 256K is ~3.6 GB) are regenerable from
        # their seed; once scored, drop their databases. Scores, logs, traces and the agent's
        # workspace are kept.
        limit = task.meta.get("cleanup_env_mb", 200)
        if limit is not None:
            size_mb = sum(f.stat().st_size for f in T.rglob("*") if f.is_file() and not f.is_symlink()) / 2 ** 20
            if size_mb > limit:
                for sub in ("local_db", "agent_workspace.seed", "preprocess", "files", "initial_workspace"):
                    if (T / sub).exists():
                        shutil.rmtree(T / sub, ignore_errors=True)
                out["env_cleaned_mb"] = round(size_mb)
        return out


ADAPTER = LocaAdapter()


def _prebuild(argv=None) -> int:
    """python3 -m bench.adapters.loca prebuild CONFIG.toml : build every cached environment of an
    experiment in parallel (one per (scale, task, state)) before its jobs start."""
    import argparse
    import tomllib
    from concurrent.futures import ThreadPoolExecutor
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prebuild"])
    ap.add_argument("config", type=Path)
    ap.add_argument("--parallel", type=int, default=3)
    a = ap.parse_args(argv)
    cfg = tomllib.loads(a.config.read_text())
    root = Path(cfg.get("out_dir") or HERE.parents[1] / "results" / cfg["name"])
    uniq = {(t.meta["scale"], t.meta["name"], t.meta["state"]): t for t in ADAPTER.tasks(cfg["benchmark_args"])}
    with ThreadPoolExecutor(a.parallel) as pool:
        for t, c in zip(uniq.values(), pool.map(
                lambda t: ensure_cache(t, root, t.meta["materialize_timeout_s"]), uniq.values())):
            print(t.id, "->", c, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(_prebuild())
