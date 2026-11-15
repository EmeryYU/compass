"""Codex hooks for COMPASS base mode, written as CODEX_HOME/hooks.json.

  PostToolUse (every call)   structure check + budget notices at 80% and 95% of wall clock
  SessionStart (compact)     a state digest right after each compaction
  Stop                       logs each attempted stop (the C4 stop gate builds on this)
"""
from __future__ import annotations

import json
import shlex
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _cmd(python: str, script: str, state_dir: Path) -> dict:
    return {"type": "command", "timeout": 30,
            "command": " ".join(shlex.quote(x) for x in (python, str(HERE / script), "--state", str(state_dir)))}


def write_hooks(home: Path, *, state_dir: Path, python: str, ablate: set[str]) -> dict:
    hooks: dict = {"PostToolUse": [{"matcher": "*", "hooks": [_cmd(python, "post_tool_use.py", state_dir)]}],
                   "SessionStart": [{"matcher": "compact", "hooks": [_cmd(python, "session_start.py", state_dir)]}],
                   "Stop": [{"hooks": [_cmd(python, "stop.py", state_dir)]}]}
    (Path(home) / "hooks.json").write_text(json.dumps({"hooks": hooks}, indent=1))
    return hooks
