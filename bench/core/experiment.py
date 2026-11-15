"""Runs one experiment described by a TOML file.

  python3 -m bench.core.experiment configs/experiments/e0_loca.toml [--dry-run] [--summary]

TOML keys:
  name, benchmark, methods = [...], seeds = [...], concurrency, max_attempts, out_dir (optional)
  [shared]          model, reasoning_effort, context_window, lane
  [benchmark_args]  passed to the adapter's tasks()
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import tomllib
from collections import defaultdict
from pathlib import Path

from .methods import PROJECT, Shared
from .scheduler import Scheduler


def load_adapter(name: str):
    mod = importlib.import_module(f"bench.adapters.{name}")
    return mod.ADAPTER


def summarize(results: list[dict]) -> str:
    by = defaultdict(list)
    for r in results:
        if r["status"] == "done":
            t = r["task"]
            stratum = ",".join(f"{k}={v}" for k, v in sorted((t.strata if t else {}).items()))
            by[(r["method"], stratum)].append(r)
    lines = ["method | stratum | n | mean primary | exit reasons"]
    for (m, s), rs in sorted(by.items()):
        prim = [r["score"]["primary"] for r in rs if r["score"] and r["score"].get("primary") is not None]
        exits = defaultdict(int)
        for r in rs:
            exits[r["exit_reason"]] += 1
        mean = sum(prim) / len(prim) if prim else float("nan")
        lines.append(f"{m} | {s} | {len(rs)} | {mean:.3f} | {dict(exits)}")
    pend = defaultdict(int)
    for r in results:
        if r["status"] != "done":
            pend[r["status"]] += 1
    if pend:
        lines.append(f"not done: {dict(pend)}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bench.core.experiment")
    ap.add_argument("config", type=Path)
    ap.add_argument("--dry-run", action="store_true", help="list jobs, run nothing")
    ap.add_argument("--summary", action="store_true", help="print results so far, run nothing")
    ap.add_argument("--rescore", action="store_true", help="score the kept runs of 'unscored' jobs, run nothing")
    a = ap.parse_args(argv)
    cfg = tomllib.loads(a.config.read_text())
    adapter = load_adapter(cfg["benchmark"])
    tasks = adapter.tasks(cfg.get("benchmark_args", {}))
    out = Path(cfg.get("out_dir") or PROJECT / "results" / cfg["name"])
    sch = Scheduler(out, cfg["name"], adapter, Shared(**cfg.get("shared", {})),
                    concurrency=cfg.get("concurrency", 4), max_attempts=cfg.get("max_attempts", 3),
                    min_free_gb=cfg.get("min_free_gb", 0.0), prune_codex_db=cfg.get("prune_codex_db", False))
    added = sch.enqueue(tasks, cfg["methods"], cfg.get("seeds", [1]))
    print(f"{cfg['name']}: {len(tasks)} tasks x {len(cfg['methods'])} methods x {len(cfg.get('seeds', [1]))} seeds; "
          f"{added} new jobs; {len(sch.pending())} pending; results in {out}")
    if a.dry_run:
        for j in sch.pending()[:50]:
            print("  ", j[0])
        return 0
    if a.rescore:
        sch.rescore()
    elif not a.summary:
        sch.run()
    res = sch.results()
    (out / "results.json").write_text(json.dumps([{k: v for k, v in r.items() if k != "task"} for r in res], indent=1))
    print(summarize(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
