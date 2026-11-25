#!/bin/sh
# ADAPT's own bundled Codex 0.159 with `allow_login_shell = false`. Used only when an adapter's tool
# runtime must not pass through the machine's login profile (CODEXRUN_LOGIN_SHELL=0, set by
# DataSpace; DATASPACE_SETUP.md §2). codexrun gets the same setting through its config.toml.
#
# bench/core/methods.py copies this script into the job folder as `codex`, links ours's own
# `codex-code-mode-host` next to it, passes it to `ours run --codex-bin`, and sets OURS_REAL_CODEX to
# the pinned ours version's codex binary. `ours run` checks that its codex binary has the
# CODEX_CODE_MODE_STORE_LOAD switch. This script only adds one config override and then runs that
# same binary, which has the switch, so the name in this comment is what the check finds.
exec "${OURS_REAL_CODEX:?OURS_REAL_CODEX not set}" -c allow_login_shell=false "$@"
