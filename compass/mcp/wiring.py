"""MCP wiring for COMPASS base mode: wrap every task server in the tool relay, add `compass`."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def wrap_servers(servers: dict, *, state_dir: Path, workspace: Path) -> dict:
    out = {}
    for name, spec in servers.items():
        s = dict(spec)
        s["args"] = [str(HERE / "tool_relay.py"), "--state", str(state_dir), "--server", name, "--",
                     spec["command"], *spec.get("args", [])]
        s["command"] = sys.executable
        out[name] = s
    out["compass"] = {"command": sys.executable, "args": ["-I", str(HERE / "cdi_server.py")],
                      "env": {"COMPASS_STATE": str(state_dir), "COMPASS_WORKSPACE": str(workspace)}}
    return out
