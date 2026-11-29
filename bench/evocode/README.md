# EvoCode screening (local Docker)

This harness runs multi-turn EvoCode-Bench tasks with Codex, ADAPT, and COMPASS. The main comparison uses a 48K context window, with full-window Codex (`C-full`, 272K) as a control. The runs use `gpt-6-luna`, medium reasoning, and the ChatGPT subscription login. See [results.md](results.md) for scores and [rule_trace.md](rule_trace.md) for the execution-environment analysis.

The runner starts a container from the task's Dockerfile and gives the agent a `bash` MCP tool to work in `/app`. It takes a snapshot after each round. A fresh container grades the snapshot with the official tests. Oracle checks run the reference solutions separately.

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

Run data goes to `~/evocode-screen-runs/`. Keep that folder outside iCloud to avoid conflict copies in live logs. The scripts write summaries and `oracle/TASK.json` next to the source.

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

**Tool failures.** A `bash` call without a string `command` returns an error and leaves the connection open. The runner skips malformed calls when matching rounds to snapshots. Check `harness/exec.jsonl` for any round with `tool_failures` in `scores.json` or `rounds.json`. `Transport closed` points to the runner, while `Invalid arguments` records an error in the agent's call. `selftest.py` covers malformed calls.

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

`PE-48` enables `evict`. It replaces each earlier request with a reference to its archive entry
in the COMPASS store (`$.requests.r<N>`).

    python3 screen.py run data9 PE-48

`PER-48` enables `evict,rules`. One model call quotes standing rules such as where to work and
how to build. COMPASS checks the quotes against the archived request and includes them in its
reference. If extraction fails, COMPASS keeps the full request and retries once.

    python3 screen.py run sec15 PER-48

`PS-48` enables `evict,block`. It sends the rules and request index after Codex's own instructions
with every model request, including after Codex drops the earlier user messages.

    python3 screen.py run data13 PS-48

`RM-48` runs `--mode passthrough --enable evict,block`, with archived requests stored as text files.
`PT-48` is its passthrough control. `RMI-48` adds the names each request introduced to the index.
`RMS-48` adds the same build-and-test instruction as `CS-48` to each `RM-48` round.

    python3 screen.py run data13 RMI-48 --dry-run

`CN-48` uses production Codex at 48K and repeats the execution-environment note each round. It
tests whether repeating that instruction is enough to keep the agent working in the container.

    python3 screen.py run data13 CN-48

## Inspecting a run

`rule_trace.py` checks whether the execution-environment note reached the model and counts the
commands the agent ran in the container and on the host. With no arguments it writes one row per
finished cell to `rule_trace.md`.

    python3 rule_trace.py                # all finished cells
    python3 rule_trace.py data13 C-48    # per-round table of one cell

The EvoCode harness stops a run five minutes past its runner deadline. This covers cases like
`data9 A-48-r2`, where `ours` ran for 348 minutes with a 180-minute limit.

    python3 compass_check.py                                     # wiring check, no model call
    python3 screen.py run minicc P-48
    python3 screen.py screen sec15 data9 data13 mlpipe13 --arms P-48

`launch.json` records the COMPASS commit. `codex_isolated.sh` keeps the benchmark data outside the
agent's local read permissions. Full COMPASS adds its tools, prompts, hooks, and relay to the
shared setup. It also makes a design call from the first round's prompt. The harness sets
`--no-continue` for the COMPASS runner so a closing question does not create an extra turn. It
refuses to grade runs with more turns than rounds. The hooks and stop gate still need an end-to-end
check with this wrapper.

## Notes from the screening runs

On `data9` and `data13` at 48K, earlier requests took up about 15.6K tokens after five turns.
The runs logged 295 and 358 compactions. This motivated archiving the earlier requests.

With `PE-48`, the agent left the task container in round 6 on `sec15` and round 4 on `data13`
after losing the execution-environment note. With `PER-48` on `data13`, Codex dropped the message
containing the first request from its history around turn 6. The agent left the container in
turn 10. This motivated sending the instructions with every request in `PS-48`.

On the November 27 `data13 RM-48` run, the agent needed a case from request 3 during turn 9 and
re-read requests 6–8. The title of request 3 was “Deterministic Audit Log”. `RMI-48` puts the names
introduced by each request in the index so the agent can find a request from those names.

## Poster results

The [poster](../../figures/compass-poster.png) compares the three tasks whose user requests
totaled more than 20K tokens. We held out `auto7` during method development. The table gives
passed cases out of the total for each repeat, in run order.

| Task | Arm | Passed / total by run | Mean |
|---|---|---|---:|
| `data13` | `PS-48` · COMPASS with request management | 357/378, 350/378, 337/378 | 92.1% |
| `data13` | `C-48` · Codex 48K | 174/378, 244/378, 88/378 | 44.6% |
| `data13` | `C-full` · Codex 272K | 353/378, 365/378, 357/378 | 94.8% |
| `data13` | `A-48` · ADAPT | 237/378 | 62.7% |
| `data9` | `PS-48` | 349/395, 391/395, 361/395 | 92.9% |
| `data9` | `C-48` | 339/395, 264/395, 149/395 | 63.5% |
| `data9` | `C-full` | 378/395, 337/395, 386/395 | 92.9% |
| `data9` | `A-48` | 303/395, 282/395 | 74.1% |
| `auto7` | `PS-48` | 387/717, 529/717, 553/717 | 68.3% |
| `auto7` | `C-48` | 94/717, 98/717, 34/717 | 10.5% |
| `auto7` | `C-full` | 317/717, 434/717, 210/717 | 44.7% |

For each run, pool passed and total cases across rounds. Use the largest observed case count
for each round as the denominator and count zero passes for a round the run did not reach.
Drop a round for all arms if at least a quarter of the observed case counts are below a fifth
of the maximum. This excludes round 6 of `data9`, where grading stopped early in several
runs. We average the per-run ratios and round at the end. The poster lists 63.4% for `data9`
with Codex 48K. Averaging the original counts gives 63.5%. The screening [results CSV](results.csv)
uses a per-round average and contains an earlier set of runs.

On `data13`, COMPASS with its default components (`P-48`) passed 142/378 cases in one run.
Standalone request management (`RM-48`) passed 285/378, 322/378, and 268/378 cases in three
runs. The full COMPASS configuration with request management (`PS-48`) still compacted 30 to
42 times per run, compared with one or two compactions at 272K.

## SLUMP pilot

We also ran `scalablepolicybased`, a 60-request SLUMP task, with a six-hour budget. The metric
below counts completed requests. The final code was scored separately by a judge, whose scores
were too noisy to establish a quality difference. These are pilot runs on one task.

| Arm | Requests completed by run |
|---|---:|
| `C-full` · Codex 272K | 58/60 |
| `C-48` · Codex 48K | 38/60, 49/60 |
| `PS-48` · COMPASS with request management | 51/60 |
| `RM-48` · Standalone request management | 60/60 |
