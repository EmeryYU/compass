"""bench.baselines: one task on production Codex with an academic context manager, as the ADAPT
paper's baselines (App. C.2).

  python3 -m bench.baselines run --method clm|scroll --model gpt-6-luna --context-window 48000 \
      --prompt "…" --seed my_task/ --mcp-servers tools.json --wall-clock-s 3600 --runs-root runs

All codexrun flags apply (same names as `ours run`); the run folder has the same layout. Both
methods run with Codex's code-only mode off: CLM's protocol edits its context file with the shell
tool, and Scroll brings its own programmatic tool calling (a persistent Python kernel).
"""
from __future__ import annotations

import sys
from pathlib import Path

from bench.codexrun import cli as codexrun_cli

METHODS = ("clm", "scroll")


def python_for(method: str) -> str:
    """The interpreter that runs a baseline: third_party/baselines_venv, which adds tiktoken (CLM's
    token counter) to the standard library the harness otherwise uses."""
    if method == "scroll":
        from .scroll import python_executable
        return python_executable()
    venv = Path(__file__).resolve().parents[2] / "third_party" / "baselines_venv" / "bin" / "python"
    return str(venv) if venv.exists() else sys.executable


def make_layer(method: str, a):
    if method == "clm":
        from .clm import ClmLayer
        return ClmLayer(login=a.codex_login)
    if method == "scroll":
        from .scroll import ScrollLayer
        return ScrollLayer(login=a.codex_login, model=a.model)
    raise SystemExit(f"bench.baselines: unknown method {method!r} (choose from {', '.join(METHODS)})")


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    method = None
    if "--method" in argv:
        i = argv.index("--method")
        method = argv[i + 1]
        del argv[i:i + 2]
    a = codexrun_cli.parse(argv)
    if a.cmd != "run":
        return codexrun_cli.main(argv)
    if method not in METHODS:
        raise SystemExit(f"bench.baselines: --method {method!r}; choose from {', '.join(METHODS)}")
    a.no_code_only = True
    return codexrun_cli.run(a, layer=make_layer(method, a))


if __name__ == "__main__":
    raise SystemExit(main())
