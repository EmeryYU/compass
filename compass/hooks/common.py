"""Shared helpers for COMPASS hook scripts (each runs as a short-lived process per event)."""
from __future__ import annotations

import fcntl
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def args_state() -> Path:
    a = sys.argv[1:]
    return Path(a[a.index("--state") + 1])


def read_event() -> dict:
    try:
        return json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return {}


def update_json(path: Path, fn) -> dict:
    """Read-modify-write a small JSON file under an exclusive lock (hooks may run concurrently)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path) + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        d = json.loads(path.read_text()) if path.exists() else {}
        d = fn(d) or d
        path.write_text(json.dumps(d))
        return d


def log(state: Path, event: str, **kw) -> None:
    with open(state / "hooks.log.jsonl", "a") as f:
        f.write(json.dumps({"t": time.time(), "event": event, **kw}) + "\n")


def emit(event_name: str, context: str | None) -> None:
    if context:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": event_name, "additionalContext": context}}))


def config(state: Path) -> dict:
    """<state>/config.json, written by the layer: mode, ablations, policy thresholds."""
    p = state / "config.json"
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except ValueError:
        return {}


def emit_stop_block(reason: str) -> None:
    """Codex Stop hook protocol: block this stop; `reason` becomes the agent's next input."""
    print(json.dumps({"decision": "block", "reason": reason}))
