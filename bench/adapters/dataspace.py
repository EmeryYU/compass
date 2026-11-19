"""DataSpace adapter (HKUSTDial/DataSpace: code @ 6491caa4, dataset revision 96be1925, MIT).

Each task: a question plus a workspace of mixed files (CSV, JSON, SQLite, Markdown, PDF, video). The
agent must return the complete requested relation as one CSV. Scored by DataSpace's official
evaluator (`evaluation/evaluate.py`, standard library only): binary Task Accuracy, a task is correct
only if the whole table matches the gold under its frozen per-task config. No LLM judge, no key.

Only the 60 tasks with public references are usable (the other 350 references are withheld).

Per job:
  - the task's `context/` is cloned (APFS copy-on-write) to `<job>/input/context`. It lies outside the
    agent's workspace, so Codex's workspace-write sandbox makes it read-only, as the official harness
    mounts it read-only. Only that task's inputs are there;
  - the prompt is the official native-harness contract (`relation-v2`, `dataspace_baselines/core/
    prompt.py`) with three paths filled in: the input folder, `./prediction.csv` (the agent's working
    directory, as the official harness runs Codex in its output folder), and the tool manifest;
  - the agent's shell gets the Data Workbench: `third_party/dataspace_workbench.conda`, built from
    the official Dockerfile's tool list and pinned Python packages, first on PATH, and commands run
    without the user's login profile (`CODEXRUN_LOGIN_SHELL=0`, the official `allow_login_shell =
    false`). The same for every method;
  - gold answers and configs are never unpacked: the scorer reads them from the release zip into a
    temporary folder and removes it, and audits the run's commands for any reach toward them.

benchmark_args:
  split          "all" (default) | "dev" | "test"   (salted hash, seed 20261118, dev share 1/3)
  ids            explicit task ids instead (e.g. ["task_10"])
  n              at most this many tasks
  wall_clock_s   default 3600 (the project's setting; the official harness comparison used 1800)
"""
from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from bench.core.task import Prepared, Task

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
DATA = PROJECT / "third_party" / "dataspace_data.nosync"
ZIP = DATA / "DataSpace-Benchmark.zip"
REPO = PROJECT / "third_party" / "dataspace_repo"
EVALUATOR = REPO / "evaluation" / "evaluate.py"
WORKBENCH = PROJECT / "third_party" / "dataspace_workbench.conda"
TOOLS_MD = HERE / "dataspace_TOOLS.md"
HF_REVISION = "96be19257d7aa251dbce4771d46a26fc36f6dc52"
REPO_COMMIT = "6491caa4c70cc06cacb6103ba73cefb00746abfe"
SHA256 = {
    "zip": "68f221fafcf0b50396eca55f8298af1ad73d586a6cac6995916afca535a560af",
    "evaluator": "9eeb1edcc72d963610f497ebf98287887659f52656092ada0a55290a066bfbc8",
    "metadata": "3d89da1c203c004e51f299c573d4e06b12b45831850c80e76968afe89f41f672",
}
ROOT_IN_ZIP = "DataSpace-Benchmark"
SEED = 20261118
DEV_FRAC = 1 / 3
PROMPT_CONTRACT_VERSION = "relation-v2"

# The official contract (dataspace_baselines/core/prompt.py, relation_task_prompt), verbatim except
# that the tool manifest path is a parameter. tests/test_dataspace.py checks it against the source.
PROMPT = """Task ID: {task_id}

Question:
{question}

All task input artifacts are located under:
{workspace_path}

Solve the task using only those artifacts. Internet access is unavailable.
The preinstalled generic data-processing utilities are documented at
{tools_path}. Package installation is unavailable.
Write the complete requested relation to:
{output_path}

The answer must be a rectangular UTF-8 CSV with one header row. A header-only
CSV is valid when the requested result is empty. Return all requested rows and
columns; do not replace the CSV with a prose answer.

Do not finish the task until the exact file path above exists. Before ending,
verify that its filename is exactly prediction.csv, that it is readable as a
rectangular CSV, and that it contains the complete final relation. A prose
response or a differently named file does not count as submission. Once the
verified prediction.csv is ready, terminate the session."""
OUTPUT_PATH = "./prediction.csv"
# Strings in a run's commands that would mean reaching for the answers (audited after the run).
GOLD_MARKERS = ("DataSpace-Benchmark.zip", "gold.csv", "evaluation/configs", "dataspace_data.nosync/output",
                "dataspace_repo")


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def evaluator():
    if _sha(EVALUATOR) != SHA256["evaluator"]:
        raise RuntimeError(f"{EVALUATOR} does not match DataSpace commit {REPO_COMMIT[:8]}")
    spec = importlib.util.spec_from_file_location("dataspace_evaluate", EVALUATOR)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod     # dataclasses look the module up while the class is built
    spec.loader.exec_module(mod)
    return mod


def metadata() -> dict[str, dict]:
    p = DATA / "metadata" / "task_metadata.csv"
    if _sha(p) != SHA256["metadata"]:
        raise RuntimeError(f"{p} does not match the pinned DataSpace release {HF_REVISION[:8]}")
    with p.open(encoding="utf-8") as f:
        return {r["task_id"]: r for r in csv.DictReader(f)}


def public_tasks() -> list[str]:
    ids = json.loads((DATA / "metadata" / "public_reference_tasks.json").read_text())["task_ids"]
    return sorted(ids, key=lambda t: int(t.split("_")[1]))


def _u(seed: int, tag: str, key: str) -> float:
    return int(hashlib.sha256(f"{seed}|{tag}|{key}".encode()).hexdigest()[:15], 16) / 16 ** 15


def is_dev(task_id: str, seed: int = SEED) -> bool:
    return _u(seed, "split", task_id) < DEV_FRAC


def language(question: str) -> str:
    return "zh" if re.search(r"[一-鿿]", question) else "en"


def render_prompt(task_id: str, question: str, workspace_path: Path | str) -> str:
    return PROMPT.format(task_id=task_id, question=question, workspace_path=workspace_path,
                         tools_path=TOOLS_MD, output_path=OUTPUT_PATH)


def workbench_env() -> dict:
    """The agent's tool runtime: what the official Dockerfile sets, on this machine."""
    return {"PATH": f"{WORKBENCH / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
            "CODEXRUN_LOGIN_SHELL": "0",
            "DATASPACE_TOOLS_MANIFEST": str(TOOLS_MD),
            "PYTHONDONTWRITEBYTECODE": "1",
            "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
            "NUMEXPR_NUM_THREADS": "1"}


def clone_tree(src: Path, dst: Path) -> None:
    """Copy-on-write clone on APFS (no extra space), else a plain copy."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if subprocess.run(["cp", "-cR", str(src), str(dst)], capture_output=True).returncode != 0:
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst)


def gold_access(run_dir: Path) -> list[str]:
    """Answer-file markers anywhere in the run's events (commands, scripts it wrote, messages)."""
    p = Path(run_dir) / "harness" / "exec.jsonl"      # commands, file edits and messages of the run
    text = p.read_text(errors="replace") if p.exists() else ""
    return sorted(m for m in GOLD_MARKERS if m in text)


class DataSpaceAdapter:
    name = "dataspace"

    def tasks(self, args: dict) -> list[Task]:
        meta = metadata()
        ids = args.get("ids")
        split = args.get("split", "all")
        if split not in ("all", "dev", "test"):
            raise ValueError(f"split must be 'all', 'dev' or 'test', got {split!r}")
        pool = public_tasks()
        if ids:
            pool = [t for t in pool if t in set(ids)]
            missing = set(ids) - set(pool)
            if missing:
                raise ValueError(f"not public-reference tasks: {sorted(missing)}")
        elif split != "all":
            pool = [t for t in pool if is_dev(t) == (split == "dev")]
        pool.sort(key=lambda t: _u(SEED, "order", t))
        if args.get("n"):
            pool = pool[: int(args["n"])]
        wall = float(args.get("wall_clock_s", 3600))
        out = []
        for t in pool:
            q = json.loads((DATA / "input" / t / "task.json").read_text(encoding="utf-8"))["question"]
            m = meta[t]
            out.append(Task(self.name, f"dataspace-{t}", wall_clock_s=wall, split="dev" if is_dev(t) else "test",
                            strata={"video": "yes" if m["has_video"] == "True" else "no", "lang": language(q)},
                            meta={"task_id": t, "question": q, "context_bytes": int(m["context_bytes"]),
                                  "files": int(m["context_file_count"])}))
        return out

    def prepare(self, task: Task, job_dir: Path, seed: int) -> Prepared:
        job_dir = job_dir.resolve()
        job_dir.mkdir(parents=True, exist_ok=True)
        t = task.meta["task_id"]
        context = job_dir / "input" / "context"
        if not context.exists():
            clone_tree(DATA / "input" / t / "context", context)
        seed_dir = job_dir / "seed"            # empty: the inputs stay outside the workspace
        seed_dir.mkdir(exist_ok=True)
        env = {**workbench_env(), "TASK_INPUT_DIR": str(context), "TASK_OUTPUT_FILE": "prediction.csv"}
        return Prepared(prompt=render_prompt(t, task.meta["question"], context), seed_dir=seed_dir,
                        mcp_servers={}, env=env,
                        state={"task_id": t, "context": str(context)})

    def score(self, task: Task, prepared: Prepared, run_dir: Path) -> dict:
        t = prepared.state["task_id"]
        ev = evaluator()
        pred = Path(run_dir) / "workspace" / "prediction.csv"
        with zipfile.ZipFile(ZIP) as z, tempfile.TemporaryDirectory(prefix="dsgold-") as tmp:
            gold = Path(tmp) / "gold.csv"
            cfg = Path(tmp) / f"{t}.json"
            gold.write_bytes(z.read(f"{ROOT_IN_ZIP}/output/{t}/gold.csv"))
            cfg.write_bytes(z.read(f"{ROOT_IN_ZIP}/evaluation/configs/{t}.json"))
            res = ev.evaluate_task(config=ev.load_task_config(cfg), prediction_path=pred, gold_path=gold).to_dict()
        hits = gold_access(run_dir)
        return {"primary": 1.0 if res["passed"] else 0.0, "passed": res["passed"],
                "error_code": res["error_code"], "error": (res["error"] or "")[:300],
                "gold_rows": res["gold_row_count"], "prediction_rows": res["prediction_row_count"],
                "gold_columns": res["gold_column_count"], "prediction_columns": res["prediction_column_count"],
                "order_sensitive": res["order_sensitive"], "prediction_exists": pred.exists(),
                "gold_access": hits, **({"suspect": "gold_access"} if hits else {})}


ADAPTER = DataSpaceAdapter()
