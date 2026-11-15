#!/usr/bin/env python3
"""Transparent stdio MCP relay: python3 mcp_log_relay.py LOG_DIR -- COMMAND [ARGS...]

Forwards every byte between Codex and the real MCP server unchanged, so the agent sees exactly
the same tools and results. On the side, it logs each tools/call request with its FULL result
(before Codex truncates anything) to LOG_DIR/calls.jsonl. It is used only for analysis, e.g.
the "available but omitted" gold-coverage metric.

MCP over stdio is newline-delimited JSON-RPC, so the relay works line by line. Lines that do
not parse are forwarded untouched and not logged.
"""
import json
import os
import subprocess
import sys
import threading
import time


def main() -> int:
    if len(sys.argv) < 4 or sys.argv[2] != "--":
        print("usage: mcp_log_relay.py LOG_DIR -- COMMAND [ARGS...]", file=sys.stderr)
        return 2
    log_dir, cmd = sys.argv[1], sys.argv[3:]
    os.makedirs(log_dir, exist_ok=True)
    log = open(os.path.join(log_dir, "calls.jsonl"), "a", buffering=1)
    lock = threading.Lock()
    pending: dict = {}  # request id -> (ts, tool, arguments)

    child = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None)

    def upstream():  # Codex -> server
        for line in sys.stdin.buffer:
            try:
                msg = json.loads(line)
                if isinstance(msg, dict) and msg.get("method") == "tools/call" and "id" in msg:
                    p = msg.get("params") or {}
                    with lock:
                        pending[json.dumps(msg["id"])] = (time.time(), p.get("name"), p.get("arguments"))
            except (ValueError, UnicodeDecodeError):
                pass
            child.stdin.write(line)
            child.stdin.flush()
        child.stdin.close()

    threading.Thread(target=upstream, daemon=True).start()

    for line in child.stdout:  # server -> Codex
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
        try:
            msg = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(msg, dict) and "id" in msg and ("result" in msg or "error" in msg):
            with lock:
                req = pending.pop(json.dumps(msg["id"]), None)
            if req:
                ts, tool, args = req
                log.write(json.dumps({"ts": ts, "ts_end": time.time(), "id": msg["id"], "tool": tool,
                                      "arguments": args, "result": msg.get("result"),
                                      "error": msg.get("error")}) + "\n")
    return child.wait()


if __name__ == "__main__":
    sys.exit(main())
