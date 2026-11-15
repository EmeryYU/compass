"""LOCA-bench helper. Runs inside LOCA's own venv (third_party/LOCA-bench/.venv), never in the
harness's Python, because it imports LOCA's `gem` package.

  python loca_helper.py materialize --scale 8k --name ABTestingS2LEnv --state 0 --task-dir T
      -> builds the environment in T and prints JSON {prompt, servers, checks}
  python loca_helper.py score --scale 8k --name ABTestingS2LEnv --state 0 --task-dir T
      -> runs LOCA's own evaluator on the on-disk state and prints JSON {reward, success, info}

Servers are LOCA's own stdio configs (gem.tools.mcp_server.config_loader) with every command made
absolute (no reliance on PATH, npx or uvx). The agent workspace is the placeholder @@AW@@, which
loca_launch.py fills in at server start with the harness's real workspace.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path

LOCA = Path(__file__).resolve().parents[2] / "third_party" / "LOCA-bench"
TOOLCHAIN = LOCA.parent / "toolchain"
VENV = LOCA / ".venv"
NODE_BIN = TOOLCHAIN / "node-v24.22.3-darwin-arm64" / "bin"
NPM_MCP = TOOLCHAIN / "npm-mcp" / "node_modules"
UV_DIR = TOOLCHAIN / "uv"
SHIMS = Path(__file__).resolve().parent / "loca_shims"
AW = "@@AW@@"
# `gem` normally comes from the venv's editable-install .pth file. Python skips a .pth file that
# carries the macOS "hidden" flag, and iCloud Drive (this project is under ~/Desktop) set that flag
# mid-run once, so `import gem` failed in every scorer after that. Same position as the .pth entry.
if str(LOCA) not in sys.path:
    sys.path.append(str(LOCA))
# LOCA's evaluators run as their own subprocesses (`python evaluation/main.py`, environment copied
# from this process) and import `mcp_convert` / `gem`; the sys.path entry above does not reach them.
# PYTHONPATH does, and it cannot be hidden. (The flag came back: 40 dev-round-4 scorings failed
# with "No module named 'mcp_convert'", as did 20 dev-round-1 rescorings.) No name in LOCA's root
# shadows an installed package.
if str(LOCA) not in os.environ.get("PYTHONPATH", "").split(os.pathsep):
    os.environ["PYTHONPATH"] = os.pathsep.join(x for x in (str(LOCA), os.environ.get("PYTHONPATH")) if x)


def server_env() -> dict:
    return {
        "PATH": os.pathsep.join([str(VENV / "bin"), str(NODE_BIN), str(UV_DIR), "/usr/bin", "/bin",
                                 "/usr/sbin", "/sbin"]),
        "VIRTUAL_ENV": str(VENV), "LOCA_QUIET": "1", "PYTHONPATH": str(LOCA / "mcp_convert"),
        "UV_CACHE_DIR": str(TOOLCHAIN / "uv-cache"), "UV_PYTHON_INSTALL_DIR": str(TOOLCHAIN / "python"),
        "HOME": os.environ.get("HOME", ""),
    }


def entry(scale: str, name: str, state: int) -> dict:
    cfgs = json.loads((LOCA / "task-configs" / f"final_{scale}_set_config.json").read_text())["configurations"]
    matches = [e for e in cfgs if e["name"] == name]
    return matches[state]


def env_class(e: dict):
    mod, cls = e["env_class"].rsplit(".", 1)
    return importlib.import_module(mod), getattr(importlib.import_module(mod), cls)


def absolutize(name: str, spec: dict) -> dict:
    cmd, args = spec["command"], list(spec.get("args", []))
    env = dict(server_env(), **{k: str(v) for k, v in (spec.get("env") or {}).items()})
    if cmd == "python":
        cmd = str(VENV / "bin" / "python")
    elif cmd == "uv" and args[:1] == ["--directory"] and "run" in args:
        i = args.index("run")
        rest = args[i + 1:]
        if rest[:1] == ["python"]:
            rest = rest[1:]
        cmd, args = str(VENV / "bin" / "python"), rest
    elif cmd == "npx":
        pkg, args = args[0], args[1:]
        cmd, args = str(NODE_BIN / "node"), [str(NPM_MCP / pkg / "dist" / "index.js")] + args
    elif cmd == "uvx":
        tool, args = args[0], args[1:]
        cmd = str(VENV / "bin" / tool)
    elif not os.path.isabs(cmd) and (VENV / "bin" / cmd).exists():
        cmd = str(VENV / "bin" / cmd)
    # Upstream config quirks (see the LOCA study): unsubstituted {workspace_path}; terminal's
    # ALLOWED_DIR silently reset to ".".
    args = [a.replace("{workspace_path}", AW) for a in args]
    if "ALLOWED_DIR" in env:
        env["ALLOWED_DIR"] = AW
    return {"command": cmd, "args": args, "env": env}


def materialize(a) -> dict:
    e = entry(a.scale, a.name, a.state)
    T = Path(a.task_dir).resolve()
    T.parent.mkdir(parents=True, exist_ok=True)
    # Some environments shell out to a bare `pip` during setup; the shim keeps that from touching
    # any global Python (LOCA's venv already has the packages they ask for).
    os.environ["PATH"] = os.pathsep.join([str(SHIMS), str(VENV / "bin"), str(UV_DIR), str(NODE_BIN),
                                          os.environ.get("PATH", "")])
    os.environ.update(UV_CACHE_DIR=str(TOOLCHAIN / "uv-cache"), UV_PYTHON_INSTALL_DIR=str(TOOLCHAIN / "python"),
                      LOCA_QUIET="1")
    _, Env = env_class(e)
    env = Env(task_dir=str(T), **e["env_params"])
    prompt = env._get_instructions()
    from gem.tools.mcp_server.config_loader import build_server_config
    servers = {}
    for name, s in e["mcp_servers"].items():
        if not s.get("enabled", True):
            continue
        params = {k: (v.replace("{task_workspace}", str(T)).replace("{agent_workspace}", AW)
                      if isinstance(v, str) else v) for k, v in (s.get("params") or {}).items()}
        params.update(task_workspace=str(T), agent_workspace=AW)
        for n, spec in build_server_config(s["type"], params, server_name=name).items():
            servers[n] = absolutize(n, spec)
    checks = {
        "env_log_tail": (T / "logs" / "env.log").read_text()[-1500:] if (T / "logs" / "env.log").exists() else None,
        "groundtruth_files": sum(1 for _ in (T / "groundtruth_workspace").rglob("*")) if (T / "groundtruth_workspace").exists() else 0,
        "local_db_files": sum(1 for _ in (T / "local_db").rglob("*")) if (T / "local_db").exists() else 0,
        "agent_workspace_files": sum(1 for _ in (T / "agent_workspace").rglob("*")) if (T / "agent_workspace").exists() else 0,
    }
    return {"prompt": prompt, "servers": servers, "env_params": e["env_params"], "checks": checks}


def score(a) -> dict:
    """Constructing an env normally wipes and regenerates task_dir. Here the wipe and the reset are
    disabled, so the evaluator sees the on-disk state the agent left."""
    e = entry(a.scale, a.name, a.state)
    _, Env = env_class(e)
    # Patch the module that *defines* the class: one config (UpdateMaterialInventory) names the
    # class through its package, whose namespace does not hold the module's nfs_safe_rmtree.
    mod = sys.modules[Env.__module__]
    # Some evaluators import sibling modules by bare name (e.g. canvas_arrange_exam's check_local
    # does `from helper import …`); LOCA's normal flow has the env folder on sys.path by then.
    sys.path.insert(0, str(Path(mod.__file__).resolve().parent))
    if not hasattr(mod, "nfs_safe_rmtree"):
        raise SystemExit(f"loca_helper: {Env.__module__} has no nfs_safe_rmtree; refusing to construct "
                         f"(it would wipe the task directory)")
    mod.nfs_safe_rmtree = lambda *x, **k: None
    Env.reset = lambda self, *x, **k: (self._get_instructions(), {})
    env = Env(task_dir=str(Path(a.task_dir).resolve()), **e["env_params"])
    out = env.step("claim_done")
    reward, info = out[1], out[-1]
    return {"reward": float(reward), "success": bool(float(reward) == 1.0),
            "info": json.loads(json.dumps(info, default=str))}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["materialize", "score"])
    ap.add_argument("--scale", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--state", type=int, required=True)
    ap.add_argument("--task-dir", required=True)
    ap.add_argument("--out", required=True, help="write the JSON result here")
    a = ap.parse_args()
    res = materialize(a) if a.cmd == "materialize" else score(a)
    Path(a.out).write_text(json.dumps(res, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
