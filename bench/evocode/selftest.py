#!/usr/bin/env python3
"""End-to-end check of the run path without any model call.

Plays the agent's part by hand: talks MCP to the cell server through mcp_relay.py, one
connection per round, applying the reference solution of minicc rounds 1 and 2. Then writes
the exec.jsonl that Codex would have written and lets screen.py map and grade the rounds.
Expected: both rounds reward 1.0, then a deliberately broken round 3 scoring below 1.0, and a\nhung command in round 4 that must not block or contaminate round 5.
"""
import json
import shutil
import subprocess
import sys
import time

import screen

cell = screen.Cell("minicc", "C-48", 99)  # rep 99 = selftest; never a real cell
shutil.rmtree(cell.dir, ignore_errors=True)
run_dir = cell.dir / "runs" / "selftest"
(run_dir / "harness").mkdir(parents=True)
(run_dir / "run.json").write_text("{}")
screen.start_container(cell.t, cell.container)
server = screen.serve(cell)
port = server.server_address[1]


def one_round(commands):
    """One MCP connection, like one Codex turn."""
    p = subprocess.Popen([sys.executable, str(screen.HERE / "mcp_relay.py"), str(port), "cell"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def rpc(i, method, params=None):
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n")
        p.stdin.flush()
        return json.loads(p.stdout.readline())

    t0 = time.time()
    assert rpc(1, "initialize")["result"]["serverInfo"]["name"] == "evocode-terminal"
    handshake_seconds.append(time.time() - t0)
    assert rpc(2, "tools/list")["result"]["tools"][0]["name"] == "bash"
    # A call with the wrong argument names must get a tool error and leave the connection usable.
    bad = rpc(3, "tools/call", {"name": "bash", "arguments": {"cmd": "pwd", "workdir": "/app"}})
    assert bad["result"]["isError"] is True, bad
    malformed.append({"type": "mcp_tool_call", "tool": "bash", "arguments": {"cmd": "pwd", "workdir": "/app"}})
    outputs = []
    for n, c in enumerate(commands):
        r = rpc(10 + n, "tools/call", {"name": "bash", "arguments": {"command": c}})
        outputs.append(json.loads(r["result"]["content"][0]["text"]))
    p.stdin.close()
    p.wait(timeout=30)
    return outputs


events = []
handshake_seconds = []
malformed = []  # the malformed call of each round, as Codex would log it
plan = [("round-1", True), ("round-2", True), ("round-3", False)]
try:
    for rnd, solve in plan:
        events.append({"type": "turn.started"})
        if solve:
            # out of band: put the reference delta where the hand-played "agent" can run it
            screen.docker("cp", str(cell.t["root"] / "steps" / rnd / "solution"), f"{cell.container}:/solution")
            commands = ["pwd", "bash /solution/solve.sh > /dev/null 2>&1; echo solved=$?", "rm -rf /solution; make 2>&1 | tail -1"]
        else:
            commands = ["sleep 100", "echo broken > /app/Makefile"]  # a timeout, then break the build
        outs = one_round(commands)
        bad = malformed[-1]
        events += [{"type": "item.started", "item": bad}, {"type": "item.completed", "item": bad}]
        for c, out in zip(commands, outs):
            item = {"type": "mcp_tool_call", "tool": "bash", "arguments": {"command": c}}
            events += [{"type": "item.started", "item": item}, {"type": "item.completed", "item": item}]
            print(f"  {rnd} $ {c[:50]:50} -> exit {out['exit_code']} timeout={out['timeout']} {out['output'].strip()[-40:]!r}")
        events.append({"type": "turn.completed"})

    # Round 4: a command hangs and the client walks away mid-call (Codex's own tool timeout).
    # Round 5's connection must still initialise at once, and run only after round 4 is snapshotted.
    hang = subprocess.Popen([sys.executable, str(screen.HERE / "mcp_relay.py"), str(port), "cell"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    hang.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                 "params": {"name": "bash", "arguments": {"command": "sleep 100"}}}) + "\n")
    hang.stdin.flush()
    time.sleep(2)
    hang.kill()
    item = {"type": "mcp_tool_call", "tool": "bash", "arguments": {"command": "sleep 100"}}
    events += [{"type": "turn.started"}, {"type": "item.started", "item": item}, {"type": "turn.completed"}]
    t0 = time.time()
    out = one_round(["echo round5"])
    waited = time.time() - t0
    assert handshake_seconds[-1] < 5, handshake_seconds
    assert out[0]["output"].strip() == "round5" and waited > 20, (out, waited)
    print(f"  round-5 handshake {handshake_seconds[-1]:.2f}s, first command waited {waited:.0f}s for round 4 to finish")
    item = {"type": "mcp_tool_call", "tool": "bash", "arguments": {"command": "echo round5"}}
    events += [{"type": "turn.started"}, {"type": "item.started", "item": item}, {"type": "item.completed", "item": item}, {"type": "turn.completed"}]
finally:
    with cell.turn:
        cell.turn.wait_for(lambda: not cell.open_conns, timeout=120)
    server.shutdown()
    screen.docker("rm", "-f", cell.container, check=False)

(run_dir / "harness/exec.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n")
scores = screen.grade_cell(cell)
got = [(s["round"], s["mapped"], s["reward"]) for s in scores]
print(got[:4])
assert [g[1] for g in got[:5]] == ["exact"] * 5 and [g[1] for g in got[5:]] == ["not-run"] * 3, got
assert got[0][2] == 1.0 and got[1][2] == 1.0 and got[2][2] == 0.0, got
left = [t for t in screen.docker("images", "--format", "{{.Tag}}", "evoscreen/minicc").stdout.split() if "r99" in t]
assert not left, f"round images not cleaned up: {left}"
assert (cell.dir / "grade/round-2/app.tar.gz").stat().st_size > 1000
shutil.rmtree(cell.dir)
print("SELFTEST PASSED")
