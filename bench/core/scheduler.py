"""Resumable job queue for experiments (SQLite), with per-benchmark concurrency.

Jobs are (task, method, seed). Order interleaves methods per task, so live-environment drift
cannot favor one method. Outcomes:
  done          the run ended (any agent outcome, including timeout/failed/error) and was scored
  retry         infrastructure trouble: usage_limit, sandbox_unavailable, startup_failed (a required
                MCP server did not start, no model request made), runner crash -> re-queued.
                A usage_limit never uses up an attempt: new starts pause (15 min, doubling up to 2 h)
                and the job is retried until the quota window resets.
                An adapter may also flag a scored run as infrastructure trouble (`score["infra"]`,
                e.g. CompLit when arXiv answered no search at all). Like a usage_limit, that never
                uses up an attempt: new starts pause (same backoff) and the job is retried, up to
                MAX_INFRA_RETRIES times; after that it is `gave_up` (reported, never scored), so a
                long outage cannot turn into scored failures. The flagged folders are kept.
  gave_up       exceeded max attempts (reported, never scored as zero silently)
  unscored      the agent run ended but scoring raised: the run is kept (never re-run, which would
                spend another agent run and let a second draw replace the first) and is scored
                later with `experiment CONFIG --rescore`, from the adapter state saved in the job dir

Disk (optional, per experiment): `min_free_gb` pauses new starts while the results volume has less
free space than that; `prune_codex_db` deletes Codex's own SQLite databases in the run's codex_home
(state, logs, memories, queue, goals and thread history: internal state, empty or a copy of the
session; the rollout jsonl the run record is built from is kept) once a job is scored. Until
2026-11-24 it deleted only thread_history_*.sqlite.
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from . import outcomes
from .methods import Shared, launch
from .task import Adapter, Prepared, Task

INFRA = {"usage_limit", "sandbox_unavailable", "startup_failed"}
MAX_INFRA_RETRIES = 6  # adapter-flagged outages (score["infra"]) of one job at one attempt number

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  key TEXT PRIMARY KEY, experiment TEXT, benchmark TEXT, task_id TEXT, method TEXT, seed INTEGER,
  ord INTEGER, status TEXT, attempts INTEGER DEFAULT 0, run_dir TEXT, exit_reason TEXT,
  score TEXT, error TEXT, updated TEXT)
"""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Scheduler:
    def __init__(self, root: Path, experiment: str, adapter: Adapter, shared: Shared, *,
                 concurrency: int = 4, max_attempts: int = 3, usage_limit_backoff_s: float = 900,
                 min_free_gb: float = 0.0, prune_codex_db: bool = False):
        self.root, self.exp, self.adapter, self.sh = root, experiment, adapter, shared
        self.min_free_gb, self.prune_codex_db = min_free_gb, prune_codex_db
        self.conc, self.max_attempts, self.backoff = concurrency, max_attempts, usage_limit_backoff_s
        root.mkdir(parents=True, exist_ok=True)
        self.db_path = root / "jobs.sqlite"
        self._lock = threading.Lock()
        with self._db() as db:
            db.execute(SCHEMA)
        self.tasks: dict[str, Task] = {}
        self._pause_until = 0.0
        self._backoff_now = usage_limit_backoff_s

    def _db(self):
        db = sqlite3.connect(self.db_path, timeout=60, isolation_level=None)
        db.execute("PRAGMA journal_mode=WAL")
        return db

    @staticmethod
    def key(task: Task, method: str, seed: int) -> str:
        return f"{task.id}|{method}|{seed}"

    def enqueue(self, tasks: list[Task], methods: list[str], seeds: list[int]) -> int:
        n = 0
        with self._db() as db:
            for i, t in enumerate(tasks):
                self.tasks[t.id] = t
                for s in seeds:
                    for j, m in enumerate(methods):
                        ord_ = (i * len(seeds) + seeds.index(s)) * len(methods) + j
                        cur = db.execute("INSERT OR IGNORE INTO jobs (key, experiment, benchmark, task_id, method, "
                                         "seed, ord, status, updated) VALUES (?,?,?,?,?,?,?,?,?)",
                                         (self.key(t, m, s), self.exp, t.benchmark, t.id, m, s, ord_, "pending", now()))
                        n += cur.rowcount
        return n

    def pending(self) -> list[tuple]:
        with self._db() as db:
            return db.execute("SELECT key, task_id, method, seed FROM jobs WHERE status IN ('pending','retry') "
                              "ORDER BY ord").fetchall()

    def _update(self, key: str, **kw):
        kw["updated"] = now()
        cols = ", ".join(f"{k}=?" for k in kw)
        with self._lock, self._db() as db:
            db.execute(f"UPDATE jobs SET {cols} WHERE key=?", (*kw.values(), key))

    def _run_one(self, key: str, task_id: str, method: str, seed: int) -> str:
        while time.time() < self._pause_until:
            time.sleep(min(60, self._pause_until - time.time()))
        self._wait_for_disk(key)
        task = self.tasks[task_id]
        with self._db() as db:
            attempts = db.execute("SELECT attempts FROM jobs WHERE key=?", (key,)).fetchone()[0] + 1
        job_dir = self.root / "jobs" / task.id / f"{method.replace('+', '_')}-s{seed}" / f"attempt{attempts}"
        k = 1
        while job_dir.exists():  # a usage-limit retry keeps its attempt number but needs a fresh folder
            job_dir = job_dir.with_name(f"attempt{attempts}_retry{k}")
            k += 1
        self._update(key, status="running", attempts=attempts)
        try:
            prep = self.adapter.prepare(task, job_dir, seed)
            run_dir, status = launch(method, self.sh, prompt=prep.prompt, seed_dir=prep.seed_dir,
                                     mcp_servers=prep.mcp_servers, wall_clock_s=task.wall_clock_s,
                                     task_id=task.id, job_dir=job_dir, follow_ups=prep.follow_ups,
                                     extra_env=prep.env)
            if run_dir is None:
                raise RuntimeError(f"runner gave no run.json: {status}")
            exit_reason = json.loads((run_dir / "run.json").read_text()).get("exit_reason")
            if exit_reason == "usage_limit":
                with self._lock:
                    self._pause_until = max(self._pause_until, time.time() + self._backoff_now)
                    wait = self._backoff_now
                    self._backoff_now = min(self._backoff_now * 2, 7200)
                self._update(key, status="retry", attempts=attempts - 1, run_dir=str(run_dir), exit_reason=exit_reason)
                return f"{key}: usage_limit -> retry after a {int(wait)} s pause"
            if exit_reason in INFRA:
                st = "retry" if attempts < self.max_attempts else "gave_up"
                self._update(key, status=st, run_dir=str(run_dir), exit_reason=exit_reason)
                return f"{key}: {exit_reason} -> {st}"
            with self._lock:
                self._backoff_now = self.backoff  # quota is flowing again
            (job_dir / "prepared_state.json").write_text(json.dumps(prep.state, default=str))
            try:
                score = self.adapter.score(task, prep, run_dir)
            except Exception as e:
                self._update(key, status="unscored", run_dir=str(run_dir), exit_reason=exit_reason,
                             error=traceback.format_exc()[-4000:])
                return f"{key}: scoring failed {e!r} -> unscored (run kept; use --rescore)"
            score["final_message"] = outcomes.classify_run(run_dir)
            if score.get("infra"):
                retries = k - 1  # earlier folders at this attempt number (outage or quota retries)
                if retries >= MAX_INFRA_RETRIES:
                    self._update(key, status="gave_up", run_dir=str(run_dir), exit_reason=exit_reason,
                                 score=json.dumps(score), error=f"infrastructure outage persisted: {score['infra']}")
                    return f"{key}: {score['infra']} -> gave_up after {retries} outage retries (not scored)"
                with self._lock:
                    self._pause_until = max(self._pause_until, time.time() + self._backoff_now)
                    wait = self._backoff_now
                    self._backoff_now = min(self._backoff_now * 2, 7200)
                self._update(key, status="retry", attempts=attempts - 1, run_dir=str(run_dir),
                             exit_reason=exit_reason, score=json.dumps(score), error=None)
                return f"{key}: {score['infra']} -> retry after a {int(wait)} s pause (no attempt used)"
            self._update(key, status="done", run_dir=str(run_dir), exit_reason=exit_reason,
                         score=json.dumps(score), error=None)
            if self.prune_codex_db:
                prune_codex_db(run_dir)
            return f"{key}: {exit_reason} score={score.get('primary')}"
        except Exception as e:  # infrastructure/adapter failure, not an agent outcome
            st = "retry" if attempts < self.max_attempts else "gave_up"
            self._update(key, status=st, error=traceback.format_exc()[-4000:])
            return f"{key}: harness error {e!r} -> {st}"

    def free_gb(self) -> float:
        return shutil.disk_usage(self.root).free / 2 ** 30

    def _wait_for_disk(self, key: str) -> None:
        warned = False
        while self.min_free_gb and self.free_gb() < self.min_free_gb:
            if not warned:
                print(f"{key}: waiting, {self.free_gb():.1f} GiB free < min_free_gb {self.min_free_gb}", flush=True)
                warned = True
            time.sleep(300)

    def rescore(self, log=print) -> None:
        """Score the kept runs of 'unscored' jobs (run dir = <job_dir>/runs/<id>)."""
        with self._db() as db:
            rows = db.execute("SELECT key, task_id, run_dir, exit_reason FROM jobs WHERE status='unscored' "
                              "AND experiment=? ORDER BY ord", (self.exp,)).fetchall()
        for key, task_id, run_dir, exit_reason in rows:
            run_dir = Path(run_dir)
            job_dir = run_dir.parent.parent
            state = json.loads((job_dir / "prepared_state.json").read_text())
            prep = Prepared(prompt="", seed_dir=None, mcp_servers={}, state=state)
            try:
                score = self.adapter.score(self.tasks[task_id], prep, run_dir)
            except Exception as e:
                self._update(key, error=traceback.format_exc()[-4000:])
                log(f"{key}: rescoring failed {e!r} (still unscored)")
                continue
            score["final_message"] = outcomes.classify_run(run_dir)
            score["rescored"] = job_dir.name
            self._update(key, status="done", score=json.dumps(score), error=None)
            log(f"{key}: rescored {job_dir.name} ({exit_reason}) score={score.get('primary')}")

    def run(self, log=print) -> None:
        while True:
            jobs = self.pending()
            if not jobs:
                return
            with ThreadPoolExecutor(max_workers=self.conc) as pool:
                futs = [pool.submit(self._run_one, *j) for j in jobs]
                for f in as_completed(futs):
                    log(f.result())

    def results(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT task_id, method, seed, status, attempts, exit_reason, score, run_dir, error "
                              "FROM jobs ORDER BY ord").fetchall()
        out = []
        for r in rows:
            d = dict(zip(("task_id", "method", "seed", "status", "attempts", "exit_reason", "score", "run_dir",
                          "error"), r))
            d["score"] = json.loads(d["score"]) if d["score"] else None
            d["task"] = self.tasks.get(d["task_id"])
            out.append(d)
        return out


def prune_codex_db(run_dir: Path) -> int:
    """Delete Codex's own *.sqlite(-wal/-shm/-journal) files directly in run_dir/harness/codex_home
    (not below it: sessions/ holds the rollout). Returns bytes freed."""
    freed = 0
    for f in (Path(run_dir) / "harness" / "codex_home").glob("*.sqlite*"):
        if f.is_file() and not f.is_symlink() and re.search(r"\.sqlite(-wal|-shm|-journal)?$", f.name):
            freed += f.stat().st_size
            f.unlink()
    return freed
