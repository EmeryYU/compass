"""Benchmark-neutral task description and the adapter protocol.

An adapter turns benchmark items into Tasks, materializes a fresh environment for each run
(`prepare`), and scores a finished run (`score`). Methods never see adapter internals: they get
only a prompt, an optional seed directory, and a JSON map of stdio MCP servers.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass
class Task:
    benchmark: str
    id: str                      # unique within the benchmark, filesystem-safe
    wall_clock_s: float = 3600.0
    split: str = "test"          # "dev" or "test"
    strata: dict = field(default_factory=dict)   # e.g. {"scale": "256k", "task_class": "ABTesting"}
    meta: dict = field(default_factory=dict)     # adapter-private data


@dataclass
class Prepared:
    """What one run needs. Created fresh per (task, method, seed) under the job directory."""
    prompt: str
    seed_dir: Path | None
    mcp_servers: dict            # {name: {command, args, env}}
    follow_ups: list[str] = field(default_factory=list)
    state: dict = field(default_factory=dict)    # adapter-private, passed back to score()
    # Extra environment for the agent process, the same for every method: e.g. a benchmark's tool
    # runtime first on PATH (DataSpace's Data Workbench). The agent's shell inherits it.
    env: dict = field(default_factory=dict)


class Adapter(Protocol):
    name: str

    def tasks(self, args: dict) -> list[Task]: ...

    def prepare(self, task: Task, job_dir: Path, seed: int) -> Prepared: ...

    def score(self, task: Task, prepared: Prepared, run_dir: Path) -> dict: ...
