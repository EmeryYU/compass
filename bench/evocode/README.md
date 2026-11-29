# EvoCode screening (local Docker)

Runs COMPASS and the baselines on multi-turn EvoCode-Bench tasks: production Codex with the full 272K window (C-full, the control) and with 48K (C-48), the ADAPT prototype at 48K (A-48), COMPASS at 48K without request management (P-48) and with it (PS-48, `--enable evict,block`). Model `gpt-6-luna`, medium reasoning, using the ChatGPT subscription login (no API key). `results.md` and `rule_trace.md` are the tables from the runs so far; the run folders themselves are not in the repository.

Everything runs on this Mac. `ours` / Codex calls the model; the task's code lives in a Docker container built from the task's official Dockerfile, and the agent reaches it only through one MCP tool, `bash`. When a round ends the container is committed to an image, and that image is graded in a fresh container with the round's original tests. The agent never sees tests or reference solutions.

## Before the first run

1. Docker Desktop is running.
2. `codex login` has been done. Put the ADAPT prototype release at `~/evocode-screen-runs/ours-166c433f-darwin-arm64` and keep the release local. The runner uses its bundled Codex binary across arms.
3. The EvoCode-Bench dataset archive (`evocodebench_wotraj.tar.zst`, not in this repository) is extracted to `~/.cache/evocode-screen/dataset`, outside any synced folder:

```bash
mkdir -p ~/.cache/evocode-screen/dataset && tar --zstd -xf path/to/evocodebench_wotraj.tar.zst -C ~/.cache/evocode-screen/dataset --strip-components=1
```

## Commands

```bash
python3 screen.py list
```

```bash
python3 screen.py oracle minicc
```

```bash
python3 screen.py run minicc C-48
```

```bash
python3 screen.py screen
```

```bash
python3 summarize.py
```

- `oracle TASK` applies the reference solution round by round and grades it. A task may only be run after its oracle check passes; results are in `oracle/TASK.json`.
- `run TASK ARM [--rep N]` runs one cell and grades it. `C-full`, `C-48` and `C-24` run production Codex at 272K, 48K and 24K. `A-full`, `A-48` and `A-24` run the prototype.
- `screen [TASK ...]` runs every task x screening arm that has no `scores.json` yet, one after another. `--dry-run` only prints the commands.
- `summarize.py` prints the results table and writes `results.md` and `results.csv`.
- `selftest.py` checks the whole run-and-grade path without a model call (about 4 minutes).

## What a cell leaves

Run data is written to `~/evocode-screen-runs/`, not into this folder: `~/Desktop` is synced by iCloud, which split a run folder into conflict copies (`mcp 2`, `capture 2`) while a run was appending to it. Only `results.md`, `results.csv` and `oracle/TASK.json` are written here.

`~/evocode-screen-runs/cells/TASK/ARM-rN/`:

| Path | What it holds |
| --- | --- |
| `runs/<id>/` | the `ours` run: `run.json`, `trace/`, `requests/`, `workspace/` |
| `capture/` | every model request and response of a production-Codex arm |
| `mcp/calls.jsonl` | every command the container ran, in order |
| `rounds.json` | which snapshot is the end state of each round |
| `grade/round-k/test.log` | the original verifier's output for that round |
| `grade/round-k/app.tar.gz` | `/app` at the end of that round |
| `scores.json` | reward and test-case counts per round, split by the round each case comes from |

## Things to know

- **Command limit.** One `bash` call may run 50 seconds (`bash_timeout_s`). It must stay below Codex's own tool-call timeout: when Codex gives up on a call first, the round ends while the container is still busy.
- **Platform.** Images are built natively for arm64 by default (the Go download is switched to the arm64 tarball). A task whose reference solution fails on arm64 gets `"platform": "linux/amd64"` in `tasks.json` and runs emulated, which is slower. `dpipe15` (theme_d5_w9) is the one task tried so far that needs amd64 (a floating-point case differs on arm64); emulated, its grading took 3-4 minutes a round and later rounds failed, so it was replaced by `forensics9`.
- **Network.** The agent's container has network access, as in the official setup. Grading runs with the network off unless the task has `"grade_network": true`.
- **A round with no trustworthy snapshot is not scored.** If the commands Codex logged for a round do not line up with what the container ran, `rounds.json` says `mismatch` and the round is reported as unscored instead of guessed.
- **Test case ids are renumbered every round**, so the table counts failures by the round a case comes from (`origin_step`), not by case id.
- **Leftover binaries.** sec15's tests use `/app/secsentinel` if it exists and only build when it is missing, so a round where the agent did not rebuild into `/app` is graded on the old binary (this happened once: sec15 C-48 round 15). Scores keep the official behaviour; to see what the source alone scores, regrade `grade/round-k/app.tar.gz` with the binary removed.
- **Docker disk.** Each cell checks that the Docker disk has at least 1.5 GB free before it starts, and a failed snapshot is written to `mcp/connections.jsonl` as `commit_error`.
- **Docker stops mid-run.** `screen.py` checks Docker every 15 seconds while a cell runs. If Docker stops answering, the run is stopped, the cell is moved to `~/evocode-screen-runs/invalid/` with an `INVALID.txt`, and the batch ends; start Docker Desktop and run the same `screen` command again to continue with the cells that have no score yet.

**Malformed tool calls.** If the agent calls `bash` without a string `command` (seen once: `{"cmd": ..., "workdir": ...}`), the server returns a tool error and the connection stays open. Such calls run nothing and are ignored when rounds are matched to snapshots. A round in which Codex logged a failed tool call gets `tool_failures` in `rounds.json` and `scores.json`; check `harness/exec.jsonl` before trusting that round: a failure caused by our side (e.g. `Transport closed`) makes the score unfair to the agent, while an `Invalid arguments` reply is the agent's own mistake and the round stands. `selftest.py` covers this case.

## One-sentence control arms

`CS-full` and `CS-48` are production Codex (same as `C-full` / `C-48`) with one sentence appended to
every round's prompt: do not end the turn until everything the request asks for is implemented in
`/app`, built and tested (`PERSIST` in `screen.py`). They separate "the agent keeps working until the
request is done" from context management: on minicc the plain Codex arms ended 5 of 8 rounds while
saying the work was unfinished, and COMPASS did not.

    python3 screen.py run minicc CS-full

## COMPASS arms

`P-48` runs COMPASS with its default components, `P-full` runs them at 272K, and `CR-48`
runs the repository's own production-Codex baseline as a control against `C-48`. The harness uses
this checkout by default. Set `COMPASS_ROOT` to select another checkout.

`PE-48` is the roadmap's P+: COMPASS with `--enable evict`. The requests of earlier rounds are replaced
in the window by one line each and stay readable from COMPASS's store (`$.requests.r<N>`).

    python3 screen.py run data9 PE-48

`PER-48` is `PE-48` with `--enable evict,rules`: when a request is evicted, one small model call quotes
the sentences of it that stay in force for the rest of the session (where to work, how to build), and
those stay in the window inside the one-line pointer. Without it, `PE-48` on sec15 and data13 lost the
execution-environment note that `screen.py` appends to the first request, and the agent stopped working
in the task container (sec15 from round 6, data13 from round 4).

    python3 screen.py run sec15 PER-48

`PS-48` (`--enable evict,block`) puts those sentences, and one line per earlier request with its
address, into a block right after Codex's own instructions in every model request. `PER-48` kept the
rules only inside the pointer of the evicted message, and Codex drops old user messages from its own
history once they pass about 20K tokens: on data13 the pointer of request 1 was gone from turn 7 and
the agent left the container in turn 10.

    python3 screen.py run data13 PS-48

`RM-48` runs `--mode passthrough --enable evict,block`, with archived requests stored as text files.
`PT-48` is its passthrough control. `RMI-48` adds the names each request introduced to the index.
`RMS-48` adds the same build-and-test instruction as `CS-48` to each `RM-48` round.

    python3 screen.py run data13 RMI-48 --dry-run

`CN-48` is production Codex at 48K with the execution-environment note at the end of every round's
request instead of only the first. It is the control for the standing-rule loss: the simplest fix a
harness can make when it already knows which rule matters.

    python3 screen.py run data13 CN-48

`rule_trace.py` reads the saved model requests of finished cells and reports, per round, whether the
execution-environment note is still in a user message and whether the agent ran its commands in the
container or with its local shell. Without arguments it writes one row per cell to `rule_trace.md`.

    python3 rule_trace.py                # all finished cells
    python3 rule_trace.py data13 C-48    # per-round table of one cell

`screen.py` also enforces the time limit itself now, 5 minutes after the runner's own limit: `ours`
did not stop at `--wall-clock-s` (data9 A-48-r2 ran 348 minutes with a 180-minute limit).

    python3 compass_check.py                                     # wiring check, no model call
    python3 screen.py run minicc P-48
    python3 screen.py screen sec15 data9 data13 mlpipe13 --arms P-48

What is the same as the other arms: the Codex binary and the `codex_isolated.sh` wrapper (so the
agent's local shell cannot read the dataset on this Mac), the task container and its `bash` tool,
the prompts, the wall-clock limit, the round snapshots and the grading. `launch.json` records the
COMPASS commit.

What differs, by design of COMPASS: its tool relay sits in front of the `bash` tool and adds one
line to every result naming where the full result is stored; it adds its own tools, instructions,
compaction prompt and hooks; before the first round it makes one extra model call that designs
the working structures from the round-1 prompt only.

`--no-continue` is passed to this runner: it would otherwise answer a closing question from the
agent with an extra "continue" turn, and rounds are matched to turns one to one. `screen.py`
refuses to grade a run that has more turns than rounds.

Not verified yet (needs one real run): that COMPASS's hooks run under the wrapper's read
restrictions, and that its stop gate never splits a round into two turns.
