# The ADAPT paper's academic baselines: `codex+clm` and `codex+scroll`

2026-11-20. The ADAPT paper compares against two academic context managers run on Codex, besides
Codex itself (§3.2, App. C.2):
- **CLM**, Context Language Models (Shao et al., 2026, arXiv:2609.37725), where the agent edits its
  working context as a file;
- **Scroll** (Lin et al., 2026, arXiv:2608.21690), which keeps the session in an append-only event
  log and a persistent Python kernel.

This report adds both to our comparison, on the four test splits the main results use. It covers how
each one runs on Codex and what they score against v4.1 and the earlier baselines.

> **Update (2026-11-26):** Codex without code-only mode, the base that both methods run on, was added
> as `codex-nocode` (pre-registered; last section). Against that base, CLM is level on every
> benchmark. Scroll leads it by 15.4 points on LOCA and nowhere else. On LOCA, the mode alone is
> worth 20.8 points to Codex.

## Results

All 900 runs finished: 450 per method, each needing one attempt. Correct answers, one run per item
(DataSpace: two per task):

| Benchmark | v4.1 | `codex` | `codex+anytime` | `adapt` | `codex+clm` | `codex+scroll` |
|---|---|---|---|---|---|---|
| LOCA, 130 environments | **87** | 68 | 72 | — | 44 | 62 |
| OfficeQA Pro, 110 questions | **41** | 32 | 26 | 34 | 35 | 16 |
| CompLit, 120 items | **75** | 62 | 59 | 64 | 56 | 63 |
| DataSpace, 45 tasks × 2 | **33** | 24 | — | — | 29 | 25 |

v4.1 leads both on every benchmark. Wins / losses against v4.1 and against `codex`, with exact
McNemar p values (uncorrected; not pre-registered):

| Benchmark | `codex+clm` vs v4.1 | `codex+scroll` vs v4.1 | `codex+clm` vs `codex` | `codex+scroll` vs `codex` |
|---|---|---|---|---|
| LOCA | 6 / 49, p < 0.001 | 10 / 35, p < 0.001 | 10 / 34, p < 0.001 | 17 / 23, p = 0.43 |
| OfficeQA | 9 / 15, p = 0.31 | 3 / 28, p < 0.001 | 12 / 9, p = 0.66 | 6 / 22, p = 0.004 |
| CompLit | 11 / 30, p = 0.004 | 11 / 23, p = 0.058 | 14 / 20, p = 0.39 | 22 / 21, p = 1.0 |
| DataSpace | 4 / 8, p = 0.39 | 3 / 11, p = 0.057 | 12 / 7, p = 0.36 | 7 / 6, p = 1.0 |

What each method does:
- **CLM** comes closest to v4.1 on OfficeQA and DataSpace: 6 and 4 points behind, neither
  significant. It collapses on large LOCA environments and on CompLit's unmet items.
- **Scroll** is level with `codex` on LOCA, CompLit and DataSpace. It falls well below on OfficeQA.

**LOCA by data volume** (correct / environments):

| Scale | v4.1 | `codex` | `codex+clm` | `codex+scroll` |
|---|---|---|---|---|
| 8K | 28/39 | 26/39 | 25/39 | 24/39 |
| 16K | 21/26 | 18/26 | 11/26 | 16/26 |
| 128K | 16/26 | 9/26 | 4/26 | 9/26 |
| 256K | 22/39 | 15/39 | 4/39 | 13/39 |

- At 8K all four are within 4 environments of each other.
- CLM falls off from 16K. With code-only mode off, Codex's tool list takes about 18.8K of CLM's
  48K budget on LOCA. A 256K task's tool outputs are up to 10K tokens each, so CLM spends its turns
  editing its file and rolling back. That is our reading, not a measured cause.
- In the ADAPT paper, CLM held 62% at 256K. That paper does not say how its adapter treated the
  tool list.

**CompLit by setting** (correct / 60):

| Setting | v4.1 | `codex` | `codex+clm` | `codex+scroll` |
|---|---|---|---|---|
| Standard (the paper exists) | 31 | 27 | 32 | 20 |
| Unmet (correct answer: none qualifies) | 44 | 35 | 24 | 43 |

The two methods fail on opposite halves:
- CLM finds papers as well as v4.1 but rarely abstains correctly.
- Scroll abstains as well as v4.1 but finds fewer papers.

**OfficeQA:** Scroll's runs end quickly (median 54 s) and often answer "Unable to determine". Its
nested tool calls work: the failures we checked were the model's own calling mistakes, corrected
in the next cell. So the low score is the method's behaviour with this model, not a broken tool
path.

**Median input tokens per run** (including cached):

| Benchmark | v4.1 | `codex` | `codex+clm` | `codex+scroll` |
|---|---|---|---|---|
| LOCA | 849K | 254K | 970K | 310K |
| OfficeQA | 330K | 129K | 251K | 225K |
| CompLit | 639K | 66K | 233K | 146K |
| DataSpace | 283K | 102K | 118K | 126K |

### What the methods' own mechanisms did

| Benchmark | CLM: runs that edited the context file | CLM: runs with a rollback | Scroll: runs that evicted | Scroll: runs that folded a result |
|---|---|---|---|---|
| LOCA (130) | 101 | 10 | 0 | 7 |
| OfficeQA (110) | 30 | 3 | 0 | 0 |
| CompLit (120) | 68 | 3 | 0 | 0 |
| DataSpace (90) | 56 | 2 | 0 | 0 |

- **CLM** edited its context in 255 of 450 runs. It never reached its final turn, so no run was
  stopped over budget.
- **Scroll** never evicted. Its kernel prints at most 8 KB per cell and spills the rest to files, so
  the working view stays small. The median run's largest request is 17–24K tokens, under the
  38.4K trigger. Scroll's index, continuation summary and recall were therefore never used in a
  live run.
- So Scroll's results here measure its kernel, output bounding and prompts, not its eviction. Its
  eviction path is covered by unit tests on the release's manager. The summary model call was
  checked against the backend separately.

**Command for the tables:**

```bash
python3 -m bench.analysis.baselines_report --runs results/e2d_loca_test:compass=v4.1,codex,codex+anytime --runs results/e2d_loca_fresh:compass=v4.1,codex,codex+anytime --runs results/baselines_loca_test:codex+clm,codex+scroll --runs results/baselines_loca_fresh:codex+clm,codex+scroll --ref v4.1 --ref codex
```

The same command with `officeqa_test` (adding `adapt`), `complit_test` (adding `adapt`) or
`dataspace_test` (`compass-noviews=v4.1`) gives the other benchmarks. Summaries are in
`results/baselines_*_summary.json`.

**Infrastructure.** Runs that hit a service error or an arXiv outage went back to pending without
using an attempt, as each setup's infrastructure rule says:
- short HTTP 429 bursts, during OfficeQA and once on LOCA;
- four CompLit runs in which every arXiv search failed.

No run used a second attempt.

## How they run

Both run on the same official Codex 0.159.0 binary, model, 48K working-context budget, 10K-token
tool-output cap, 60-minute wall clock and ChatGPT lane as every other method. The ADAPT paper's
integration is reproduced, as far as it describes one:
- Codex supplies the task instructions, the model calls, the tools and the sandbox.
- Each method supplies its context-management instructions and builds the working context.
- A localhost proxy between Codex and the model records each completed round and sends the
  method's working context instead of Codex's history.
- Codex's own compaction is off: the method manages the context.

The ADAPT authors' adapters are not public, so these are our own (`bench/baselines/`). Both use
the methods' released code, pinned:

| Method | Release | Code here |
|---|---|---|
| `codex+clm` | facebookresearch/context-language-models @ `3c89408`, `clm/clm_harness` | `bench/baselines/clm.py` |
| `codex+scroll` | niceIrene/QwenPaw, branch `scroll-research` @ `3db60c5` | `bench/baselines/scroll.py`, `scroll_mcp.py`, `scroll_shim.py` |

### Codex without code-only mode

Both run with Codex's code-only mode off. In that mode every task tool is a direct function and
its output enters the transcript, so each method's own mechanism has the output to manage:
- CLM's protocol edits the context file with the shell tool.
- Scroll brings its own programmatic tool calling, a persistent Python kernel.

Codex 0.159 has no tested setting for this. The harness's `--no-code-only` flag now sets the model
entry's `tool_mode` to null, as Codex's bundled gpt-5.5 entry has, and turns the search tool off:
- With the search tool on, Codex hides MCP tools behind `tool_search`.
- gpt-6-luna then called it as an unknown function in a smoke run, so every task tool would be
  unreachable.

The cost is visible on LOCA: Codex lists all 125–156 tools of a task, so a request starts at about
18.8K tokens of the 48K budget, against about 3K in code mode.

### `codex+clm`

The released harness's modules run unmodified: the edit gate and parse-back (`context_env`), the
renderer (`context_utils`), the budget controller (`utils/budget.py`) and the token counter. Its
agent loop (`clm_agent/harness.py`) is replaced by the proxy, which does the same steps around each
model call:
1. **Read back the context file.** The editable context (every turn after the pinned prefix) is
   mirrored to `LIVE_CTX_MAIN.txt` before each command. If the model's command changed the file,
   CLM's "fit" gate decides whether the edit becomes the new context.
2. **Append the round.** Add the assistant turn and its tool output. The output gets CLM's
   observation limit (40,000 characters, Codex's 10K-token cap at four characters per token), its
   newest-output cap and its context readout and edit receipt.
3. **Run the budget controller as released.** A 48K budget (limit 48,000 − 2,048), nudges at
   25/50/75%, the adaptive urgent nudge, rollback of the newest turns with a pinned ledger (up to
   50 times), then one final turn, then stop.

Choices:
- The pinned prefix is Codex's own: tool list, developer messages, environment context and the
  task (CLM pins its system prompt and task the same way).
- The developer instructions add CLM's "Managing your context" section verbatim, with the file's
  path. The rest of CLM's system prompt (one bash command per turn, a THOUGHT section, a submit
  command) belongs to its own agent loop and is left out.
- Reasoning items are not part of CLM's context: the mirror holds only what the model can read and
  edit.
- Tokens are counted with tiktoken `o200k_base`, as the release does, and calibrated to the
  provider's input tokens after every call. Without tiktoken the release falls back to four
  characters per token. That fallback, uncalibrated in its output cap, clipped tool outputs in a
  smoke run.

### `codex+scroll`

The release's `ScrollContextManager` runs unmodified, with its event log (`history.py`), eviction
index, continuation summary, memory surface, recall tools and CodeAct kernel. `scroll_shim.py`
makes those files importable as they are, with small stand-ins for the few AgentScope 2.0 and
QwenPaw names they import.

Before each model call, the proxy does what QwenPaw's agent does before each reasoning step:
1. Record the round Codex just finished. Each model round is one assistant message holding its
   reasoning, text, tool call and tool result, as in AgentScope 2.0.
2. Write it through to the event log.
3. Run `compress`: pre-fold old tool results, then evict to the index with a continuation summary,
   then live-fold, at Scroll's own threshold of 0.8 × 48K with a 0.1 reserve.
4. Send the working view.

Scroll's default CodeAct routing is "repl-only":
- The model calls `repl_exec`, a persistent sandboxed Python kernel where the task's tools are
  `paw.tools.<name>(...)`, and `recall_history_python`.
- One MCP server serves both to Codex and hosts the task's own MCP servers behind the kernel.
- Codex's built-in tools stay available.

The two adaptations the ADAPT paper names:
- **Each model round counts as a finished turn.** Otherwise the whole single-instruction task is one
  active turn and nothing can be evicted. The recall surface follows suit: each round starts a turn
  for search, and the current task is not excluded from search.
- **The token count is calibrated to the provider's.** Each whole-request count is the local
  tiktoken count plus the difference between the provider's input tokens and the local count of the
  last request.

The kernel side is also the release's own:
- It uses the release's `KernelManager`, so the protocol, the 120 s cell budget with soft interrupt
  and detach, `kernel_busy`, snapshots, reset and idle reap all behave as released.
- Its `repl_exec` result rendering and its 8 KB print limit with spill files come from the
  release.
- Task tools follow QwenPaw's MCP driver path: a tool becomes `paw.tools.mcp.<server>.<tool>`, and
  results reach Python as the release converts them.
- `recall_history` is forwarded into the kernel, as QwenPaw's builder does for repl-only routing.

Where it differs:
- **Sandbox.** The kernel runs under macOS `sandbox-exec` with a simpler profile than QwenPaw's.
  Everything is allowed except file writes outside the workspace, the run's Scroll folder,
  temporary folders and `/dev`. Network is not denied.
- **`recall_history_python` is not also forwarded into `paw.tools`.** Called from a cell, it would
  wait on the kernel that cell holds.
- **No per-call approval.** There is no per-call approval for nested tool calls: Codex approves
  only the outer `repl_exec`.
- **Workspace folders.** As in the release, the kernel writes `.qwenpaw-repl/` and `out/` (spill
  files) in the workspace.

Other choices:
- Codex's pinned prefix, including the task, stands in for QwenPaw's system prompt. It is never
  evicted.
- The harness's "continue" messages are tagged as continuations, not new user turns.
- The continuation summary uses the same model at its lowest reasoning effort, standing in for the
  release's `disable_thinking`.
- The instructions are the release's repl-only "Tools" paragraph, Scroll prompt and CodeAct rules,
  added to Codex's prompt. The persona's paragraphs about QwenPaw's own folders, and its claim that
  there is no shell tool, are left out.

## Setup

The releases and the environment live in `third_party/`, which is not in git:

```bash
git clone --depth 1 https://github.com/facebookresearch/context-language-models.git third_party/clm_repo
```

```bash
git clone --depth 1 --branch scroll-research https://github.com/niceIrene/QwenPaw.git third_party/scroll_repo
```

```bash
python3 -m venv third_party/baselines_venv && third_party/baselines_venv/bin/pip install tiktoken==0.14.0 regex==2026.9.29
```

```bash
TIKTOKEN_CACHE_DIR=third_party/tiktoken_cache third_party/baselines_venv/bin/python -c "import tiktoken; tiktoken.get_encoding('o200k_base')"
```

- **Pinned commits.** Check that the clones are at `3c89408` (CLM) and `3db60c5` (Scroll). The code
  records both commits in each run's `run.json`.
- **Vocabulary cache.** The last command caches tiktoken's vocabulary, so runs never download it.
- **Scroll's import tree.** `bench/baselines/scroll_shim.py` builds `third_party/scroll_shim/` on
  first use.
- **One task:**

  ```bash
  PYTHONPATH=. third_party/baselines_venv/bin/python -m bench.baselines run --method clm --model gpt-6-luna --context-window 48000 --prompt "..." --mcp-servers tools.json --runs-root runs
  ```

  Use `--method scroll` for Scroll; it takes all codexrun flags.
- **Tests:**

  ```bash
  third_party/baselines_venv/bin/python -m unittest tests.test_baselines_clm tests.test_baselines_scroll tests.test_baselines_scroll_mcp
  ```

## Runs

| Split | Items | Config | Compared with |
|---|---|---|---|
| LOCA test + fresh | 78 + 52 | `baselines_loca_test`, `baselines_loca_fresh` | E2d (`e2d_loca_test`, `e2d_loca_fresh`) |
| OfficeQA Pro test | 110 | `baselines_officeqa_test` | `officeqa_test` |
| CompLit test | 120 | `baselines_complit_test` | `complit_test` |
| DataSpace test | 45 × 2 | `baselines_dataspace_test` | `dataspace_test` (v4.1 = `compass-noviews`) |

These comparisons were not pre-registered. Every p value below is an exact McNemar test,
uncorrected:

```bash
python3 -m bench.analysis.baselines_report --runs results/officeqa_test:compass=v4.1,codex,codex+anytime,adapt --runs results/baselines_officeqa_test:codex+clm,codex+scroll --ref v4.1 --ref codex
```

**Date caveat (LOCA).** The comparison runs are from 2026-11-16. Some LOCA tasks depend on the date
the agent sees. The known case, WoocommerceNewWelcome, has been unsolvable for every method since
2026-11-15, so it does not favor either side.

## Codex without code-only mode: `codex-nocode` (pre-registered)

*Plan recorded 2026-11-26 06:35 UTC, before any `codex-nocode` run started. Results are added below it.*

- **Why:**
  - CLM and Scroll run on Codex with code-only mode off (see "Codex without code-only mode" above),
    as in the ADAPT paper.
  - That paper also runs Codex with only the mode turned off ("Codex w/o code-only mode", its
    Table 2). Each method can then be read against its own base.
  - Our comparison lacks that run. So a low CLM or Scroll score could come from the method or from
    the mode.
  - In the ADAPT paper, turning the mode off alone takes Codex on LOCA from 92.9% to 73.8% at 8K,
    and from 69.0% to 14.3% at 256K.
- **Method `codex-nocode`:**
  - It is `codex` run with `--no-code-only`: the model entry's `tool_mode` is null and the search
    tool is off, exactly as for CLM and Scroll.
  - Codex's own compaction stays on, as in the ADAPT paper's control.
  - The prompt, tools, model, budgets and wall clock are `codex`'s.
- **Data:** the four test splits of the main results. One run per item, seed label 1 (DataSpace:
  two runs per task, labels 1 and 2).

  | Split | Items | Configs | Comparison runs |
  |---|---|---|---|
  | LOCA test + fresh | 78 + 52 | `nocode_loca_test`, `nocode_loca_fresh` | `codex`: E2f (`e2f_loca_*`); CLM, Scroll: `baselines_loca_*` |
  | OfficeQA Pro test | 110 | `nocode_officeqa_test` | `officeqa_test`, `baselines_officeqa_test` |
  | CompLit test | 120 | `nocode_complit_test` | `complit_test`, `baselines_complit_test` |
  | DataSpace test | 45 × 2 | `nocode_dataspace_test` | `dataspace_test`, `baselines_dataspace_test` |

  The LOCA environments are clones of the same cached builds as E2f's, with `_env_cache` symlinked
  to `e2_loca`'s and `e2c_loca_fresh`'s.
- **Planned comparisons:** three per benchmark, with Holm over the three within each benchmark:
  1. `codex` against `codex-nocode`: what code-only mode itself is worth;
  2. `codex+clm` against `codex-nocode`: CLM against its own base;
  3. `codex+scroll` against `codex-nocode`: Scroll against its own base.

  Tests:
  - an exact two-sided McNemar test over the paired items;
  - on DataSpace, a sign test over the 45 tasks, each scored by its two runs, as in
    DATASPACE_SETUP.md §11;
  - Δ on LOCA with the cluster bootstrap over task class × scale, as in E2; elsewhere with the
    item-level paired bootstrap.
- **Secondary (uncorrected):**
  - LOCA by scale;
  - v4.1 against `codex-nocode`;
  - LOCA's `codex-nocode` against E2d's `codex`;
  - median input tokens, wall clock, compactions per run, and withheld final messages.
- **Expectation:**
  - From the ADAPT paper: `codex-nocode` falls below `codex` on LOCA, and by more at 128K and 256K
    than at 8K. With the mode off, Codex's full tool list (about 18.8K of the 48K budget on LOCA)
    and the raw tool outputs enter the context.
  - If `codex+clm` and `codex+scroll` land at or above `codex-nocode`, their low LOCA scores in
    the table above come largely from the mode, not from the methods.
  - We make no prediction for the other three benchmarks.
- **Date:**
  - CLM and Scroll ran on 2026-11-20, and E2f's `codex` on 2026-11-25.
  - E2f's `codex` matched E2d's of 2026-11-16 (69 against 68; E2_REPORT.md, E2f), so a few days
    are unlikely to matter.
- **Infrastructure rule** (as in E2g):
  - A run that failed at start-up, never reached the model, or ended on a service error (HTTP 429
    or other) is re-run without using an attempt. These are listed with the results.
  - **Guard:** `bench/core/guarded_run2.sh` stops an experiment once two of its runs have failed
    on an infrastructure error, requeues them, waits 10 minutes and restarts.
  - Every other failure counts as a wrong answer.
- **Code:**
  - compass/ is not used.
  - Harness: commit cc910a7, plus the `codex-nocode` entry in `bench/core/methods.py` (it adds the
    one flag) and its test in `tests/test_infra.py`.
- **Concurrency:** 2 per experiment, in two chains that run at the same time:
  - LOCA test, then LOCA fresh;
  - OfficeQA, then CompLit, then DataSpace.
- **Analysis:**

  ```bash
  python3 -m bench.analysis.baselines_report --runs results/e2d_loca_test:compass=v4.1,codex=codex@e2d --runs results/e2d_loca_fresh:compass=v4.1,codex=codex@e2d --runs results/e2f_loca_test:codex --runs results/e2f_loca_fresh:codex --runs results/baselines_loca_test:codex+clm,codex+scroll --runs results/baselines_loca_fresh:codex+clm,codex+scroll --runs results/nocode_loca_test:codex-nocode --runs results/nocode_loca_fresh:codex-nocode --ref codex-nocode
  python3 -m bench.analysis.baselines_report --runs results/officeqa_test:compass=v4.1,codex --runs results/baselines_officeqa_test:codex+clm,codex+scroll --runs results/nocode_officeqa_test:codex-nocode --ref codex-nocode
  python3 -m bench.analysis.baselines_report --runs results/complit_test:compass=v4.1,codex --runs results/baselines_complit_test:codex+clm,codex+scroll --runs results/nocode_complit_test:codex-nocode --ref codex-nocode
  python3 -m bench.analysis.baselines_report --runs results/dataspace_test:compass-noviews=v4.1,codex --runs results/baselines_dataspace_test:codex+clm,codex+scroll --runs results/nocode_dataspace_test:codex-nocode --ref codex-nocode
  ```

  The LOCA cluster-bootstrap Δ comes from `bench.analysis.e1_report` over the same folders, and
  the DataSpace sign test from the per-task wins and losses.

### `codex-nocode` results

*Added 2026-11-26 09:00 UTC.* The runs took 06:35 to 08:54 UTC. The analysis commands above were run as written. The planned tests with Holm, the DataSpace sign test and the mechanism counts come from one script:

```bash
python3 -m bench.analysis.nocode_report --json results/nocode_summary.json
```

The LOCA cluster-bootstrap Δ and the by-scale table come from:

```bash
python3 -m bench.analysis.e1_report results/e2f_loca_test results/e2f_loca_fresh results/baselines_loca_test results/baselines_loca_fresh results/nocode_loca_test results/nocode_loca_fresh --pair codex-nocode:codex --pair codex-nocode:codex+clm --pair codex-nocode:codex+scroll
```

- **All 450 runs were scored,** each on its first attempt.
- **CompLit, arXiv outage:**
  - From about 07:05 UTC the arXiv API timed out and returned HTTP 429. In four CompLit runs every search failed (standard items 0055, 0163, 0256 and 0323).
  - The adapter re-ran them without using an attempt, as its rule says.
  - CompLit was paused at 07:39 and restarted at 08:09, once three checks 10 minutes apart had found the API answering normally. The four were scored on their re-run.
  - DataSpace ran in the meantime, ahead of its planned turn.
- **Other errors:** there were no model-service errors, and the guard never stopped an experiment.

Correct answers. LOCA's `codex` is E2f's; elsewhere it is that test run's:

| Benchmark | v4.1 | `codex` | `codex-nocode` | `codex+clm` | `codex+scroll` |
|---|---|---|---|---|---|
| LOCA, 130 environments | **87** | 69 | 42 | 44 | 62 |
| OfficeQA Pro, 110 questions | **41** | 32 | 28 | 35 | 16 |
| CompLit, 120 items | **75** | 62 | 56 | 56 | 63 |
| DataSpace, 45 tasks × 2 | **33** | 24 | 26 | 29 | 25 |

**Planned comparisons**, each method against `codex-nocode`: wins / losses, Δ in points with its 95% CI, p, and Holm p over the three within the benchmark.

| Benchmark | `codex` | `codex+clm` | `codex+scroll` |
|---|---|---|---|
| LOCA | 35 / 8, +20.8 (+9.1 to +33.1), p < 0.001, Holm p < 0.001 | 10 / 8, +1.5 (−4.8 to +7.8), p = 0.81, Holm p = 0.81 | 29 / 9, +15.4 (+4.9 to +25.8), p = 0.002, Holm p = 0.003 |
| OfficeQA | 13 / 9, +3.6 (−4.5 to +11.8), p = 0.52, Holm p = 0.52 | 17 / 10, +6.4 (−2.7 to +15.5), p = 0.25, Holm p = 0.50 | 8 / 20, −10.9 (−20.0 to −1.8), p = 0.036, Holm p = 0.11 |
| CompLit | 18 / 12, +5.0 (−4.2 to +14.2), p = 0.36, Holm p = 0.93 | 17 / 17, 0.0 (−9.2 to +9.2), p = 1.00, Holm p = 1.00 | 21 / 14, +5.8 (−3.3 to +15.8), p = 0.31, Holm p = 0.93 |
| DataSpace | tasks 3 / 5, −2.2 (−8.9 to +4.4), p = 0.73, Holm p = 1.00 | tasks 5 / 2, +3.3 (−3.3 to +10.0), p = 0.45, Holm p = 1.00 | tasks 3 / 3, −1.1 (−7.8 to +5.6), p = 1.00, Holm p = 1.00 |

- The LOCA CIs are the cluster bootstrap. The others are the item-level paired bootstrap.
- DataSpace's p is the sign test over tasks; its Δ and CI are over the 90 runs.

What the planned tests show:
- **Code-only mode matters only on LOCA, and only at 128K and 256K.** Without it, Codex loses 20.8 points there. At 128K it solves 2 of 26 against 12, and at 256K 2 of 39 against 16. Every discordant pair at those scales goes to `codex` (10 / 0, p = 0.002, and 14 / 0, p < 0.001). At 8K and 16K the difference is not significant, and at 8K `codex-nocode` solves 25 against 23.
  - The ADAPT paper shows the same pattern (its Table 2): the mode is worth 19 points at 8K and 55 at 256K.
  - On the other three benchmarks, the mode is worth −2 to +5 points, and none of these is significant.
- **CLM is level with its own base on every benchmark:** +1.5, +6.4, 0.0 and +3.3 points. Its low LOCA score (44 against `codex`'s 69) comes from the mode it runs on, not from CLM. CLM neither helps nor hurts that base.
- **Scroll recovers most of the mode's loss on LOCA:** +15.4 points over its base (Holm p = 0.003). The gain is at 128K (+26.9) and 256K (+28.2). Its persistent Python kernel restores programmatic tool calling, which is what code-only mode provides. On OfficeQA it is 10.9 points below its base (p = 0.036, Holm p = 0.11), in line with the early stops noted above.

**LOCA by scale** (correct / environments; the ADAPT paper's Codex and Codex without code-only mode in %):

| Scale | `codex` | `codex-nocode` | `codex+clm` | `codex+scroll` | Paper: Codex / without code-only |
|---|---|---|---|---|---|
| 8K | 23/39 | 25/39 | 25/39 | 24/39 | 92.9 / 73.8 |
| 16K | 18/26 | 13/26 | 11/26 | 16/26 | 90.5 / 71.4 |
| 128K | 12/26 | 2/26 | 4/26 | 9/26 | 69.0 / 26.2 |
| 256K | 16/39 | 2/39 | 4/39 | 13/39 | 69.0 / 14.3 |

**Why `codex-nocode` fails on large LOCA environments.** Each run's MCP relay log counts the task-tool calls in both modes:
- **Tool calls stay flat as the data grows.** Without code mode, Codex makes about as many calls at 256K as at 8K (median 13 against 15). In code mode its programs loop over the tools: the median rises from 12 at 8K to 34 at 256K, and the mean from 14 to 128.
- **It then stops with the work unfinished.** The harness detector flags 61 of 130 final messages as withheld (46.9%, against 20.0% for `codex`). Its most common flag, on 56 runs, is that the task is not done.
- **Compaction is not the cause:** 0.45 compactions per run, against 0.37 for `codex`.
- **The first request is larger** (median 13.8K tokens against 9.6K), because the full tool list is sent.

**Secondary (uncorrected):**
- **v4.1 against `codex-nocode`:**
  - LOCA: 50 / 5, +34.6 points, p < 0.001;
  - OfficeQA: 20 / 7, +11.8, p = 0.019;
  - CompLit: 29 / 10, +15.8, p = 0.003;
  - DataSpace: tasks 9 / 2, +7.8, sign test p = 0.065.
- **LOCA `codex-nocode` against E2d's `codex`:** 34 / 8, +20.0 points, p < 0.001, the same as against E2f's.
- **CompLit by setting:** `codex-nocode` solves 27 of 60 standard items and 29 of 60 unmet ones, against `codex`'s 27 and 35. The mode's small CompLit effect is in abstaining.
- **Cost:** median input tokens per run were 367K on LOCA (`codex` 240K), 162K on OfficeQA (129K), 72K on CompLit (66K) and 96K on DataSpace (102K). Median wall clock was 31–78 s.
- **Compactions elsewhere:** at most 0.02 per run. DataSpace's tasks use the shell, so they make no MCP tool calls.

**What this changes:**
- The comparison table above sets CLM and Scroll against Codex as shipped, which keeps code-only mode on. Against their own base, CLM is level everywhere. Scroll gains on LOCA only, but still stays below `codex` there (62 against E2d's 68, p = 0.43; see the table above).
- On LOCA, code-only mode alone is worth 20.8 points to Codex. v4.1 keeps it on.
