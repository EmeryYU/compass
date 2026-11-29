#!/usr/bin/env python3
"""Run the bundled Codex with the EvoCode workspace permissions."""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROTOTYPE = ROOT / "ours-166c433f-darwin-arm64"
CODEX = PROTOTYPE / "codex" / "bin" / "codex"
READ_BOUNDARY = "# INTEGRATION READ BOUNDARY"
REPLACED_SETTINGS = ("sandbox_mode =", "default_permissions =", 'model_provider = "capture"', "approval_policy =")


def configure(home: Path) -> None:
    config = home / "config.toml"
    original = config.read_text() if config.exists() else ""
    original, _, _ = original.partition(READ_BOUNDARY)
    settings = "\n".join(line for line in original.splitlines() if not line.startswith(REPLACED_SETTINGS))
    settings = f'''approval_policy = "on-request"
default_permissions = "integration"
{settings}
{READ_BOUNDARY}
[permissions.integration]
extends = ":workspace"
[permissions.integration.filesystem]
":root" = "deny"
":minimal" = "read"
":slash_tmp" = "deny"
"{PROTOTYPE}" = "read"
"/Library/Frameworks/Python.framework" = "read"
[permissions.integration.network]
enabled = false
'''
    capture_url = os.environ.get("BASELINE_CAPTURE_URL")
    if capture_url:
        if 'model_provider = "context-hook"' in settings:
            raise RuntimeError("Do not replace the prototype context hook")
        settings = 'model_provider = "capture"\n' + settings
        settings += f'''
[model_providers.capture]
name = "OpenAI recording gateway"
base_url = "{capture_url}"
wire_api = "responses"
requires_openai_auth = true
supports_websockets = false
'''
    trace = home.parent.parent / "trace"
    settings += f'''
[permissions.integration.filesystem."{trace}"]
"." = "read"
'''
    config.write_text(settings)


def codex_args(args: list[str]) -> list[str]:
    forwarded = []
    index = 0
    while index < len(args):
        option = args[index]
        if option in ("--sandbox", "-s"):
            index += 2
        elif option in ("--ask-for-approval", "-a"):
            forwarded.extend([option, "on-request"])
            index += 2
        elif (option in ("--config", "-c") and index + 1 < len(args)
              and args[index + 1].startswith("approval_policy=")):
            forwarded.extend([option, 'approval_policy="on-request"'])
            index += 2
        else:
            forwarded.append(option)
            index += 1
    return forwarded


def main() -> None:
    args = sys.argv[1:]
    if args == ["--version"]:
        os.execv(CODEX, ["codex", "--version"])

    home = Path(os.environ["CODEX_HOME"])
    if not home.resolve().is_relative_to(ROOT):
        raise RuntimeError("Expected a private experiment CODEX_HOME")
    scratch = home.parent.parent / "workspace" / ".tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(scratch)
    os.environ["TMPPREFIX"] = str(scratch / "zsh")

    configure(home)
    with (home.parent / "wrapper_invocations.jsonl").open("a") as log:
        log.write(json.dumps(args) + "\n")
    os.execv(CODEX, ["codex", *codex_args(args)])


if __name__ == "__main__":
    main()
