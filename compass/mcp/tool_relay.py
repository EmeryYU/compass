#!/usr/bin/env python3
"""COMPASS tool relay: python3 tool_relay.py --state DIR --server NAME -- COMMAND [ARGS...]

Sits between Codex and one task MCP server. Requests pass through unchanged. For each
tools/call result it (1) stores the FULL result in the COMPASS store before Codex truncates
anything, and (2) appends one extra text item naming the stored address and size. The original
content items are left untouched, so programs that parse content[0] keep working.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from compass.store.store import Store, value_of_tool_result  # noqa: E402


def main() -> int:
    argv = sys.argv[1:]
    i = argv.index("--")
    opts, cmd = argv[:i], argv[i + 1:]
    state = Path(opts[opts.index("--state") + 1])
    server = opts[opts.index("--server") + 1]
    store = Store(state)
    pending: dict = {}
    lock = threading.Lock()
    child = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None)

    def upstream():
        for line in sys.stdin.buffer:
            try:
                msg = json.loads(line)
                if isinstance(msg, dict) and msg.get("method") == "tools/call" and "id" in msg:
                    p = msg.get("params") or {}
                    with lock:
                        pending[json.dumps(msg["id"])] = (p.get("name"), p.get("arguments") or {})
            except (ValueError, UnicodeDecodeError):
                pass
            child.stdin.write(line)
            child.stdin.flush()
        child.stdin.close()

    threading.Thread(target=upstream, daemon=True).start()
    for line in child.stdout:
        out = line
        try:
            msg = json.loads(line)
            if isinstance(msg, dict) and "id" in msg and isinstance(msg.get("result"), dict):
                with lock:
                    req = pending.pop(json.dumps(msg["id"]), None)
                res = msg["result"]
                if req and not res.get("isError"):
                    tool, args = req
                    info = store.put_tool_result(server, tool, args, value_of_tool_result(res))
                    note = (f"[compass] full result stored at {info['address']} (~{info['tokens']} tokens); "
                            f"read it with mcp__compass__ref, list stored data with mcp__compass__ls")
                    res.setdefault("content", []).append({"type": "text", "text": note})
                    out = (json.dumps(msg) + "\n").encode()
        except Exception as e:  # never break the task tool because of the store
            sys.stderr.write(f"compass tool_relay: {e!r}\n")
        sys.stdout.buffer.write(out)
        sys.stdout.buffer.flush()
    return child.wait()


if __name__ == "__main__":
    sys.exit(main())
