"""Extension points for a context-management layer on top of codexrun.

Production Codex uses `Layer()` itself: every hook is a no-op, so the baseline is unchanged.
COMPASS (compass/runner) subclasses it to add its model proxy, developer instructions,
compaction prompt, hooks, extra MCP servers and timeout finalization. The host harness is the
same official Codex binary either way.
"""
from __future__ import annotations

from pathlib import Path


class Layer:
    name = "codex-production"
    runner = "codexrun"
    compaction = "remote (built-in OpenAI provider)"

    def transform_servers(self, servers: dict, *, run_dir: Path, workspace: Path) -> dict:
        """Called before the Codex config is built; may wrap or add MCP servers."""
        return servers

    def configure(self, conf: dict, *, home: Path, run_dir: Path, workspace: Path) -> None:
        """Called after the production config is built; may add keys (provider, hooks, ...)."""

    def env(self) -> dict:
        return {}

    def exec_args(self) -> list[str]:
        return []

    def start(self, *, run_dir: Path, workspace: Path, deadline: float) -> None:
        """Called just before Codex starts (e.g. start a proxy)."""

    def stop(self) -> None:
        """Called after the last Codex invocation ends, whatever the outcome."""

    def fallback_answer(self, *, run_dir: Path, workspace: Path, status: str) -> str | None:
        """An answer to record when the run did not complete (e.g. a rendered answer view)."""
        return None

    def record(self) -> dict:
        """Extra fields for run.json["layer"]."""
        return {}
