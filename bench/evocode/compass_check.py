#!/usr/bin/env python3
"""Wiring check for the COMPASS arms, without any model call.

Plays one Codex turn by hand through COMPASS's tool relay (the process COMPASS puts between Codex
and every task server), then through mcp_relay.py to the cell's container. Checks that commands
run in the container, that a malformed call gets a tool error, what the relay adds to a result,
and that the round snapshot is taken when the turn's connection closes.
"""
import json
import shutil
import subprocess
import sys
import time

import screen

cell = screen.Cell("minicc", "P-48", 98)  # rep 98 = wiring check; never a real cell
shutil.rmtree(cell.dir, ignore_errors=True)
state = cell.dir / "compass_state"
state.mkdir(parents=True)
screen.start_container(cell.t, cell.container)
server = screen.serve(cell)
port = server.server_address[1]
# The same chain a COMPASS run puts in Codex's config: the runner's logging relay, then COMPASS's
# tool relay, then our mcp_relay.py.
relay = [screen.COMPASS_PYTHON, "-I", str(screen.COMPASS_ROOT / "bench/codexrun/mcp_log_relay.py"),
         str(cell.dir / "mcp_log" / "terminal"), "--",
         screen.COMPASS_PYTHON, str(screen.COMPASS_ROOT / "compass/mcp/tool_relay.py"), "--state", str(state),
         "--server", "terminal", "--", sys.executable, str(screen.HERE / "mcp_relay.py"), str(port), "cell"]
try:
    p = subprocess.Popen(relay, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def rpc(i, method, params=None):
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n")
        p.stdin.flush()
        return json.loads(p.stdout.readline())

    assert rpc(1, "initialize")["result"]["serverInfo"]["name"] == "evocode-terminal"
    tools = rpc(2, "tools/list")["result"]["tools"]
    assert [t["name"] for t in tools] == ["bash"], tools
    r = rpc(3, "tools/call", {"name": "bash", "arguments": {"command": "echo wired > /app/WIRING; cat /app/WIRING; pwd"}})
    items = r["result"]["content"]
    first = json.loads(items[0]["text"])
    assert first["exit_code"] == 0 and first["output"].split() == ["wired", "/app"], first
    print(f"  command ran in the container: {first['output'].split()}")
    print(f"  result items: {len(items)}; added by the COMPASS relay: {[i['text'][:120] for i in items[1:]]}")
    bad = rpc(4, "tools/call", {"name": "bash", "arguments": {"cmd": "pwd"}})
    assert bad["result"]["isError"] is True, bad
    print("  malformed call: tool error returned, connection still open")
    t0 = time.time()
    p.stdin.close()
    p.wait(timeout=30)
    with cell.turn:
        cell.turn.wait_for(lambda: not cell.open_conns, timeout=120)
    conns = [json.loads(l) for l in (cell.dir / "mcp/connections.jsonl").read_text().splitlines()]
    assert len(conns) == 1 and conns[0]["calls"] == 1 and "commit_error" not in conns[0], conns
    out = screen.docker("run", "--rm", "--platform", cell.t["platform"], conns[0]["image"], "cat", "/app/WIRING").stdout.strip()
    assert out == "wired", out
    print(f"  snapshot taken {time.time() - t0:.1f}s after the turn closed; it holds the file the command wrote")
finally:
    server.shutdown()
    screen.docker("rm", "-f", cell.container, check=False)
    for tag in screen.docker("images", "--format", "{{.Repository}}:{{.Tag}}", "evoscreen/minicc").stdout.split():
        if "r98" in tag:
            screen.docker("rmi", "-f", tag, check=False)
    shutil.rmtree(cell.dir, ignore_errors=True)
print("COMPASS WIRING CHECK PASSED")
