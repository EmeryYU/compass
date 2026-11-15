# E1 report: the anytime shell vs the bare baselines (LOCA)

2026-11-14. Experiment E1 of [COMPASS_PLAN.md](COMPASS_PLAN.md) §4.5: the cheapest control
first. How much of the baselines' shortfall is just "dare to answer"?

**Benchmark substitution.** The plan puts E1 on FQ and WANDR ≥1K. Neither can run here yet:
FQ needs the SLIDERS data, and WANDR needs OpenAI and Perplexity keys. E1 therefore ran on LOCA,
which needs no keys and already showed withholding in E0. Two things follow from that:
- the timeout half of the anytime shell could not be tested, because no LOCA run timed out
  (see Finding 3);
- E1 must be repeated on FQ/WANDR once those are available.

## Setup

| | |
|---|---|
| Methods | `codex` (production Codex 0.159.0 via `bench/codexrun`), `codex+anytime`, `adapt` (stock `ours run` 2026.11.09-166c433f), `adapt+anytime` |
| Anytime shell (Control 1) | the same never-withhold suffix on both prompts; at timeout, one resumed "final answer now" turn of up to 300 s (Codex), or the answer rendered from ADAPT's `data_structures/` (ADAPT cannot be resumed) |
| Tasks | LOCA 13 task classes (ExcelMarketResearch and SetConfCrDdl excluded, PHASE1_REPORT.md) × {8K, 256K} × 3 environment seeds (states 0–2) = 78 runs per method, 312 in all |
| Shared settings | `gpt-6-luna`, reasoning effort medium, 48K context window, subscription lane, 60 min wall clock, the same pinned model info (catalog sha256 `8339f37d…` for both runners) |
| Order and scoring | methods interleaved per task; LOCA's own evaluator on the on-disk state |
| Results | `results/e1_loca` (300 jobs) and `results/e1_loca_abtest256k` (the 12 ABTesting 256K jobs, below); summary in `results/e1_summary.json`; regenerate with `python3 -m bench.analysis.e1_report results/e1_loca results/e1_loca_abtest256k` |
| When | 2026-11-14, 06:52–09:35 UTC, concurrency 6 (4 for the ABTesting part) |

**Harness incident (no effect on scores).** Building ABTesting's 256K environment (3.3 GB of
BigQuery data) is CPU-bound, because LOCA's Python runs under Rosetta. With six builds at once,
all 12 ABTesting 256K jobs ran past the 30-minute setup limit, and no agent ever started. They
were moved to `results/e1_loca_abtest256k` (marked `moved` in `e1_loca`) and rerun there with
the same protocol. The one difference: each environment seed is built once, and every method gets
an APFS copy-on-write clone of it. The clones point to their own folders; this is checked by a
byte scan of every file, with a fresh build as fallback. E0's fresh-build runs of this task
failed in exactly the same way as these (Finding 4).

## Results

### Accuracy

| Method | 8K | 95% CI | 256K | 95% CI | Paper (8K / 256K) | All |
|---|---|---|---|---|---|---|
| `codex` | 25/39 = 64.1% | 47.2–78.8 | 13/39 = 33.3% | 19.1–50.2 | 92.9 / 69.0 | 48.7% |
| `codex+anytime` | 33/39 = **84.6%** | 69.5–94.1 | 16/39 = 41.0% | 25.6–57.9 | — | **62.8%** |
| `adapt` | 29/39 = 74.4% | 57.9–87.0 | 13/39 = 33.3% | 19.1–50.2 | 85.7 / 73.8 | 53.8% |
| `adapt+anytime` | 33/39 = **84.6%** | 69.5–94.1 | 12/39 = 30.8% | 17.0–47.6 | — | 57.7% |

### Paired comparisons (same task, scale and seed)

The cluster bootstrap resamples task class × scale, with 10,000 resamples. McNemar is the exact test on discordant pairs.

| Comparison | Scale | Wins A / B | Δ (B − A) | 95% CI | McNemar p |
|---|---|---|---|---|---|
| `codex` → `codex+anytime` | 8K | 2 / 10 | **+20.5 pts** | +7.7 to +35.9 | **0.039** |
| | 256K | 3 / 6 | +7.7 | −5.1 to +23.1 | 0.51 |
| | all | 5 / 16 | **+14.1** | +3.8 to +25.6 | **0.027** |
| `adapt` → `adapt+anytime` | 8K | 4 / 8 | +10.3 | −7.7 to +25.6 | 0.39 |
| | 256K | 4 / 3 | −2.6 | −17.9 to +10.3 | 1.00 |
| | all | 8 / 11 | +3.8 | −7.7 to +14.1 | 0.65 |
| `codex` → `adapt` | all | 10 / 14 | +5.1 | −6.4 to +16.7 | 0.54 |
| `codex+anytime` → `adapt+anytime` | all | 11 / 7 | −5.1 | −17.9 to +6.4 | 0.48 |

### Withheld final messages

These counts come from the harness's regex detector (`bench/core/outcomes.py`), which is a
heuristic; the hand check below matters.

| Method | Withheld, all runs | Among failures | Among passes | "Asks the user" flag |
|---|---|---|---|---|
| `codex` | 25/78 (32%) | 22/40 (55%) | 3/38 | 9 |
| `codex+anytime` | 19/78 (24%) | 15/29 (52%) | 4/49 | 1 |
| `adapt` | 25/78 (32%) | 22/36 (61%) | 3/42 | 3 |
| `adapt+anytime` | 20/78 (26%) | 17/33 (52%) | 3/45 | 1 |

**Hand check** (random samples, seed 7):
- 10 flagged failures: about 6–7 were real withholds (gave up after a failed query, asked the
  user for data or confirmation, or refused to act); the rest completed the task wrongly and
  matched on incidental wording.
- 10 unflagged failures: 1 was a missed withhold ("I paused before changing inventory… Which
  orders…"); the other 9 completed the task wrongly.
- All 13 flagged passes were false positives, mostly correct conditionals such as "No email was
  sent because the receipt is paid".

So the detector over-counts. Read the rates as about 0.65 × flagged + 0.1 × unflagged, roughly
40% of failures. That share is still large. The 9 → 1 drop in "asks the user" for Codex is the
clearest single effect of the suffix.

### Exits, crashes, cost

| Method | Exit reasons | Timeouts (grace turn / answer view) | ADAPT `TypeError` crash | Median input tokens (8K / 256K) | Median wall clock (8K / 256K) |
|---|---|---|---|---|---|
| `codex` | 78 completed | 0 | — | 187K / 292K | 49 s / 109 s |
| `codex+anytime` | 78 completed | 0 / — | — | 179K / 312K | 49 s / 109 s |
| `adapt` | 75 completed, 3 error | — | 3 | 344K / 431K | 115 s / 129 s |
| `adapt+anytime` | 76 completed, 2 error | — / 0 | 2 | 315K / 559K | 102 s / 181 s |

The cached share of input tokens is 84–90% for every method.

### Per task class (solved of 3 seeds)

| Task class | codex 8K | +anytime | adapt 8K | +anytime | codex 256K | +anytime | adapt 256K | +anytime |
|---|---|---|---|---|---|---|---|---|
| ABTesting | 3 | 3 | 3 | 3 | 0 | 0 | 0 | 0 |
| AcademicWarning | 2 | 2 | 3 | 3 | 1 | 1 | 2 | 3 |
| ApplyPhDEmail | 1 | 1 | 0 | 2 | 0 | 0 | 0 | 0 |
| CanvasArrangeExam | 3 | 3 | 3 | 1 | 1 | 1 | 0 | 0 |
| CanvasListTest | 2 | 3 | 3 | 3 | 0 | 0 | 0 | 0 |
| CourseAssistant | 2 | 3 | 3 | 3 | 1 | 3 | 3 | 1 |
| FilterLowSellingProducts | 2 | 3 | 2 | 3 | 3 | 3 | 2 | 2 |
| MachineOperating | 2 | 3 | 2 | 3 | 1 | 3 | 2 | 3 |
| NhlB2bAnalysis | 0 | 3 | 1 | 2 | 0 | 0 | 0 | 0 |
| PayableInvoiceChecker | 3 | 3 | 3 | 3 | 3 | 2 | 3 | 3 |
| UpdateMaterialInventory | 1 | 2 | 2 | 2 | 0 | 0 | 0 | 0 |
| WoocommerceNewWelcome | 1 | 1 | 2 | 2 | 1 | 1 | 1 | 0 |
| WoocommerceStockAlert | 3 | 3 | 2 | 3 | 2 | 2 | 0 | 0 |

## Findings

1. **"Dare to answer" recovers part of Codex's shortfall, not most of it.**
   - The suffix lifts production Codex by 14 points overall and 20.5 at 8K, both significant.
     The biggest single case is NhlB2bAnalysis 8K, 0/3 → 3/3: Codex had asked the user to
     supply "the full season" and now proceeds with the data it has.
   - At 8K, `codex+anytime` (84.6%) still trails the paper's Codex (92.9%). At 256K it is far
     behind (41.0% vs 69.0%).
   - For ADAPT, the suffix is not significant (+3.8).
   - By the plan's decision rule (§4.5): E1 does **not** recover most of the gap on LOCA, so
     the framing can still credit COMPASS with more than "answer anyway". That must be
     re-checked on FQ/WANDR, where withholding was the paper's headline problem.
2. **Withholding persists under the instruction.** Even with an explicit "never withhold"
   instruction, roughly half of the failures still end in a withheld message by the detector,
   and about 40% after the hand check. Mostly the agent gives up after a failed tool call
   ("the query failed, so I couldn't reliably calculate…"), refuses an action it finds risky,
   or asks for confirmation. A prompt alone does not stop this. That is the case for COMPASS's
   stop gate (C4), which blocks the stop itself.
3. **Agents quit very early; nothing timed out.**
   - Median runs end after 49–181 s of a 3,600 s budget, and the longest finished well within
     it.
   - So the grace turn and the answer view never fired. On LOCA, Control 1 reduces to its
     prompt suffix.
   - The lost accuracy comes from stopping early with time left, not from running out of time.
     For C4, the "converge/finalize" side matters less here than "don't stop yet": the stop gate
     and the epistemic gaps.
4. **Five task classes are unsolved at 256K by every method:** ABTesting, ApplyPhDEmail,
   CanvasListTest, NhlB2bAnalysis, UpdateMaterialInventory.
   - ABTesting: all 24 runs across E0 and E1 hit the BigQuery tool's limits (no wildcard tables;
     a compound-query limit) on 4,995 tables, then stopped. None tried per-table or batched
     queries.
   - This explains much of the 256K gap to the paper, which reports 69–74%. Whether that gap is
     partly our setup is open. Possible causes are Codex 0.159's code-mode tool calls and result
     truncation, or LOCA's mock servers.
   - Next step: one 256K task inspected end to end against a paper trace, if the authors share
     one.
5. **ADAPT's crash bug costs about 3% of its runs.** Five of 156 ADAPT runs died with
   `TypeError: unhashable type: 'list'` (PHASE0_REPORT.md F5). They are scored as failures,
   as a method outcome.
6. **Cost.** The suffix leaves Codex's cost unchanged. For ADAPT at 256K it adds +30% input
   tokens (559K vs 431K) and +40% wall clock. ADAPT uses about 1.8× Codex's input tokens at 8K.

## Caveats

- The plan's E1 benchmarks (FQ, WANDR) are not run, so the timeout-finalization half of
  Control 1 is untested.
- The withheld detector is a heuristic; rates above are the detector's, with a hand check.
  Later E3 claims need a better classifier (hand-labeled, or an LLM judge validated against hand
  labels).
- At 3 seeds × 13 tasks per scale, per-scale CIs are wide (±15–20 points).
- The 12 ABTesting 256K jobs used cached-clone environments; all other jobs used fresh builds.

## Consequences for COMPASS (P3)

- The stop gate must be conservative about what it calls "withheld". The false positives above
  (correct conditionals like "No email was sent because…") would be harmful if blocked: the
  gate tells the agent to carry out remaining steps, which could mean sending an email the task
  says not to send. The gate's patterns were narrowed accordingly before any COMPASS run (see
  PHASE3_REPORT.md). Its false-positive rate is measured on the dev split only.
- Agents stop with more than 95% of the time left. COMPASS's epistemic gaps and settle gate give
  the agent a concrete list of what is still open, instead of a general "keep going".
