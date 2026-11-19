# ours

*The README of the `ours` release (the ADAPT runner), kept as it was in this repository's first
commit (2026-11-14). The `adapt` baselines need `ours` installed this way. The project's own
README is [README.md](README.md).*

`ours` runs one task with Codex 0.159. The agent keeps what it collects in data structures:
files under `data_structures/` in its workspace, checked after every call. A trace keeps every
step and tool call of the run in full. This repository holds builds only, not source. Each
release is one version. Not for redistribution.

## Install, once

Builds exist for macOS on Apple silicon. You need read access to this repository and the
GitHub CLI, signed in:

```sh
brew install gh
gh auth login
```

Then install:

```sh
gh release download --repo Yucheng-Jiang/context-management-codex-integration-release \
  --pattern install.sh --output - | sh
```

This puts ours in `~/.ours` and the `ours` command in `~/.ours/bin`. Add that folder to your
`PATH` as the installer says, then open a new terminal.

Sign in to ChatGPT with the bundled Codex. A ChatGPT plan that includes Codex is needed:

```sh
ours login
```

Then fetch the model info for gpt-6.1-terra, which is newer than Codex 0.159's model list:

```sh
ours fetch-model gpt-6.1-terra --out model_info/gpt-6.1-terra.json
```

## Run a task

```sh
ours run --model gpt-6.1-terra --context-window 48000 --lane subscription \
  --model-info-dir model_info --prompt "Find the CEO of each company in companies.txt." \
  --seed my_task/ --runs-root runs
```

`ours run --help` lists the options. `~/.ours/current/README.md` explains what a run leaves
and how to read `run.json`.

## Updates

Before a run, at most once a day, `ours` installs the newest release here and uses it. A run
already going keeps its version. Every run records the commit it ran in `run.json`, under
`code`.

| Command | What it does |
| --- | --- |
| `ours versions` | the versions installed, the one in use, and the newest release |
| `ours use TAG` | switch to a version and stay on it, for a batch of runs that should match |
| `ours update` | install the newest release now, and follow new releases again |
| `OURS_VERSION=TAG ours run ...` | run one command on a given version |
