#!/usr/bin/env python3
"""EvoCode-Bench screening on local Docker.

The agent (ours / Codex) runs on this Mac. Each cell (task x arm x repeat) gets its own
container built from the task's official Dockerfile; the agent reaches it only through one
MCP tool, `bash`. When the agent's MCP connection for a round closes, the container is
committed to an image, and that image is graded later in a fresh container with the round's
tests mounted. Tests and reference solutions are never visible to the agent.

    screen.py list                     tasks, oracle status, finished cells
    screen.py oracle TASK [TASK ...]   check the environment with the reference solutions
    screen.py run TASK ARM [--rep N]   one cell: run the agent, then grade every round
    screen.py grade TASK ARM [--rep N] grade (again) from saved round images
    screen.py screen [TASK ...]        every task x screening arm that is not done yet
    screen.py clean TASK               delete the task's Docker images

No third-party packages; Python 3.10+.
"""
import argparse
import json
import os
import re
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get("EVOSCREEN_CACHE", Path.home() / ".cache/evocode-screen"))
DATA = CACHE / "dataset"
# Run data lives outside ~/Desktop: iCloud syncs Desktop and was seen dropping lines appended
# to a log there mid-run. Only small result files are written next to the scripts.
RUNS = Path(os.environ.get("EVOSCREEN_RUNS", Path.home() / "evocode-screen-runs"))
OURS_ROOT = RUNS / "ours-166c433f-darwin-arm64"  # beside codex_isolated.sh, which looks for it there
CFG = json.loads((HERE / "tasks.json").read_text())

# arm -> (harness, context window). codex-shipped is production Codex; codex is the prototype.
ARMS = {
    "C-full": ("codex-shipped", 272000),
    "C-48": ("codex-shipped", 48000),
    "C-24": ("codex-shipped", 24000),
    "A-full": ("codex", 272000),
    "A-48": ("codex", 48000),
    "A-24": ("codex", 24000),
    # Emery's runner (the COMPASS repository), on the same Codex binary and wrapper as the arms above.
    "P-48": ("compass-full", 48000),   # COMPASS, all components
    "P-full": ("compass-full", 272000),
    # COMPASS plus request eviction (the roadmap's P+): requests of earlier rounds leave the window and
    # stay readable from COMPASS's store.
    "PE-48": ("compass-full+evict", 48000),
    # PE-48 plus standing rules: the pointer that replaces an evicted request keeps the sentences of it
    # that stay in force (where to work, how to build).
    "PER-48": ("compass-full+evict,rules", 48000),
    # The standing rules and the list of earlier requests go into one block that every model request
    # carries, so they no longer depend on Codex still sending the evicted message (PER-48 lost them on
    # data13 when Codex dropped request 1 from its own history).
    "PS-48": ("compass-full+evict,block", 48000),
    # Standalone request management on the COMPASS proxy, with PT-48 as the passthrough control.
    "RM-48": ("compass-passthrough+evict,block", 48000),
    "PT-48": ("compass-passthrough", 48000),
    "RMI-48": ("compass-passthrough+evict,block,index", 48000),
    "RMS-48": ("compass-passthrough+evict,block", 48000),
    "CR-48": ("codexrun", 48000),      # the COMPASS repository's own production-Codex baseline, as a control
    # Production Codex with one added sentence in every round's prompt (PERSIST below). Control for
    # "works until the request is done", which COMPASS's instructions also cause.
    "CS-full": ("codex-shipped", 272000),
    "CS-48": ("codex-shipped", 48000),
    "CN-48": ("codex-shipped", 48000),
}
PERSIST_ARMS = {"CS-full", "CS-48", "RMS-48"}
# Production Codex with the execution-environment note (NOTE below) at the end of every round's
# request, not only the first. Control for "standing rules are lost": the simplest fix a harness
# could make when it knows which rule matters. It does nothing about stale requests filling the window.
NOTE_ARMS = {"CN-48"}
# Time limit of a run, per round. 600 was never reached by the Codex or prototype arms (longest:
# 112 of 130 minutes). COMPASS runs longer, so its runs set this higher; launch.json records it.
WALL_S_PER_ROUND = int(os.environ.get("EVOSCREEN_WALL_S_PER_ROUND", 600))
PERSIST = ("\n\nDo not end your turn until every feature and fix this request asks for is implemented "
           "in /app and you have built and tested it.")
# COMPASS is run from the checkout this file is in (bench/evocode/ of its repository).
COMPASS_ROOT = Path(os.environ.get("COMPASS_ROOT", HERE.parents[1]))
COMPASS_PYTHON = os.environ.get("COMPASS_PYTHON") or shutil.which("python3.12") or "python3.12"

NOTE = (
    "\n\nExecution environment: The project is in /app in a persistent Linux container. Use the "
    "terminal MCP bash tool for all project file reads, edits, builds and tests. Your local "
    "workspace is separate and can hold working notes/data structures. Each terminal command "
    "starts in /app; the container's files persist across commands and user requests. No private "
    "grading feedback is available. Local Python for notes is "
    "/Library/Frameworks/Python.framework/Versions/3.10/bin/python3."
)


def die(msg):
    sys.exit(f"error: {msg}")


def docker(*args, check=True, **kw):
    kw.setdefault("stdout", subprocess.PIPE)
    kw.setdefault("stderr", subprocess.PIPE)
    p = subprocess.run(["docker", *args], text=True, **kw)
    if check and p.returncode != 0:
        die(f"docker {' '.join(args[:3])} failed:\n{(p.stderr or p.stdout or '').strip()[-2000:]}")
    return p


def task(short):
    """Static facts about one task, read from the dataset."""
    if short not in CFG["tasks"]:
        die(f"unknown task '{short}'; known: {', '.join(CFG['tasks'])}")
    spec = dict(CFG["tasks"][short])
    root = DATA / spec["id"]
    if not root.is_dir():
        die(f"dataset not found at {root}; see README (extract evocodebench_wotraj.tar.zst)")
    toml = (root / "task.toml").read_text()
    rounds = re.findall(r'^\[\[steps\]\]\s*\nname\s*=\s*"([^"]+)"', toml, re.M)
    assert rounds and all((root / "steps" / r / "tests/test.sh").exists() for r in rounds), short

    def num(section, key, default):
        m = re.search(rf"^\[{section}\][^\[]*?^{key}\s*=\s*([\d.]+)", toml, re.M | re.S)
        return float(m.group(1)) if m else default

    spec.update(
        short=short, root=root, rounds=rounds,
        platform=spec.get("platform", "linux/arm64"),
        cpus=str(int(num("environment", "cpus", 1))),
        memory=f"{int(num('environment', 'memory_mb', 4096))}m",
        verifier_timeout=num("verifier", "timeout_sec", 1800),
        image=f"evoscreen/{short}:env",
    )
    return spec


# ---------------------------------------------------------------- environment


def build(t):
    """Build the task's official image. On arm64 the Go download is switched to the arm64
    tarball so builds run natively; set "platform": "linux/amd64" in tasks.json to emulate."""
    ctx = CACHE / "build" / t["short"]
    shutil.rmtree(ctx, ignore_errors=True)
    shutil.copytree(t["root"] / "environment", ctx)
    if t["platform"] == "linux/arm64":
        f = ctx / "Dockerfile"
        f.write_text(f.read_text().replace("linux-amd64", "linux-arm64"))
    print(f"[build] {t['short']} ({t['platform']}) ...", flush=True)
    docker("build", "--platform", t["platform"], "-t", t["image"], str(ctx), stdout=None, stderr=None)


MIN_FREE_GB = 1.5


def docker_alive():
    return docker("ps", "-q", check=False).returncode == 0


def set_aside(cell, why):
    """Move a cell whose run cannot be trusted out of cells/, so it is neither summarized nor skipped."""
    dest = RUNS / "invalid" / f"{cell.t['short']}-{cell.label}-{time.strftime('%Y%m%dT%H%M%S')}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(cell.dir), str(dest))
    (dest / "INVALID.txt").write_text(why + "\n")
    return dest


def docker_free_gb(image):
    """Free space on the Docker VM disk, where round snapshots are stored."""
    out = docker("run", "--rm", image, "df", "-Pk", "/").stdout.strip().splitlines()[-1].split()
    return int(out[3]) / 1e6


def start_container(t, name):
    docker("rm", "-f", name, check=False)
    docker("run", "-d", "--name", name, "--platform", t["platform"], "--cpus", t["cpus"],
           "--memory", t["memory"], "-w", "/app", t["image"], "sleep", "infinity")


def exec_bash(container, command, limit):
    """Run one command in /app. The in-container `timeout` kills it at the limit."""
    start = time.time()
    try:
        p = subprocess.run(
            ["docker", "exec", "-i", "-w", "/app", container, "timeout", "-k", "5", str(limit), "bash", "-c", command],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=limit + 30)
        code, out = p.returncode, p.stdout
    except subprocess.TimeoutExpired as e:
        code, out = 124, e.stdout or b""
    text = out.decode("utf-8", "replace")
    if len(text) > 1_000_000:
        text = text[:1_000_000] + "\n[output cut at 1,000,000 characters]"
    return {"exit_code": code, "timeout": code == 124, "output": text, "seconds": round(time.time() - start, 2)}


def grade(t, image, rnd, out):
    """Run one round's original test.sh against a committed image, in a fresh container."""
    shutil.rmtree(out, ignore_errors=True)
    (out / "logs").mkdir(parents=True)
    name = "evoscreen-grade-" + uuid.uuid4().hex[:10]
    args = ["docker", "run", "--rm", "--name", name, "--platform", t["platform"], "--cpus", t["cpus"],
            "--memory", t["memory"], "-v", f"{t['root'] / 'steps' / rnd / 'tests'}:/tests:ro",
            "-v", f"{out / 'logs'}:/logs", "-w", "/app"]
    if not t.get("grade_network"):
        args += ["--network", "none"]
    start, timed_out = time.time(), False
    with (out / "test.log").open("wb") as log:
        try:
            code = subprocess.run(args + [image, "bash", "/tests/test.sh"], stdout=log, stderr=subprocess.STDOUT,
                                  timeout=t["verifier_timeout"]).returncode
        except subprocess.TimeoutExpired:
            docker("kill", name, check=False)
            code, timed_out = None, True
    reward_file = out / "logs/verifier/reward.txt"
    by_origin = {}
    for line in (out / "test.log").read_text(errors="replace").splitlines():
        if line.startswith("CASE_RESULT "):
            kv = dict(re.findall(r'(\w+)=("[^"]*"|\S+)', line))
            tally = by_origin.setdefault(kv.get("origin_step", "?"), [0, 0])
            tally[0] += kv.get("status") == "success"
            tally[1] += 1
    return {
        "round": rnd, "image": image,
        "reward": float(reward_file.read_text().strip()) if reward_file.exists() else None,
        "exit_code": code, "timeout": timed_out, "seconds": round(time.time() - start, 1),
        "passed": sum(v[0] for v in by_origin.values()), "total": sum(v[1] for v in by_origin.values()),
        "by_origin": by_origin,  # origin_step -> [passed, total]
    }


def oracle(short):
    """The environment is usable only if the reference solutions pass every round in it."""
    t = task(short)
    build(t)
    out = RUNS / "oracle" / short
    report = {"task": short, "id": t["id"], "platform": t["platform"], "rounds": []}
    report["starter_round1"] = grade(t, t["image"], t["rounds"][0], out / "starter")
    name = f"evoscreen-oracle-{short}"
    start_container(t, name)
    try:
        for rnd in t["rounds"]:
            docker("cp", str(t["root"] / "steps" / rnd / "solution"), f"{name}:/solution")
            solve = exec_bash(name, "bash /solution/solve.sh", 900)
            docker("exec", name, "rm", "-rf", "/solution")
            image = f"evoscreen/{short}:oracle-{rnd}"
            docker("commit", name, image)
            row = grade(t, image, rnd, out / rnd)
            docker("rmi", "-f", image, check=False)
            row["solve_exit"] = solve["exit_code"]
            if solve["exit_code"] != 0:
                row["solve_tail"] = solve["output"][-1500:]
            report["rounds"].append(row)
            print(f"[oracle] {short} {rnd}: reward={row['reward']} cases={row['passed']}/{row['total']} "
                  f"({row['seconds']}s)", flush=True)
    finally:
        docker("rm", "-f", name, check=False)
    report["passed"] = (all(r["reward"] == 1.0 for r in report["rounds"])
                        and report["starter_round1"]["reward"] != 1.0)
    (HERE / "oracle").mkdir(exist_ok=True)
    (HERE / "oracle" / f"{short}.json").write_text(json.dumps(report, indent=2))
    print(f"[oracle] {short}: {'PASSED' if report['passed'] else 'FAILED'} "
          f"(starter round-1 reward={report['starter_round1']['reward']})")
    return report["passed"]


def oracle_passed(short):
    f = HERE / "oracle" / f"{short}.json"
    return f.exists() and json.loads(f.read_text()).get("passed") is True


# ---------------------------------------------------------------- one cell


class Cell:
    def __init__(self, short, arm, rep):
        if arm not in ARMS:
            die(f"unknown arm '{arm}'; known: {', '.join(ARMS)}")
        self.t, self.arm, self.rep = task(short), arm, rep
        self.harness, self.window = ARMS[arm]
        self.external = self.harness == "codexrun" or self.harness.startswith("compass")  # run from COMPASS_ROOT
        self.label = f"{arm}-r{rep}"
        self.dir = RUNS / "cells" / short / self.label
        self.container = f"evoscreen-{short}-{self.label}"
        self.turn = threading.Condition()  # orders the MCP connections of this cell
        self.open_conns = []

    def image(self, conn):
        return f"evoscreen/{self.t['short']}:{self.label.lower()}-c{conn}"

    def run_dir(self):
        runs = sorted((self.dir / "runs").glob("*/run.json"))
        return runs[-1].parent if runs else None


def serve(cell):
    """MCP `bash` server for one cell. mcp_relay.py (spawned by Codex) connects here, so the
    round snapshot is taken when the connection drops, however the client process ended."""
    limit = CFG["bash_timeout_s"]
    tool = {"name": "bash", "description":
            "Run a shell command in /app in the persistent Linux task container. Use this tool for all "
            f"project reads, edits, builds and tests. Each command starts in /app; files persist. "
            f"Commands have a {limit}-second limit.",
            "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}},
                            "required": ["command"], "additionalProperties": False}}
    mcp = cell.dir / "mcp"
    mcp.mkdir(parents=True, exist_ok=True)

    def client_gone(sock):
        try:
            return sock.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT) == b""
        except BlockingIOError:
            return False
        except OSError:
            return True

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.rfile.readline(100)  # slot name sent by mcp_relay.py
            conn, commands = str(time.time_ns()), []
            with cell.turn:
                cell.open_conns.append(conn)
            try:
                for line in self.rfile:
                    req = json.loads(line)
                    rid, method = req.get("id"), req.get("method")
                    if rid is None:
                        continue  # notification
                    if method == "initialize":
                        result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                                  "serverInfo": {"name": "evocode-terminal", "version": "2"}}
                    elif method == "ping":
                        result = {}
                    elif method == "tools/list":
                        result = {"tools": [tool]}
                    elif method == "tools/call" and req["params"].get("name") == "bash" and \
                            not isinstance((req["params"].get("arguments") or {}).get("command"), str):
                        # A call with the wrong argument shape gets a tool error, like any MCP server
                        # would return. It runs nothing and is not counted as a command.
                        result = {"content": [{"type": "text", "text":
                                  "Invalid arguments: the bash tool takes exactly one string argument, `command`."}],
                                  "isError": True}
                    elif method == "tools/call" and req["params"].get("name") == "bash":
                        command = req["params"]["arguments"]["command"]
                        # Commands run one at a time, and only after every earlier connection has
                        # finished and been snapshotted. The handshake above never waits, because
                        # Codex gives a new connection only 30 s to initialise.
                        with cell.turn:
                            cell.turn.wait_for(lambda: cell.open_conns[0] == conn)
                        if client_gone(self.connection):
                            break  # Codex already ended this round; do not run what it left queued
                        commands.append(command)
                        r = exec_bash(cell.container, command, limit)
                        with (mcp / "calls.jsonl").open("a") as f:
                            f.write(json.dumps({"conn": conn, "call": len(commands), "time": time.time(),
                                                "command": command, "exit_code": r["exit_code"],
                                                "timeout": r["timeout"], "seconds": r["seconds"],
                                                "output_chars": len(r["output"])}) + "\n")
                        text = json.dumps({k: r[k] for k in ("exit_code", "timeout", "output")}, ensure_ascii=False)
                        result = {"content": [{"type": "text", "text": text}], "isError": False}
                    else:
                        err = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Unknown method"}}
                        self.wfile.write((json.dumps(err) + "\n").encode())
                        self.wfile.flush()
                        continue
                    self.wfile.write((json.dumps({"jsonrpc": "2.0", "id": rid, "result": result}) + "\n").encode())
                    self.wfile.flush()
            except (ConnectionError, json.JSONDecodeError):
                pass
            finally:
                with cell.turn:  # snapshot in arrival order, before any later connection may run
                    cell.turn.wait_for(lambda: cell.open_conns[0] == conn)
                if commands:
                    snap = docker("commit", cell.container, cell.image(conn), check=False)
                    record = {"conn": conn, "calls": len(commands), "closed": time.time(),
                              "image": cell.image(conn), "commands": commands}
                    if snap.returncode != 0:  # e.g. the Docker disk is full: this round cannot be graded
                        record["commit_error"] = (snap.stderr or "").strip()[-500:]
                        print(f"  SNAPSHOT FAILED for connection {conn}: {record['commit_error']}", flush=True)
                    with (mcp / "connections.jsonl").open("a") as f:
                        f.write(json.dumps(record) + "\n")
                with cell.turn:
                    cell.open_conns.remove(conn)
                    cell.turn.notify_all()

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True
        allow_reuse_address = True

    server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def launch_command(cell, port):
    t = cell.t
    prompts = [(t["root"] / "steps" / r / "instruction.md").read_text() for r in t["rounds"]]
    if cell.arm in PERSIST_ARMS:
        prompts = [p + PERSIST for p in prompts]
    mcp_file = cell.dir / "mcp.json"
    mcp_file.write_text(json.dumps({"terminal": {"command": sys.executable,
                                                 "args": [str(HERE / "mcp_relay.py"), str(port), "cell"]}}, indent=2))
    if cell.external:
        # Same flags as `ours run`. --no-continue: this runner would otherwise answer a closing
        # question with an extra "continue" turn, and rounds are matched to turns one to one.
        cmd = [COMPASS_PYTHON, "-m", "compass" if cell.harness.startswith("compass") else "bench.codexrun", "run"]
        if cell.harness.startswith("compass"):
            mode, _, enable = cell.harness.split("-", 1)[1].partition("+")
            cmd += ["--mode", mode] + (["--enable", enable] if enable else [])
        cmd += ["--no-continue", "--model", CFG["model"]]
    else:
        cmd = [str(OURS_ROOT / "ours"), "run", "--harness", cell.harness, "--model", CFG["model"]]
    cmd += ["--context-window", str(cell.window), "--reasoning-effort", CFG["reasoning_effort"],
            "--lane", "subscription", "--prompt", prompts[0] + NOTE,
            "--task", f"{t['short']}-{cell.label}", "--mcp-servers", str(mcp_file),
            "--wall-clock-s", str(max(3600, WALL_S_PER_ROUND * len(prompts))),
            "--runs-root", str(cell.dir / "runs"), "--codex-bin", str(RUNS / "codex_isolated.sh")]
    for p in prompts[1:]:
        cmd += ["--follow-up", p + (NOTE if cell.arm in NOTE_ARMS else "")]
    return cmd


def run(short, arm, rep, force=False, dry=False, no_grade=False):
    cell = Cell(short, arm, rep)
    if not (OURS_ROOT / "ours").exists():
        die(f"{OURS_ROOT} is missing. Restore it:\n"
            f"  cp -R ~/Downloads/ours-166c433f-darwin-arm64 {RUNS}/ && "
            f"/usr/bin/xattr -dr com.apple.quarantine {OURS_ROOT}")
    if cell.external and not (COMPASS_ROOT / "compass" / "cli.py").exists():
        die(f"arm {arm} needs the COMPASS repository at {COMPASS_ROOT} (or set COMPASS_ROOT): "
            f"git clone https://github.com/EmeryYU/compass {COMPASS_ROOT}")
    if not oracle_passed(short) and not force:
        die(f"'{short}' has no passing oracle check; run: screen.py oracle {short}")
    if cell.run_dir() and not dry:
        die(f"{cell.dir} already holds a run; delete the folder to run this cell again")
    if dry:
        cell.dir.mkdir(parents=True, exist_ok=True)
        cmd = launch_command(cell, 0)
        shown = [a if len(a) < 100 else f"<{len(a)} chars>" for a in cmd]
        print(f"[dry-run] {short} {cell.label}: {len(cell.t['rounds'])} rounds\n  " + " ".join(shown))
        (cell.dir / "mcp.json").unlink()
        if not any(cell.dir.iterdir()):
            cell.dir.rmdir()
        return
    # The Codex wrapper must sit above the run folders, with codex-code-mode-host beside it.
    RUNS.mkdir(parents=True, exist_ok=True)
    shutil.copy2(HERE / "codex_isolated.sh", RUNS / "codex_isolated.sh")
    host = RUNS / "codex-code-mode-host"
    target = OURS_ROOT / "codex/bin/codex-code-mode-host"
    if not host.exists() or host.resolve() != target.resolve():
        host.unlink(missing_ok=True)
        host.symlink_to(target)
    cell.dir.mkdir(parents=True, exist_ok=True)
    if docker("image", "inspect", cell.t["image"], check=False).returncode != 0:
        build(cell.t)
    free = docker_free_gb(cell.t["image"])
    if free < MIN_FREE_GB:
        die(f"Docker's disk has {free:.1f} GB free, below {MIN_FREE_GB} GB; round snapshots would fail. "
            f"Free space (docker system df) before running {short} {cell.label}.")
    start_container(cell.t, cell.container)
    server = serve(cell)
    cmd = launch_command(cell, server.server_address[1])
    env, proxy, docker_died = dict(os.environ), None, False
    try:
        if cell.harness in ("codex-shipped", "codexrun"):  # record every model request of the baseline too
            capture = cell.dir / "capture"
            proxy = subprocess.Popen([sys.executable, str(HERE / "capture_proxy.py"), "--output", str(capture)],
                                     stdout=subprocess.DEVNULL)
            for _ in range(100):
                if (capture / "ready.json").exists():
                    break
                if proxy.poll() is not None:
                    die("capture proxy failed to start")
                time.sleep(0.1)
            env["BASELINE_CAPTURE_URL"] = f"http://127.0.0.1:{json.loads((capture / 'ready.json').read_text())['port']}"
        (cell.dir / "launch.json").write_text(json.dumps({
            "task": short, "arm": arm, "rep": rep, "harness": cell.harness, "context_window": cell.window,
            "prompt_suffix_every_round": PERSIST if arm in PERSIST_ARMS else None,
            "note_every_round": arm in NOTE_ARMS,
            "wall_clock_s": max(3600, WALL_S_PER_ROUND * len(cell.t["rounds"])),
            "model": CFG["model"], "reasoning_effort": CFG["reasoning_effort"],
            "bash_timeout_s": CFG["bash_timeout_s"], "platform": cell.t["platform"],
            "started": time.time(), "command": cmd,
            **({"compass_commit": subprocess.run(["git", "-C", str(COMPASS_ROOT), "rev-parse", "HEAD"],
                                                 capture_output=True, text=True).stdout.strip(),
                "compass_dirty": bool(subprocess.run(["git", "-C", str(COMPASS_ROOT), "status", "--porcelain"],
                                                     capture_output=True, text=True).stdout.strip())}
               if cell.external else {})}, indent=2))
        print(f"[run] {short} {cell.label}: {len(cell.t['rounds'])} rounds, {cell.harness}, window {cell.window}", flush=True)
        ours = subprocess.Popen(cmd, env=env, start_new_session=True,
                                cwd=COMPASS_ROOT if cell.external else None)
        # The runners take --wall-clock-s, but `ours` did not stop at it (data9 A-48-r2: 348 minutes
        # with a 180-minute limit, two rounds of repeated compaction). So the limit is also enforced
        # here, 5 minutes later, to leave a runner that does honor it time to finish by itself.
        hard_stop = time.time() + max(3600, WALL_S_PER_ROUND * len(cell.t["rounds"])) + 300
        while True:
            try:
                code = ours.wait(timeout=15)
                break
            except subprocess.TimeoutExpired:
                over = time.time() > hard_stop
                if over or not docker_alive():  # Docker gone: every command would fail from here on
                    docker_died = not over
                    print("[run] time limit passed; stopping the run" if over else
                          "[run] Docker stopped answering; stopping the run", flush=True)
                    os.killpg(ours.pid, signal.SIGTERM)
                    try:
                        code = ours.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        os.killpg(ours.pid, signal.SIGKILL)
                        code = ours.wait()
                    break
        print(f"[run] ours exited with {code}", flush=True)
    finally:
        if proxy is not None:
            proxy.terminate()
            proxy.wait(timeout=10)
        with cell.turn:  # let the last round's snapshot finish
            cell.turn.wait_for(lambda: not cell.open_conns, timeout=CFG["bash_timeout_s"] + 120)
        server.shutdown()
        docker("rm", "-f", cell.container, check=False)
    if docker_died or not docker_alive():
        dest = set_aside(cell, "Docker stopped during this run; the rounds after that point are not the agent's work.")
        die(f"Docker stopped during {short} {cell.label}. The run was moved to {dest} and is not scored. "
            f"Start Docker Desktop and run the command again.")
    if cell.run_dir() is None:  # ours never started a run: leave nothing behind that looks like a cell
        shutil.rmtree(cell.dir)
        die("ours did not start a run (see its message above); nothing was recorded")
    if not no_grade:
        grade_cell(cell)


def map_rounds(cell):
    """Decide which committed image is the end state of each round, by matching the commands
    Codex logged per turn against the commands the container actually ran, in order."""
    run_dir = cell.run_dir()
    if run_dir is None:
        die(f"no run in {cell.dir}")
    # Per turn: (commands Codex started, how many it saw complete, how many tool calls failed).
    # Calls without a string `command` never reach the container, so they are left out on both sides.
    turns, started, completed, failed = [], [], 0, 0
    for line in (run_dir / "harness/exec.jsonl").read_text().splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        item = e.get("item", {})
        bash = item.get("type") == "mcp_tool_call" and item.get("tool") == "bash"
        command = (item.get("arguments") or {}).get("command") if bash else None
        if e.get("type") == "turn.started":
            started, completed, failed = [], 0, 0
        elif e.get("type") == "item.started" and isinstance(command, str):
            started.append(command)
        elif e.get("type") == "item.completed" and bash and item.get("status") == "failed":
            failed += 1
        elif e.get("type") == "item.completed" and isinstance(command, str):
            completed += 1
        elif e.get("type") == "turn.completed":
            turns.append((started, completed, failed))
            started, completed, failed = [], 0, 0
    if len(turns) > len(cell.t["rounds"]):  # e.g. a runner inserted a turn of its own
        die(f"{cell.dir}: Codex logged {len(turns)} turns for {len(cell.t['rounds'])} rounds; "
            f"rounds cannot be matched to turns one to one")
    conns = [json.loads(l) for l in (cell.dir / "mcp/connections.jsonl").read_text().splitlines()] \
        if (cell.dir / "mcp/connections.jsonl").exists() else []
    rows, cursor, last = [], 0, cell.t["image"]
    for i, rnd in enumerate(cell.t["rounds"]):
        if i >= len(turns):
            rows.append({"round": rnd, "image": None, "mapped": "not-run"})
            continue
        began, done, tool_failures = turns[i]
        # The connection that ran this round: its commands are the ones Codex started, in order.
        # It may stop short of the last ones only if Codex never saw those complete.
        hit = next((k for k in range(cursor, len(conns))
                    if done <= len(conns[k]["commands"]) and conns[k]["commands"] == began[:len(conns[k]["commands"])]), None)
        if hit is not None:
            cursor, last = hit + 1, conns[hit]["image"]
            rows.append({"round": rnd, "image": last, "mapped": "exact", "calls": len(conns[hit]["commands"])})
        elif done == 0:
            rows.append({"round": rnd, "image": last, "mapped": "no-calls"})
        else:
            rows.append({"round": rnd, "image": None, "mapped": "mismatch", "calls": done})
        if tool_failures:  # the agent lost tool calls in this round: its score is not a fair one
            rows[-1]["tool_failures"] = tool_failures
    (cell.dir / "rounds.json").write_text(json.dumps(rows, indent=2))
    return rows


def grade_cell(cell, keep_images=False):
    if not docker_alive():
        die("Docker is not running; nothing was graded")
    conns = cell.dir / "mcp/connections.jsonl"
    if not conns.exists():      # the agent never opened the terminal tool, e.g. its first model request was refused
        die(f"{cell.t['short']} {cell.label} ran no command in the container; nothing to grade "
            f"(see the run's exit_detail in runs/*/run.json)")
    failed = [c["conn"] for c in map(json.loads, conns.read_text().splitlines()) if "commit_error" in c]
    if failed:
        die(f"{len(failed)} round snapshot(s) of {cell.t['short']} {cell.label} failed "
            f"(see mcp/connections.jsonl); this cell cannot be scored")
    rows = map_rounds(cell)
    scores = []
    for row in rows:
        if row["image"] is None:
            scores.append({**row, "reward": None})
            print(f"[grade] {row['round']}: {row['mapped']}", flush=True)
            continue
        out = cell.dir / "grade" / row["round"]
        s = {**row, **grade(cell.t, row["image"], row["round"], out)}
        with (out / "app.tar.gz").open("wb") as f:  # keep each round's /app for the audit
            subprocess.run(["docker", "run", "--rm", "--platform", cell.t["platform"], row["image"],
                            "tar", "-C", "/", "-czf", "-", "app"], stdout=f, stderr=subprocess.DEVNULL)
        scores.append(s)
        print(f"[grade] {row['round']}: reward={s['reward']} cases={s['passed']}/{s['total']}", flush=True)
    (cell.dir / "scores.json").write_text(json.dumps(scores, indent=2))
    bad = [r["round"] for r in rows if r["mapped"] == "mismatch"]
    if bad:
        print(f"[grade] WARNING: no trustworthy snapshot for {bad}; these rounds have no score. "
              f"Images are kept for inspection.")
    elif not keep_images:
        for image in {c["image"] for c in [json.loads(l) for l in
                      (cell.dir / "mcp/connections.jsonl").read_text().splitlines()]}:
            docker("rmi", "-f", image, check=False)
    return scores


# ---------------------------------------------------------------- CLI


def cmd_list(_):
    for short in CFG["tasks"]:
        t = task(short)
        cells = sorted(p.parent.name for p in (RUNS / "cells" / short).glob("*/scores.json"))
        print(f"{short:10} {len(t['rounds']):2} rounds  oracle={'ok' if oracle_passed(short) else '--':2}  "
              f"graded cells: {', '.join(cells) or '-'}")


def cmd_screen(a):
    for arm in a.arms or []:
        if arm not in ARMS:
            die(f"unknown arm '{arm}'; known: {', '.join(ARMS)}")
    todo = [(s, arm) for s in (a.tasks or list(CFG["tasks"])) for arm in (a.arms or CFG["screen_arms"])
            if not (RUNS / "cells" / s / f"{arm}-r{a.rep}" / "scores.json").exists()]
    print(f"{len(todo)} cells to run: " + ", ".join(f"{s}/{arm}" for s, arm in todo))
    for s, arm in todo:
        run(s, arm, a.rep, dry=a.dry_run)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    p = sub.add_parser("oracle"); p.add_argument("tasks", nargs="+")
    for name in ("run", "grade"):
        p = sub.add_parser(name)
        p.add_argument("task"); p.add_argument("arm"); p.add_argument("--rep", type=int, default=1)
        if name == "run":
            p.add_argument("--force", action="store_true", help="run without a passing oracle check")
            p.add_argument("--dry-run", action="store_true"); p.add_argument("--no-grade", action="store_true")
        else:
            p.add_argument("--keep-images", action="store_true")
    p = sub.add_parser("screen"); p.add_argument("tasks", nargs="*")
    p.add_argument("--rep", type=int, default=1); p.add_argument("--dry-run", action="store_true")
    p.add_argument("--arms", nargs="+", help=f"arms to run instead of {CFG['screen_arms']}")
    p = sub.add_parser("clean"); p.add_argument("task")
    a = ap.parse_args()
    if a.cmd == "list":
        cmd_list(a)
    elif a.cmd == "oracle":
        results = {s: oracle(s) for s in a.tasks}
        sys.exit(0 if all(results.values()) else 1)
    elif a.cmd == "run":
        run(a.task, a.arm, a.rep, force=a.force, dry=a.dry_run, no_grade=a.no_grade)
    elif a.cmd == "grade":
        grade_cell(Cell(a.task, a.arm, a.rep), keep_images=a.keep_images)
    elif a.cmd == "screen":
        cmd_screen(a)
    elif a.cmd == "clean":
        images = docker("images", "-q", f"evoscreen/{a.task}").stdout.split()
        if images:
            docker("rmi", "-f", *sorted(set(images)), check=False)
        print(f"removed {len(set(images))} image(s) of {a.task}")


if __name__ == "__main__":
    main()
