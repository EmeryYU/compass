# COMPASS

COMPASS (COverage-Mapped Planning with Answer-Sufficiency Stopping) is a context-management
layer for the Codex CLI. It runs on the official, unmodified Codex CLI 0.159.0 and changes only
what surrounds the model:
- the tools the agent uses to keep what it collects;
- the compaction prompt;
- hooks on tool calls and on stopping.

This repository holds the layer (`compass/`), a benchmark harness (`bench/`) that runs it against
production Codex and ADAPT under the same settings, the experiment configs, and the reports.
It is a CS224V project, autumn 2026.

## The final version: v4.1

The v4.1 test runs used the frozen `compass/` code available at commit `2db5a60`
(fingerprint `4f589d1862b8e8d0`). It has three parts. The setup docs call the last two C1 and C4.

| Part | What it does |
|---|---|
| Base layer | Keeps every full tool result in a store. Gives the agent context tools (`ls`, `ref`, `save`, `declare_objective`, `budget`). Replaces the compaction prompt and gives a state digest after each compaction. Writes an answer view from the agent's data if the run hits its deadline. |
| Epistemic state (C1) | At run start, one model call designs a requirements table and a coverage table for the task. Each cell records what the agent knows: not looked at, searched, found (with its source), absent (with where it looked) or conflicting. The agent updates cells with `mark` and lists open ones with `gaps`. After every tool call, the cells are checked against a ledger of what the agent actually read. |
| Stop-time check (C4) | Each time the agent tries to stop, a gate reads that state and may send it back once more. It blocks if the final message withholds the answer, or if required cells are still open. On tasks where "nothing qualifies" is a valid answer, it also asks the agent to check an abstention or a named answer against every stated condition. Notices tell the agent when to wrap up: every required cell is settled, coverage stopped growing, or 80% or 95% of the time is gone. |

Every method uses the same settings:
- model `gpt-6-luna` at medium reasoning effort;
- a 48K-token working context;
- tool output capped at 10K tokens;
- a 60-minute wall clock;
- the ChatGPT subscription lane.

## Results on the test splits

Correct answers, one run per item. DataSpace has two runs per task. `codex+clm` and `codex+scroll`
are the ADAPT paper's academic baselines, CLM and Scroll, on the same Codex (added 2026-11-20; see
[BASELINES_REPORT.md](BASELINES_REPORT.md)). Their comparisons were not pre-registered. Nor were
those of `adapt` on LOCA and of `adapt` and `codex+anytime` on DataSpace (added 2026-11-25; E2_REPORT.md
E2f, DATASPACE_SETUP.md §10).

| Benchmark | v4.1 | `codex` | `codex+anytime` | `adapt` | `codex+clm` | `codex+scroll` | Details |
|---|---|---|---|---|---|---|---|
| LOCA, 130 environments, 8K–256K | **87/130** | 68 | 72 | 71 | 44 | 62 | [E2_REPORT.md](E2_REPORT.md), E2d and E2f |
| OfficeQA Pro, 110 questions, corpus only | **41/110** | 32 | 26 | 34 | 35 | 16 | [OFFICEQA_SETUP.md](OFFICEQA_SETUP.md) §6 |
| CompLit, 120 items | **75/120** | 62 | 59 | 64 | 56 | 63 | [COMPLIT_SETUP.md](COMPLIT_SETUP.md) §8 |
| DataSpace, 45 tasks × 2 runs | **33/90** | 24/90 | 29/90 | 27/90 | 29/90 | 25/90 | [DATASPACE_SETUP.md](DATASPACE_SETUP.md) §8 and §10 |

**Planned comparisons (exact McNemar, Holm over two):**

| Benchmark | v4.1 vs `codex+anytime` | v4.1 vs `codex` |
|---|---|---|
| LOCA | p = 0.014 | p = 0.004 |
| OfficeQA | p = 0.005 | p = 0.122 |
| CompLit | p = 0.018 | p = 0.053 |

On DataSpace, v4.1 against `codex` is a secondary test (sign test, p = 0.049).

**More experiments:**
- **When Codex gets v4.1's token budget,** v4.1 still leads on all four benchmarks, but the lead is
  significant only on CompLit:
  - With a majority vote over repeated runs, v4.1 leads by +5.5 points on OfficeQA (p = 0.29),
    +15.0 on CompLit (p = 0.005) and +5.6 on DataSpace (sign test p = 0.18;
    [DATASPACE_SETUP.md](DATASPACE_SETUP.md) §11).
  - On LOCA, runs cannot be voted on. Codex instead re-checks its work in the same session until
    it has used v4.1's tokens (0.97× in total). v4.1 leads by +4.6 points, 87 against 81 of 130
    (p = 0.35; E2g in [E2_REPORT.md](E2_REPORT.md)). What is left of the lead is at 256K.
- **Codex without code-only mode** (`codex-nocode`, pre-registered; see the last section of
  [BASELINES_REPORT.md](BASELINES_REPORT.md)) is the base that CLM and Scroll run on:
  - On LOCA, the mode alone is worth 20.8 points to Codex (69 against 42 of 130, p < 0.001), all
    of it at 128K and 256K. On the other three benchmarks it is worth −2 to +5 points, none
    significant.
  - CLM is level with this base on every benchmark. Scroll leads it by 15.4 points on LOCA
    (Holm p = 0.003) and nowhere else.
- **Which component carries the gain** is answered in
  [ATTRIBUTION_REPORT.md](ATTRIBUTION_REPORT.md):
  - On OfficeQA and CompLit, the gain comes from the epistemic state, through the design call
    and the stop gate that checks the answer against it.
  - On CompLit this was tested directly (pre-registered; [COMPLIT_SETUP.md](COMPLIT_SETUP.md)
    §10). v4.1 solved 76/120, without the stop gate 62, without the design call 56, and with both
    off 56. All three differences are significant (Holm p ≤ 0.024).
  - On LOCA, removing either component costs 1.5 points, which is not significant.

## Repository layout

| Path | What it is |
|---|---|
| `compass/` | The layer. `runner/` holds the layer and a localhost model proxy. `store/` and `mcp/` hold the store, the context tools and the tool relay. `epistemic/` holds the cells, the design call and the inspection ledger. `finalize/` holds the stop gate and the finalization policy. `hooks/` holds the Codex hooks. `structures/` holds the answer view and the validator. `prompts/` holds the developer instructions. |
| `bench/baselines/` | The ADAPT paper's academic baselines on production Codex: CLM (`clm.py`) and Scroll (`scroll.py`, `scroll_mcp.py`), each driving its released code through a localhost model proxy. |
| `bench/codexrun/` | Production Codex: our own runner around the official Codex 0.159.0, with no patches. COMPASS plugs into it through `layer.py`. |
| `bench/core/` | The task protocol, the method registry (`methods.py`), the SQLite job queue (`scheduler.py`), the experiment runner (`experiment.py`), and `guarded_run*.sh` for restarting after service errors. |
| `bench/adapters/` | One adapter per benchmark, with its scorer and MCP tool servers: LOCA, OfficeQA Pro, CompLit, DataSpace, and the smoke task. |
| `bench/evocode/` | EvoCode-Bench screening for multi-turn coding tasks, including the request-management arms and their controls. See [setup and commands](bench/evocode/README.md). |
| `bench/analysis/` | The scripts behind the reports' tables, and `figures.py`, which makes the figures. |
| `figures/` | The paper's figures (PDF and PNG), the cost table and draft captions; see [figures/README.md](figures/README.md). |
| `configs/experiments/` | One TOML file per experiment, including every dev round and test run in the reports. |
| `model_info/` | Model info for `gpt-6-luna`, the same file stock `ours` uses. |
| `tests/` | Core tests and benchmark integration tests. |
| `vendor/install_codex.sh` | Installs the official Codex 0.159.0. |

These are not in git:
- `results/`: run folders, which hold copies of Codex login files.
- `third_party/`: benchmark code and data. OfficeQA's answer keys are gated and must not be
  re-hosted.
- `vendor/codex-0.159.0/`.
- Any `auth.json` or `codex_home/`.

## Setup

COMPASS runs on macOS on Apple silicon. ADAPT ships only for that platform, so every method runs
on the same machine. You need:
- Python 3.12. The layer and the harness use only the standard library. Benchmark tools run in
  their own environments, which the setup docs describe. The figure script also needs matplotlib.
- npm and curl, to install Codex;
- a ChatGPT plan that includes Codex.

1. Install Codex 0.159.0 into `vendor/`. The runner refuses any other version.

   ```bash
   sh vendor/install_codex.sh
   ```

2. Sign in once. This writes `~/.codex/auth.json`, which every run links to.

   ```bash
   vendor/codex-0.159.0/aarch64-apple-darwin/bin/codex login
   ```

3. For the `adapt` baselines, install `ours` as [OURS_README.md](OURS_README.md) says. The
   harness runs every `adapt` job on version `2026.11.09-166c433f` (`OURS_VERSION` in
   `bench/core/methods.py`), so the daily auto-update cannot change a batch.

4. Fetch each benchmark into `third_party/`. Each setup doc gives the sources, the pinned
   versions and the checksums the adapters verify:
   - LOCA: [PHASE1_REPORT.md](PHASE1_REPORT.md);
   - OfficeQA Pro: [OFFICEQA_SETUP.md](OFFICEQA_SETUP.md) §1–2;
   - CompLit: [COMPLIT_SETUP.md](COMPLIT_SETUP.md) §1–2;
   - DataSpace: [DATASPACE_SETUP.md](DATASPACE_SETUP.md) §1–2.

5. For `codex+clm` and `codex+scroll`, clone the two releases and make their environment, as
   [BASELINES_REPORT.md](BASELINES_REPORT.md) §Setup says.

## Running

**One task with COMPASS:**

```bash
python3 -m compass run --model gpt-6-luna --context-window 48000 --prompt "Find the CEO of each company in companies.txt." --seed my_task/ --wall-clock-s 3600 --runs-root runs
```

- `--mode` chooses `full` (v4.1, the default), `base` or `passthrough`.
- `--ablate` turns parts off. It takes a comma-separated list of `epistemic`, `budget`,
  `stopgate`, `anytime` and `autodesign`.
- `--enable evict` opts into replacing earlier user requests with references to their archived text.
  Add `rules` to keep standing instructions in those references, or `block` to carry the instructions
  and request index in every model request. Add `index` to `evict,block` to list the names each
  earlier request introduced.
- Use `--mode passthrough --enable evict,block` for standalone request management, with archived
  requests stored in the run's `compass/requests_text/` directory. This mode also accepts
  `--enable evict,block,index`.

**One task with production Codex:** the same command with `python3 -m bench.codexrun run` takes
the same flags. `python3 -m bench.codexrun run --help` lists them all.

**An experiment:**

```bash
python3 -m bench.core.experiment configs/experiments/e2d_loca_test.toml --dry-run
```

- `--dry-run` sets up the queue and lists the pending jobs without running any. Without it, the
  command runs them. `--summary` prints the results so far.
- Results go to `results/<name>/`, with a resumable queue in `jobs.sqlite`. Rerunning the same
  command resumes the queue.
- Method IDs are listed at the top of `bench/core/methods.py`. They include `codex`,
  `codex+anytime`, `adapt`, `adapt+anytime`, `codex+clm`, `codex+scroll`, `codex-nocode` (Codex
  without code-only mode), `codex+recheck` (the equal-budget control of E2g), `compass` and ablations such as `compass-noepistemic`.

**An experiment that restarts itself after service errors:**

```bash
bash bench/core/guarded_run2.sh configs/experiments/e2d_loca_test.toml e2d_loca_test
```

It requeues those runs without using an attempt, as each report's infrastructure rule says.

**The reports' tables,** for example:

```bash
python3 -m bench.analysis.paired_report results/officeqa_test --planned compass:codex+anytime,compass:codex --strata n_sources --tolerances
```

Each report gives the exact command for its tables. `python3 -m bench.analysis.figures` remakes
everything in `figures/`.

## Tests

Run the request-management tests from the repository root with Python 3.12. They use a mock
model and local fixtures.

```bash
python3 -m unittest discover -s tests -p 'test_evict.py'
```

The full suite uses files under `third_party/`. Follow the [baseline setup](BASELINES_REPORT.md#setup)
for the CLM and Scroll releases and their Python environment. The [CompLit setup](COMPLIT_SETUP.md#1-sources-and-versions)
lists the pinned dataset, upstream source, and separate Python environment. Some CompLit tests start
a local HTTP server on `127.0.0.1`.

```bash
python3 -m unittest discover -s tests
```

## Documents

| File | Contents |
|---|---|
| [COMPASS_PLAN.md](COMPASS_PLAN.md) | The design and the experiment plan, with status notes |
| [PHASE0_REPORT.md](PHASE0_REPORT.md) | Checks on Codex 0.159 and `ours`; building production Codex from scratch |
| [PHASE1_REPORT.md](PHASE1_REPORT.md) | The harness and E0, the sanity check against the ADAPT paper on LOCA |
| [PHASE2_REPORT.md](PHASE2_REPORT.md) | The base layer |
| [PHASE3_REPORT.md](PHASE3_REPORT.md) | The epistemic state and the stop-time check, built on LOCA's dev split |
| [E1_REPORT.md](E1_REPORT.md) | E1: the best-effort control (`+anytime`) on LOCA |
| [E2_REPORT.md](E2_REPORT.md) | E2 to E2g: COMPASS on LOCA, through v4.1, its ablations, ADAPT and the equal-budget test |
| [OFFICEQA_SETUP.md](OFFICEQA_SETUP.md) | OfficeQA Pro: setup, dev rounds, the test run, E4 and E5 |
| [COMPLIT_SETUP.md](COMPLIT_SETUP.md) | CompLit: setup, dev rounds, the test run, E5 and E4 |
| [DATASPACE_SETUP.md](DATASPACE_SETUP.md) | DataSpace: setup, dev, the test run, ADAPT and E5 |
| [ATTRIBUTION_REPORT.md](ATTRIBUTION_REPORT.md) | Which component the gains come from |
| [BASELINES_REPORT.md](BASELINES_REPORT.md) | The academic baselines CLM and Scroll: how they run on Codex, and their results; Codex without code-only mode |
| [OURS_README.md](OURS_README.md) | The ADAPT runner's own README |
