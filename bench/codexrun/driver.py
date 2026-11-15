"""Drives `codex exec --json` for one task: first turn, follow-ups, and "continue" resumes.

A wall-clock watchdog covers the whole run (all invocations together). Events are teed to
harness/exec.jsonl as they arrive; stderr goes to harness/exec.err.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

# "out of credits": the subscription's quota message seen in dev round 6 (2026-11-15); before this it
# was classified "failed" and scored instead of retried.
USAGE_LIMIT_RE = re.compile(r"usage[ _]limit|hit your usage limit|rate_limit_exceeded|out of credits", re.I)
SANDBOX_RE = re.compile(r"sandbox(ing)? (is )?(unavailable|not available)|failed to (create|apply) sandbox|"
                        r"seatbelt", re.I)
# Codex could not start a required MCP server, so the session never began and no model request was
# made: an infrastructure failure, retried by the scheduler, never an agent outcome.
MCP_STARTUP_RE = re.compile(r"required MCP servers failed to initialize|Failed to initialize session", re.I)


@dataclass
class Invocation:
    argv: list[str]
    exit_code: int | None = None
    timed_out: bool = False
    thread_id: str | None = None
    turn_completed: bool = False
    turn_failed: str | None = None
    errors: list[str] = field(default_factory=list)
    last_message: str | None = None
    usage: dict | None = None
    started: float = 0.0
    ended: float = 0.0


def _kill(proc: subprocess.Popen) -> None:
    for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def run_invocation(argv: list[str], *, env: dict, cwd: Path, deadline: float,
                   events_path: Path, err_path: Path) -> Invocation:
    inv = Invocation(argv=argv, started=time.time())
    with open(events_path, "a") as events, open(err_path, "a") as err:
        err.write(f"\n### {time.strftime('%Y-%m-%dT%H:%M:%S')} {' '.join(argv[:3])} …\n")
        err.flush()
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=err, text=True, bufsize=1,
                                start_new_session=True)

        def reader():
            for line in proc.stdout:
                events.write(line)
                events.flush()
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                t = ev.get("type")
                if t == "thread.started":
                    inv.thread_id = ev.get("thread_id")
                elif t == "turn.completed":
                    inv.turn_completed = True
                    inv.usage = ev.get("usage")
                elif t == "turn.failed":
                    inv.turn_failed = (ev.get("error") or {}).get("message", "turn failed")
                elif t == "error":
                    inv.errors.append(ev.get("message", ""))
                elif t == "item.completed":
                    item = ev.get("item") or {}
                    if item.get("type") == "agent_message":
                        inv.last_message = item.get("text")

        rt = threading.Thread(target=reader, daemon=True)
        rt.start()
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                inv.timed_out = True
                _kill(proc)
                break
            try:
                proc.wait(timeout=min(remaining, 1.0))
                break
            except subprocess.TimeoutExpired:
                continue
        rt.join(timeout=10)
        inv.exit_code = proc.returncode
        inv.ended = time.time()
    return inv


def classify(inv: Invocation, err_path: Path) -> tuple[str, str | None]:
    """Map one invocation to ours's exit vocabulary."""
    if inv.timed_out:
        return "timeout", None
    text = " ".join(inv.errors + [inv.turn_failed or ""])
    try:
        text += " " + err_path.read_text()[-20000:]
    except OSError:
        pass
    if inv.turn_completed and inv.exit_code == 0:
        return "completed", None
    if USAGE_LIMIT_RE.search(text):
        return "usage_limit", (inv.turn_failed or "usage limit")
    if SANDBOX_RE.search(text) and not inv.usage:
        return "sandbox_unavailable", inv.turn_failed
    if MCP_STARTUP_RE.search(text) and not inv.usage:
        m = re.search(r"required MCP servers failed to initialize: ([^\n]{0,300})", text)
        return "startup_failed", (m.group(1) if m else "MCP server startup failed")
    if inv.turn_failed:
        return "failed", inv.turn_failed
    return "error", f"codex exec exited with {inv.exit_code}"


def ends_with_question(message: str | None) -> bool:
    """The ADAPT paper resumes with `continue` when a turn ends with a question to the user."""
    if not message:
        return False
    tail = message.strip().splitlines()[-1].strip() if message.strip() else ""
    return tail.endswith("?") or tail.endswith("？")


class Snapshotter:
    """Commits the workspace to a separate git dir (workspace.git) every `every_s` seconds and
    on demand, so answer state can be reconstructed at any time (anytime curves)."""

    def __init__(self, workspace: Path, git_dir: Path, every_s: float = 30.0):
        self.ws, self.gd, self.every = workspace, git_dir, every_s
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._git("init", "-q")
        self.commit("seed")

    def _git(self, *args):
        return subprocess.run(["git", f"--git-dir={self.gd}", f"--work-tree={self.ws}",
                               "-c", "user.name=codexrun", "-c", "user.email=codexrun@localhost",
                               *args], capture_output=True, text=True)

    def commit(self, label: str) -> None:
        with self._lock:
            self._git("add", "-A")
            self._git("commit", "-q", "--allow-empty-message", "-m", label)

    def start(self):
        def loop():
            while not self._stop.wait(self.every):
                self.commit(time.strftime("auto %Y-%m-%dT%H:%M:%S"))
        threading.Thread(target=loop, daemon=True).start()

    def stop(self):
        self._stop.set()
        self.commit("final")
