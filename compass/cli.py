"""compass: one task on Codex 0.159 (the same official binary as production Codex) with the
COMPASS context-management layer.

  python3 -m compass run --model gpt-6-luna --context-window 48000 --prompt "…" --seed my_task/ \
      --mcp-servers tools.json --wall-clock-s 3600 --runs-root runs [--mode full|base|passthrough] [--ablate X,Y] [--enable evict[,rules|,block[,index]]]

All codexrun flags apply (same names as `ours run`); the run folder has the same layout.
"""
from __future__ import annotations

import sys

from bench.codexrun import cli as codexrun_cli

from .runner.layer import CompassLayer


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    mode, ablate, enable = "full", set(), set()
    for flag in ("--mode", "--ablate", "--enable"):
        if flag in argv:
            i = argv.index(flag)
            val = argv[i + 1]
            del argv[i:i + 2]
            if flag == "--mode":
                mode = val
            elif flag == "--ablate":
                ablate = {x for x in val.split(",") if x}
            else:
                enable = {x for x in val.split(",") if x}
    a = codexrun_cli.parse(argv)
    if a.cmd != "run":
        return codexrun_cli.main(argv)
    return codexrun_cli.run(a, layer=CompassLayer(mode=mode, login=a.codex_login, ablate=ablate,
                                                   task=a.prompt, model=a.model, enable=enable,
                                                   prompts=[a.prompt, *a.follow_up]))


if __name__ == "__main__":
    raise SystemExit(main())
