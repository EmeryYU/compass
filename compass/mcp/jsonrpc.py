"""A minimal stdio MCP server loop (newline-delimited JSON-RPC), no SDK dependency."""
from __future__ import annotations

import json
import sys
import traceback


def serve(name: str, version: str, tools: list[dict], call) -> None:
    """tools: MCP tool descriptors; call(name, arguments) -> str (text result) or raises."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:
            continue
        try:
            if method == "initialize":
                result = {"protocolVersion": (msg.get("params") or {}).get("protocolVersion", "2025-06-18"),
                          "capabilities": {"tools": {}}, "serverInfo": {"name": name, "version": version}}
            elif method == "tools/list":
                result = {"tools": tools}
            elif method == "tools/call":
                p = msg.get("params") or {}
                try:
                    text = call(p.get("name"), p.get("arguments") or {})
                    result = {"content": [{"type": "text", "text": text}], "isError": False}
                except Exception as e:
                    result = {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True}
            elif method == "ping":
                result = {}
            else:
                raise ValueError(f"unsupported method {method}")
            out = {"jsonrpc": "2.0", "id": mid, "result": result}
        except Exception as e:
            out = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e),
                                                         "data": traceback.format_exc()[-500:]}}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()
