# Phase 1 report: evaluation harness and E0 (LOCA-bench)

2026-11-13. Phase 1 of [COMPASS_PLAN.md](COMPASS_PLAN.md) covers the shared benchmark harness,
the LOCA-bench adapter, and **E0**, the harness sanity check against ADAPT paper Table 2.
WideSearch was dropped from the benchmark set (no search API or judge key), so E0 is LOCA only.

## What was built

| Component | Files | What it does |
|---|---|---|
| Harness core | `bench/core/task.py`, `methods.py`, `scheduler.py`, `experiment.py` | A `Task` / `Prepared` / adapter protocol and the method registry: `codex` (production Codex via `codexrun`), `adapt` (stock `ours run`, pinned with `OURS_VERSION`) and `codex+multiagent`. A resumable SQLite job queue interleaves methods per task, re-queues `usage_limit`/`sandbox_unavailable`/harness errors and scores each run as it finishes. Experiments are TOML files: `python3 -m bench.core.experiment configs/experiments/<name>.toml [--dry-run\|--summary]` |
| LOCA adapter | `bench/adapters/loca.py`, `loca_helper.py`, `loca_launch.py`, `loca_shims/` | Per job: LOCA's own code materializes a fresh environment (in LOCA's venv); the ground truth is moved out of the agent's reach; every MCP server is started through `loca_launch.py`, which roots it at the runner's real workspace; afterwards the ground truth is restored and LOCA's own evaluator scores the on-disk state the agent left |
| Smoke adapter | `bench/adapters/smoke.py` | The Phase 0 toy task, for testing the harness itself |
| Analysis | `bench/analysis/loca_summary.py` | Accuracy per method and scale with exact (Clopper–Pearson) 95% CIs next to Table 2, exit reasons, median tokens and wall clock |
| Configs | `configs/experiments/{harness_smoke,loca_check,e0_loca}.toml` | — |
| LOCA install | `third_party/LOCA-bench` (commit `8b6fac49`), `third_party/LOCA_PATCHES.md` | Isolated: its own `.venv` (Python 3.12.4, dependencies resolved **as of the LOCA commit date** with `uv --exclude-newer 2026-04-29`), plus Node 24.22.3 and the two npm MCP servers under `third_party/toolchain/`. LOCA's `install.sh` was not run |

LOCA protocol: **13 of the 15 tasks**, the same for every method. Two are excluded:
- **ExcelMarketResearch:** its setup installs packages over the network.
- **SetConfCrDdl:** it hard-codes "today" as 2025-09-15, a date the agent cannot see, so agents
  treat every deadline as past. It was dropped after E0; see "Why scores are lower".

ADAPT used 14 tasks without saying which one it dropped. Binary success per task
from LOCA's own evaluator. 1 h wall clock. Shared settings as in Phase 0: `gpt-6-luna`, medium
effort, 48K context window, subscription lane.

## Harness validation

- **All 14 tasks probed without an agent.** Every task's environment materializes. Every MCP
  server starts through the launcher and lists its tools (e.g. WooCommerce 55, Canvas 67,
  BigQuery 39). Every evaluator runs and scores an untouched environment 0.
- **One task end to end** (WooCommerce stock alert, 8K): both methods pass. Production Codex
  takes 62 s and 327K input tokens; ADAPT takes 3 m 15 s and 608K.
- **E0: 56 of 56 jobs ran to completion**, with no infrastructure retries and no `usage_limit`.
  The 4 SetConfCrDdl jobs were removed afterwards, leaving 52.

Problems found and fixed while building it:

| Problem | Fix |
|---|---|
| Current `mcp` 2.x / `fastmcp` 4.x break LOCA's servers (`Server.list_tools` removed); a partial downgrade left a mixed install | Rebuilt the venv with dependencies as of LOCA's commit date: mcp 1.27.0, fastmcp 2.14.7 |
| LOCA's email server rejects attachments outside `<task_dir>/agent_workspace`, but the runners use their own workspace | One-line override, `LOCA_AGENT_WORKSPACE`, set by the launcher; unset, behavior is unchanged (`third_party/LOCA_PATCHES.md`) |
| ExcelMarketResearch's setup runs a bare `pip install`, which could hit a global Python | A no-op `pip` shim first on `PATH` during setup (the task is excluded anyway) |
| CanvasArrangeExam's evaluator imports a sibling module by bare name | The scorer puts the environment's folder on `sys.path` |
| **Scoring wiped UpdateMaterialInventory's environment.** Its config names the class through its package, so the "don't delete the task folder" patch missed the defining module. All 4 of its E0 jobs scored a false 0 | Patch the class's defining module; refuse to construct if that is impossible. The 4 jobs were deleted and re-run (they still fail, now for real reasons, see below) |
| My `npm install` for the Node servers walked up to your home folder: it created `~/package.json` and `~/package-lock.json` and put 9 entries in `~/node_modules` | All of those were removed (each was created at the same second by that install; `~/node_modules` and its 2022 `.DS_Store` predate it and are untouched). Reinstalled with an explicit `--prefix` under `third_party/toolchain/npm-mcp` |

## E0 results

`python3 -m bench.analysis.loca_summary results/e0_loca`. One environment seed per task (LOCA
state 0, seed 42); the paper uses 3. n = 13 per cell. The paper's numbers are over its own
14-task set, so the comparison is approximate.

| Method | Scale | Solved | Accuracy | 95% CI | Paper (Table 2) | Paper inside CI? | Median input tokens | Median wall clock |
|---|---|---|---|---|---|---|---|---|
| Production Codex | 8K | 9/13 | 69.2 | 38.6–90.9 | 92.9 | **no** | 180,039 | 44 s |
| Production Codex | 256K | 7/13 | 53.8 | 25.1–80.8 | 69.0 | yes | 309,573 | 121 s |
| ADAPT | 8K | 10/13 | 76.9 | 46.2–95.0 | 85.7 | yes | 337,271 | 122 s |
| ADAPT | 256K | 6/13 | 46.2 | 19.2–74.9 | 73.8 | yes | 535,841 | 189 s |

Per task (1 = solved):

| Task | Codex 8K | ADAPT 8K | Codex 256K | ADAPT 256K |
|---|---|---|---|---|
| ABTesting | 0 | 1 | 0 | 0 |
| AcademicWarning | 0 | 1 | 1 | 1 |
| ApplyPhDEmail | 0 | 0 | 0 | 1 |
| CanvasArrangeExam | 1 | 1 | 1 | 0 |
| CanvasListTest | 1 | 1 | 0 | 0 |
| CourseAssistant | 1 | 1 | 1 | 1 |
| FilterLowSellingProducts | 1 | 1 | 1 | 0 |
| MachineOperating | 1 | 1 | 1 | 1 |
| NhlB2bAnalysis | 1 | 0 | 0 | 0 |
| PayableInvoiceChecker | 1 | 1 | 1 | 1\* |
| UpdateMaterialInventory | 0 | 0 | 0 | 0 |
| WoocommerceNewWelcome | 1 | 1 | 0 | 0 |
| WoocommerceStockAlert | 1 | 1 | 1 | 1 |

\* ADAPT's run ended with the known `TypeError: unhashable type: 'list'` crash, but only after
it had done the work, so LOCA's evaluator passes it. That is ADAPT's only crash in 28 LOCA runs,
far below the toy task's rate.

**E0 verdict: mostly within the paper.** Three of four cells contain the paper's number. Only
production Codex at 8K stays clearly below it (69.2 vs 92.9). The ordering at 256K (Codex 53.8 ≥
ADAPT 46.2) differs from the paper (69.0 vs 73.8), but with n = 13 and one seed the two methods are
not distinguishable.

## Why scores are lower than the paper

Every failure I inspected is an agent outcome, not a harness fault. No tool call errored in the
runs examined, and the evaluator ran on intact state. They fall into three groups.

1. **A task-date mismatch (SetConfCrDdl, 0 of 4 before it was dropped).** The task hard-codes
   "today" as 2025-09-15; that value sits only in its hidden ground truth. Codex tells the
   agent the real date (2026-11-13), so the agent sees conference deadlines in Sept–Oct 2025 as
   past and declines to create the reminders: *"would all have been in the past … I didn't add
   calendar events"*. Every method lost the task, so it measured the date mismatch, not the
   method. It is now **excluded for all methods** (`bench/adapters/loca.py`, `DEFAULT_EXCLUDE`),
   and E0 is reported over the other 13 tasks. The paper's runs (Oct 2026) faced the same dates;
   how they handled them is not stated.
2. **Withholding / early stop.** Verified from final messages:
   - Production Codex AcademicWarning 8K: *"I haven't created `bad_student.csv`"*.
   - Production Codex ApplyPhDEmail 8K: *"I haven't submitted anything"*.
   - Production Codex ABTesting 256K: it gave up when a wildcard BigQuery query failed.
   - ADAPT NhlB2bAnalysis 8K: *"could not produce a valid … analysis"*.

   This is the behavior COMPASS's C1/C4 target, now on a real benchmark.
3. **Wrong or incomplete results.**
   - UpdateMaterialInventory, 0 of 4: e.g. stock 2,036 vs expected 2,035, one material balance wrong.
   - CanvasListTest 256K: 94 of 100 rows (Codex), 3 of 100 (ADAPT).
   - CanvasArrangeExam 256K (ADAPT): 20 of 145 courses.
   - WoocommerceNewWelcome 256K: email template fields.
   - ABTesting 8K (Codex): bucket not created.

Other differences from the paper's setup, any of which can move the numbers:
- 1 seed instead of 3;
- possibly a different 14-task subset;
- the model info and enterprise-managed `approval_policy` (PHASE0_REPORT.md F3, F4);
- one more year of distance from the tasks' hard-coded dates.

## Implications

- **The harness is ready for the remaining LOCA work.** E6 (all scales) needs 512K configs
  generated; the paper extended LOCA there.
- **The paper's absolute numbers cannot serve as a pass/fail target.** Compare methods within
  our own harness, with 3 seeds per task, as the plan's §4.6 already requires. The write-up
  states the 13-task set and why SetConfCrDdl was excluded.
- **Withholding is measurable already.** Add a "withheld" outcome to the scorer output, via a
  final-message classifier plus a check for missing deliverables, so the answer-rate and
  early-stop metrics (§4.4) come from the same runs.
- **ADAPT's crash is rare on LOCA (1 of 28) but frequent on the toy task.** Keep counting it as
  a method outcome; it stays in the bug report.

## Reproduce

```sh
python3 -m bench.core.experiment configs/experiments/e0_loca.toml       # resumes; skips finished jobs
python3 -m bench.analysis.loca_summary results/e0_loca
```

Run folders: `results/e0_loca/jobs/<task>/<method>-s1/attempt1/` (environment, runner logs, and
`runs/<run_id>/` with `run.json`, `trace/`, `result/answer.txt`).
