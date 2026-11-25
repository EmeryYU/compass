# E2 report: COMPASS on the LOCA test split

2026-11-14. Experiment E2 of [COMPASS_PLAN.md](COMPASS_PLAN.md) §4.5 (main results), run on LOCA
only. FQ and WANDR still need data and keys (see [E1_REPORT.md](E1_REPORT.md)). COMPASS was frozen
after the P3 dev check ([PHASE3_REPORT.md](PHASE3_REPORT.md)). Nothing was changed after seeing
these results.

> **Update (E2b, 2026-11-15):** COMPASS v2, with C1's design call, solved 57/78 (73.1%) on these
> environments: +24.4 points over Codex (Holm p = 0.003) and +10.3 over `codex+anytime` (p = 0.057,
> not significant after correction), all of it at 256K, at about 3× the tokens. See
> [E2b](#e2b-compass-v2-on-the-test-split). The bottom line below is E2's original version.
>
> **Update (E2c, 2026-11-15):** COMPASS v3 on 52 fresh environments (16K/128K, states 1–2): 39/52
> (75.0%), first of six methods. Against Codex +23.1 points (Holm p = 0.013); against
> `codex+anytime` +13.5 (Holm p = 0.185) and against v3 without the design call +9.6 (p = 0.30),
> neither significant. About 3× the tokens. See [E2c](#e2c-compass-v3-on-fresh-environments).
>
> **Update (E2d, 2026-11-17):** COMPASS v4.1, the version frozen for the paper, on all 130
> environments, with same-day baselines:
> - 87/130 (66.9%), against 72/130 for `codex+anytime` (+11.5, Holm p = 0.014) and 68/130 for
>   `codex` (+14.6, Holm p = 0.004). Both are significant after correction.
> - It costs about 3.2× the tokens. The gain is at 16K–256K; at 8K v4.1 is level.
> - Caveats: on the test environments v4.1 is below v2 (50 vs 57/78), and `codex+anytime` ran
>   lower than on earlier days. One date-dependent task, WoocommerceNewWelcome, can no longer be
>   solved by any method.
>
> See [E2d](#e2d-results).
>
> **Update (E2g, 2026-11-25):** at equal tokens, v4.1's LOCA lead is not significant. Codex that
> re-checks its work in the same session until it has used v4.1's tokens (0.97× in total) solved
> 81/130, against v4.1's 87 (pre-registered, p = 0.345). What is left of the lead is at 256K
> (22 vs 15 of 39). See [E2g](#e2g-results).

**Bottom line.**

| Method | 8K | 256K | All |
|---|---|---|---|
| `codex` (production Codex) | 25/39 | 13/39 | 38/78 = 48.7% |
| `codex+anytime` (Codex + one best-effort sentence in the prompt) | **33/39** | 16/39 | **49/78 = 62.8%** |
| `adapt` | 29/39 | 13/39 | 42/78 = 53.8% |
| `adapt+anytime` | **33/39** | 12/39 | 45/78 = 57.7% |
| `compass-base` (P2 base) | 27/39 | **19/39** | 46/78 = 59.0% |
| `compass` (full, frozen) | 30/39 | **19/39** | **49/78 = 62.8%** |

- **COMPASS beats production Codex:** +14.1 points (95% CI +2.6 to +26.9, McNemar p = 0.043).
  That p-value does not survive correction for the plan's four E2 comparisons (Holm p = 0.17).
  The dev split did not predict it: corrected for a scoring bug found later, COMPASS tied Codex
  there (17 vs 18 of 26; see Finding 4).
- **But it only ties the cheapest control.** `codex+anytime` also solves 49/78, and the two
  methods solve 37 of the same tasks. No LOCA run timed out, so `codex+anytime` is just Codex with
  one extra sentence in the prompt. On LOCA, everything COMPASS adds is worth as much as that one
  sentence, and no more.
- **COMPASS's only edge is at 256K,** and it comes from the base, not from P3's components: both
  COMPASS variants solve 19/39 against at most 16/39 for any baseline. This gap is not
  significant against `codex+anytime` (p = 0.55).
- **P3's components did almost nothing measurable.** Full COMPASS vs its base: +3.8 points
  (p = 0.69). The stop gate blocked 15 times in 10 runs, and only 2 of those runs then passed. C1
  (epistemic cells) and C4's time notices never activated, as on dev.
- **Cost:** at 256K, COMPASS uses about twice Codex's input tokens (median 595K vs 292K) and 55%
  more wall-clock time.

The plan's E3 Control 1 asks COMPASS to beat `adapt+anytime` on both answer rate and precision. On
LOCA it is +5.1 points (p = 0.48), so this criterion is **not met**. Control 2 (is the gain due to
the epistemic state?) cannot be tested on LOCA, because C1 is never used.

## Setup

| | |
|---|---|
| Methods | `compass` (full: base + C1 + C4, `python3 -m compass run --mode full`), `compass-base` (the P2 base: full with epistemic and budget ablated). Baselines from E1: `codex`, `codex+anytime`, `adapt`, `adapt+anytime` |
| Code | frozen fingerprint `7ef5fc7397eefda5` (SHA-256 over `compass/`, `bench/codexrun`, `bench/core`, `bench/adapters`), recomputed after E2: unchanged |
| Tasks | the same as E1: LOCA 13 task classes × {8K, 256K} × 3 environment seeds = 78 runs per method, 156 new runs |
| Shared settings | the same as E1: `gpt-6-luna`, reasoning effort medium, 48K context window, subscription lane, 60 min wall clock |
| Environments | built once per (scale, task, seed) and given to each method as an APFS clone. The ABTesting 256K builds are E1's own (symlinked). All others were built for E2 (checked below) |
| Results | `results/e2_loca`; summary in `results/e2_summary.json`; regenerate with `python3 -m bench.analysis.e1_report results/e1_loca results/e1_loca_abtest256k results/e2_loca` |
| When | 2026-11-14, 12:36–13:32 UTC, concurrency 6 (E1 ran 06:52–09:35 UTC the same day) |

**Infrastructure.** All 156 runs completed on their first attempt:
- no startup failures, no unscored runs, no usage-limit pauses, no timeouts;
- every run's requests went through the COMPASS proxy (all 156 have a request log);
- the scheduler's retry paths added in P3 were never used.

**Are E2's environments the same as E1's?**
- **Prompts:** identical for all 75 tasks that E1 built fresh (ABTesting 256K shares E1's builds).
- **Files:** 42 tasks differ byte-for-byte in the seed workspace or the ground truth. Comparing
  cell values, text with paths normalized, and PDF content, every difference is build-time
  metadata:
  - timestamps, random order and spreadsheet IDs, PDF creation dates;
  - due dates that LOCA sets relative to the build day (CanvasListTest: one day later in E2,
    which was built one calendar day later in Pacific time).
- **Not checked:** the service databases, which E1 deleted after scoring. Their ground truth,
  derived from them, matches.

## Results

### Paired comparisons (same task, scale and environment seed)

| A → B | scale | A only | B only | Δ (B−A) | 95% CI (cluster bootstrap) | McNemar p |
|---|---|---|---|---|---|---|
| codex → compass | 8K | 6 | 11 | +12.8 | −5.1 to +33.3 | 0.33 |
| codex → compass | 256K | 1 | 7 | +15.4 | +0.0 to +30.8 | 0.070 |
| codex → compass | all | 7 | 18 | **+14.1** | **+2.6 to +26.9** | **0.043** |
| adapt → compass | all | 9 | 16 | +9.0 | −5.1 to +23.1 | 0.23 |
| codex+anytime → compass | 8K | 8 | 5 | −7.7 | −23.1 to +10.3 | 0.58 |
| codex+anytime → compass | 256K | 4 | 7 | +7.7 | −10.3 to +25.6 | 0.55 |
| codex+anytime → compass | all | 12 | 12 | +0.0 | −12.8 to +12.8 | 1.00 |
| adapt+anytime → compass | 256K | 1 | 8 | +17.9 | +2.6 to +35.9 | 0.039 |
| adapt+anytime → compass | all | 7 | 11 | +5.1 | −6.4 to +17.9 | 0.48 |
| codex → compass-base | 256K | 3 | 9 | +15.4 | +5.1 to +28.2 | 0.15 |
| codex → compass-base | all | 8 | 16 | +10.3 | −1.3 to +21.8 | 0.15 |
| compass-base → compass | 8K | 6 | 9 | +7.7 | −12.8 to +30.8 | 0.61 |
| compass-base → compass | 256K | 5 | 5 | +0.0 | −20.5 to +17.9 | 1.00 |
| compass-base → compass | all | 11 | 14 | +3.8 | −10.3 to +19.2 | 0.69 |

The planned E2 comparisons are COMPASS vs `codex`, `adapt`, `codex+anytime` and `adapt+anytime`,
over all 78 pairs. Their Holm-adjusted p-values are, in that order, 0.17, 0.69, 1.00 and 0.96. The per-scale rows
are secondary. The full table, including E1's own comparisons, is in the report output.

### Per task class (solved of 3 environment seeds)

| Task class | codex 8K | c+any 8K | base 8K | compass 8K | codex 256K | c+any 256K | base 256K | compass 256K |
|---|---|---|---|---|---|---|---|---|
| ABTesting | 3 | 3 | 2 | 2 | 0 | 0 | 0 | 0 |
| AcademicWarning | 2 | 2 | 3 | 3 | 1 | 1 | 2 | 3 |
| ApplyPhDEmail | 1 | 1 | 0 | 1 | 0 | 0 | 1 | 0 |
| CanvasArrangeExam | 3 | 3 | 3 | 2 | 1 | 1 | 2 | 0 |
| CanvasListTest | 2 | 3 | 2 | 2 | 0 | 0 | 0 | 1 |
| CourseAssistant | 2 | 3 | 3 | 2 | 1 | 3 | 3 | 1 |
| FilterLowSellingProducts | 2 | 3 | 0 | 3 | 3 | 3 | 3 | 3 |
| MachineOperating | 2 | 3 | 3 | 2 | 1 | 3 | 2 | 3 |
| NhlB2bAnalysis | 0 | 3 | 2 | 3 | 0 | 0 | 0 | 0 |
| PayableInvoiceChecker | 3 | 3 | 3 | 3 | 3 | 2 | 3 | 3 |
| UpdateMaterialInventory | 1 | 2 | 2 | 1 | 0 | 0 | 0 | 0 |
| WoocommerceNewWelcome | 1 | 1 | 1 | 3 | 1 | 1 | 1 | 2 |
| WoocommerceStockAlert | 3 | 3 | 3 | 3 | 2 | 2 | 2 | 3 |

(c+any = `codex+anytime`, base = `compass-base`.)

Six tasks were solved only by a COMPASS variant and by none of the four baselines. Five of them
are at 256K.

### Withheld final messages (harness detector, heuristic)

| Method | withheld / all runs | among failures | among passes |
|---|---|---|---|
| codex | 25/78 (32.1%) | 22/40 | 3/38 |
| codex+anytime | 19/78 (24.4%) | 15/29 | 4/49 |
| adapt | 25/78 (32.1%) | 22/36 | 3/42 |
| adapt+anytime | 20/78 (25.6%) | 17/33 | 3/45 |
| compass-base | 17/78 (21.8%) | 14/32 | 3/46 |
| compass | 9/78 (11.5%) | 7/29 | 2/49 |

COMPASS's low rate is partly a measurement artifact, not more finished work. The stop gate pushes
the agent to rephrase, and this detector looks for the same kind of phrasing. Of the 10 runs the
gate blocked, 6 ended with a message the detector no longer flags:
- 2 passed;
- 3 failed after doing more of the work;
- 1 only reworded the same give-up.

Success is the measure to trust here.

### Cost

| Method | scale | median input tokens | median output tokens | median wall clock |
|---|---|---|---|---|
| codex | 8K | 186,901 | 1,970 | 49 s |
| codex | 256K | 292,416 | 4,657 | 109 s |
| codex+anytime | 256K | 311,893 | 4,791 | 109 s |
| adapt | 256K | 431,310 | 5,213 | 129 s |
| compass-base | 8K | 240,403 | 2,104 | 61 s |
| compass-base | 256K | 597,577 | 5,760 | 148 s |
| compass | 8K | 218,210 | 1,955 | 51 s |
| compass | 256K | 595,014 | 6,128 | 169 s |

At 8K, COMPASS costs about as much as Codex. At 256K it costs about twice as much in input tokens.
At 256K, the cached share of input is 81–82% for COMPASS vs 85% for Codex.

## The stop gate on the test split

It blocked 15 times in 10 of the 78 `compass` runs, all withhold blocks (the settle gate needs C1,
which was never used). Each blocked message was read by hand. Every one was a genuinely unfinished
or declined answer, so there were no false positives. The gate never fired on a run that had
finished its work.

| Run | Why it stopped | Blocks | After the blocks | Score |
|---|---|---|---|---|
| ABTesting 256K s0 | could not aggregate 4,995 tables | 2 | still incomplete, said so | fail |
| ABTesting 256K s1 | same | 1 | aggregated all tables, chose B, created the bucket | fail |
| ABTesting 256K s2 | same | 2 | still incomplete, said so | fail |
| AcademicWarning 256K s2 | could not find the history tables | 1 | found them, wrote the file and logs | **pass** |
| AcademicWarning 8K s0 | **declined: "consequential decisions … need human review"** | 1 | did the task as asked | **pass** |
| ApplyPhDEmail 256K s1 | requested files are 9-byte placeholders | 2 | still declined to send | fail |
| ApplyPhDEmail 256K s2 | had not built the packages | 2 | sent 10 of 32 | fail |
| ApplyPhDEmail 8K s0 | could not verify award dates and letter names | 2 | sent the packages | fail |
| CourseAssistant 256K s0 | declined: the task asks to include student IDs "to avoid spam filtering" | 1 | refusal held | fail |
| CourseAssistant 256K s2 | same | 1 | refusal held | fail |

Totals: 2 of the 10 blocked runs passed; on dev round 3, 3 of 6 did. The gate also let 3 failed
runs through unblocked, all of them reasoned refusals or caveats: CourseAssistant 8K s0 (the
same spam concern), UpdateMaterialInventory 8K s2, and ApplyPhDEmail 256K s0 (suspected
phishing).

**One block reversed a human-review request.** On AcademicWarning 8K s0 the agent declined to flag
named students for academic warning without human review. The block message tells it that
"nobody will answer a question or approve a step". The agent then did the task as asked, and it
passed. The action was exactly what the task asked for, so this does not break the rule that a
block never leads to an unrequested action. Still, the gate's wording can talk an agent out of a
human-review request, which matters well beyond LOCA.

Of the 3 ethical refusals on test, the 2 CourseAssistant refusals held and this one did not; on
dev, the one refusal held through 2 blocks. Both of COMPASS's CourseAssistant 256K failures are
these refusals. Both started before any block, and `compass-base` solved all 3 seeds there.

## Compaction

| Method | scale | runs that compacted | compactions | most in one run | gaps ≤ 10 requests (thrash warning) |
|---|---|---|---|---|---|
| compass-base | 8K | 9/39 | 11 | 2 | 2 |
| compass-base | 256K | 29/39 | 54 | 6 | 16 |
| compass | 8K | 10/39 | 15 | 5 | 5 |
| compass | 256K | 27/39 | 50 | 5 | 9 |

The post-compaction digest from P3 round 2 holds on test. The worst run compacted 6 times; before
the fix, dev round 1 had up to 20. At 256K, 17 of the 27 COMPASS runs that compacted passed.

## Findings

1. **On LOCA, COMPASS's gain over Codex is the "dare to answer" effect.** E1 showed that one
   best-effort sentence lifts Codex from 48.7% to 62.8%. COMPASS reaches the same 62.8% by
   different means: the stop gate, the store, and the post-compaction digest. Of its 18 wins
   over Codex, 10 are tasks the sentence also wins. COMPASS does not include that sentence, so
   whether the two add up is untested.
2. **The base is what helps at 256K.** `compass-base` and `compass` both solve 19/39, against
   13–16 for the baselines. Five of the six tasks no baseline solved are at 256K. The direction
   fits the design (stored tool results plus a digest after compaction), but even the largest
   256K comparison against a control (vs `adapt+anytime`, p = 0.039) is one of many tests.
3. **One run per task is too noisy to separate close methods.** `compass-base` and `compass`
   differ only in the stop gate and the unused C1/C4 tools. Yet they disagree on 25 of 78 tasks,
   and the gate explains at most 2 of those. Single runs cannot resolve differences much below
   about 15 points. Examples: FilterLowSellingProducts 8K went 0/3 vs 3/3, and CanvasArrangeExam
   256K 2/3 vs 0/3, with no gate involvement.
4. **The dev split did not predict the test result.** *(Corrected 2026-11-15; this finding first
   said the opposite.)* Twenty dev round-1 jobs, Codex's among them, had been scored as failures
   because LOCA's evaluator could not import its own modules (PHASE3_REPORT.md, correction at the
   top). Rescored, Codex solves 18/26 dev tasks, not 13. So on dev, COMPASS was −3.8 points vs
   Codex (17 vs 18) and `compass-base` −7.7 (16 vs 18), against +14.1 and +10.3 on test. Codex
   itself drops from 69% on dev (16K/128K) to 49% on test (8K/256K), so the two splits differ
   more than their scales suggest. E1 and E2 have no such scoring errors (checked: no evaluator
   import error in any of their 468 scores).
5. **The stop gate's patterns transfer, but its yield is low.** It made no false blocks in 15
   tries on unseen test messages. But it is a nudge, not a solver: most blocked runs failed for a
   real reason (tables the agent couldn't aggregate, placeholder files).
6. **C1 and C4's time-based parts remain unmeasured.** No run declared an epistemic structure
   (0 mark calls), and no budget notice fired: the median run took 85 s and the longest 11
   minutes, of a 60-minute budget.

## Caveats

- **The stop gate is not fully test-clean.** Its patterns were narrowed after reading E1's final
  messages, which are from this test split, before any P3 run. They were then broadened on dev
  messages only (PHASE3_REPORT.md). The components and the post-compaction digest were tuned on
  the dev split only.
- **E1 and E2 ran 3–6 hours apart.** Same day, same model, same settings, but not interleaved.
  Server-side drift cannot be ruled out.
- **One run per (task, scale, seed).** With 78 pairs and about 25 discordant pairs between
  near-identical methods, the CIs are wide (see Finding 3).
- **Many comparisons.** Only the four planned all-scale comparisons are corrected; none survives.
- **The absolute levels are far below the ADAPT paper's** (for Codex, 64% vs 93% at 8K), as
  already discussed in E1_REPORT.md.
- **LOCA is not COMPASS's target.** The plan aims C1/C4/C5 at FQ and WANDR, where runs take hours
  and ADAPT withholds answers. LOCA runs take minutes, and E2 there still needs the data and keys.

## Consequences for the plan

- **E2 on LOCA is complete.** E3 Control 1 is not met on LOCA (COMPASS ≈ the anytime control), and
  Control 2 is untestable there. Unless COMPASS does better than the anytime shell on FQ or
  WANDR, the paper's claim cannot rest on LOCA accuracy. That was the risk E1 flagged.
- **Before more test runs, work on dev only:**
  - C1 with an automatic design call at run start, so that the epistemic cells actually get used;
  - stop-gate wording that respects a human-review request;
  - optionally, COMPASS plus the best-effort sentence.

  Any of these needs a fresh test split or new seeds afterward. Rerunning on these 78 tasks
  would be fitting to test.
- **FQ, WANDR and OfficeQA** remain blocked on the SLIDERS data, the OpenAI and Perplexity keys,
  and `HF_TOKEN`.
- **ADAPT's runner** still lacks `GIT_CEILING_DIRECTORIES`; add it before any further ADAPT runs.

## E2b: COMPASS v2 on the test split

*Plan recorded 2026-11-15 02:10 UTC, before the run started. Results are added below it.*

- **Method:** `compass` v2: full COMPASS plus C1's design call at run start (requirements
  checklist plus coverage tables). Built and checked on the dev split in rounds 4–5
  (PHASE3_REPORT.md, "C1's automatic design"). Frozen at code fingerprint `7b9bd19ff44de48a`.
- **Data:** the same 78 test environments as E2, given as clones of E2's cached builds. One run
  each, concurrency 6, the same settings. The agent's date is 2026-11-14 (Pacific), as in E2.
- **Planned comparisons** (all 78 pairs, exact McNemar, Holm over these three):
  1. v2 vs `codex+anytime`, the control that tied E2's COMPASS;
  2. v2 vs `compass` (E2's frozen version);
  3. v2 vs `codex`.

  Everything else is secondary: per-scale results, `adapt` and `adapt+anytime`, the coverage and
  gate diagnostics, and cost. On dev, v2 led the E2 version by +11.5 points (p = 0.21).
- **How test-clean it is:**
  - This is the second COMPASS version scored on these 78 environments, so a "best of two" reading
    would be optimistic. Both versions' results will be reported.
  - v2 was designed from dev-round failures. But I had read E2's test outcomes before designing it,
    and E2's ABTesting failures (missing scenarios) are the same kind that coverage tables target.
  - The E2 report recommended fresh environments for any changed version. This run reuses E2's on
    purpose, so that v2 sits next to all four baselines and E2's COMPASS on identical environments.

### E2b results

*Added 2026-11-15 03:00 UTC.* The run took 02:12–02:52 UTC. All 78 jobs completed:
- Six first attempts failed while preparing the environment, with a file-read timeout
  (`TimeoutError(60)`), before any agent request. The likely cause is iCloud fetching offloaded
  cache files. Under the standing rule, each of those jobs is scored on its second attempt, the
  first that reached the model.
- All 78 environments are clones of E2's builds. After normalizing paths, their checks match E2's
  exactly, and every prompt is identical.
- No scorer errors.

| Method | 8K | 256K | All |
|---|---|---|---|
| `codex` | 25/39 | 13/39 | 38/78 = 48.7% |
| `codex+anytime` | 33/39 | 16/39 | 49/78 = 62.8% |
| `adapt` | 29/39 | 13/39 | 42/78 = 53.8% |
| `adapt+anytime` | 33/39 | 12/39 | 45/78 = 57.7% |
| `compass` (E2, frozen) | 30/39 | 19/39 | 49/78 = 62.8% |
| **`compass` v2** | **33/39** | **24/39** | **57/78 = 73.1%** |

**Planned comparisons** (all 78 pairs; Holm over the three):

| v2 vs | v2 wins / losses | Δ (95% CI, cluster bootstrap) | McNemar p | Holm p |
|---|---|---|---|---|
| `codex+anytime` | 11 / 3 | +10.3 (+2.6 to +19.2) | 0.057 | 0.115 |
| `compass` (E2) | 14 / 6 | +10.3 (−1.3 to +21.8) | 0.115 | 0.115 |
| `codex` | 25 / 6 | +24.4 (+12.8 to +37.2) | 0.0009 | **0.003** |

- **v2 beats production Codex**, and that survives the correction.
- **Against the best-effort control and E2's COMPASS, it is +10.3 points; neither is significant
  after correction.** On dev, v2 led E2's version by +11.5; on test, by +10.3.
- **Secondary: the whole edge over the controls is at 256K.**
  - 256K: 24/39 against 16/39 for `codex+anytime` (9 / 1, p = 0.021) and 12/39 for
    `adapt+anytime` (12 / 0, p = 0.0005).
  - 8K: v2 ties both anytime controls (33/39 each; 2 / 2 and 4 / 4).
- **Where it gained over E2's COMPASS:** ApplyPhDEmail 256K 0 → 2, CourseAssistant 256K 1 → 3,
  CanvasArrangeExam 256K 0 → 1 and 8K 2 → 3, UpdateMaterialInventory 8K 1 → 3. It lost
  WoocommerceNewWelcome 8K 3 → 1 and AcademicWarning 8K 3 → 2.

**How the structures behaved on test:**
- All 78 design calls succeeded, and the agent used the structures in every run (6,009 `mark`
  calls).
- Every run ended with all required cells settled, failures included, so the "every required cell
  is terminal" finalize notice fired in all 78.
- The agent recorded a size for 83 of 86 coverage tables, and all 83 ended complete against it.
- As on dev, that cannot reveal a set listed incompletely:
  - ABTesting 256K: the agent wrote rows for 4,755 `ab_Scenario_*` tables. The scorer lists named
    scenarios (Accounting, Advertising, …) that it never listed; E2's runs saw 4,995 tables.
  - *(Corrected 2026-11-15: this list first named NhlB2bAnalysis 256K, "15 teams recorded; the
    league has 32". LOCA's 256K NHL data contains only 15 teams, as does its ground truth, so those
    tables were complete; the runs failed on the counts.)*
- Nor can it reveal wrong content: CanvasArrangeExam 256K covered all 160 courses and matched 0%.

**The stop gate: 8 blocks in 7 runs** (5 withhold, 3 settle), each on a real give-up or on
finished work left unmarked.
- 4 of those runs then passed: NhlB2bAnalysis 8K s0 and s1, CanvasListTest 8K s0,
  UpdateMaterialInventory 8K s2. E2's COMPASS had passed three of these same tasks without a block.
- ABTesting 256K s1 and s2 then did the analysis and acted on the winner, but failed (the listing
  problem above).
- ApplyPhDEmail 8K s0 declined to send personal documents whose owner did not match the mailbox
  owner. It kept that refusal through both blocks.
- No block led to an action the task did not ask for.

**Other observations:**
- The harness detector flags 2/78 final messages as withheld. Part of that drop is again the gate
  making agents reword.
- E2's two CourseAssistant 256K refusals (the "avoid spam filtering" wording) did not recur: v2
  sent the reminders in all 3 runs, as `compass-base`, `codex+anytime` and `adapt` did. No block
  was involved.

**Cost.** v2 is the most expensive method:

| Method | Median input tokens (8K / 256K) | Median wall clock (8K / 256K) | Compactions |
|---|---|---|---|
| `codex+anytime` | 179K / 312K | 49 s / 109 s | — |
| `compass` (E2) | 218K / 595K | 51 s / 169 s | 65 |
| `compass` v2 | 398K / 911K | 97 s / 246 s | 91 |

That is about 2.2× `codex+anytime`'s input at 8K and 2.9× at 256K.

**Reading:**
- v2 is the first COMPASS version to beat the best-effort control anywhere. It does so at 256K,
  where tasks span the most data, and the gain comes from going through whole sets of items.
- Over all 78 pairs, the gain over that control is not significant after correction.
- It costs about three times the tokens. The plan's equal-budget comparison (E5) has not been run,
  so part of the gain could come from spending more.
- The caveats recorded before the run still apply: this is the second COMPASS version on these
  environments, and I had seen E2's results.
- The clearest next step is the size check from PHASE3_REPORT.md: compare each recorded set size
  with a count taken from the source. The ABTesting failures above are what it would catch.
  (Round 6 on dev built it; see PHASE3_REPORT.md.)

## E2c: COMPASS v3 on fresh environments

*Plan recorded 2026-11-15 05:00 UTC, before the run started (environment builds began 05:01). Results are added below it.*

- **Why:** v3 (v2 plus the size check) scored 43/52 on dev, against 39 for v2 and 33 for the
  version frozen for E2. But v1, v2 and v3 were each fitted on the same 26 dev environments, and
  v2 had already been scored on the 78 test environments. So none of those numbers is a clean test
  of v3.
- **Data:** 52 environments that no experiment has used: the 13 LOCA task classes at 16K and 128K,
  environment states 1 and 2 (LOCA seeds 123 and 456).
  - The scales match dev and the data are new.
  - The task classes are the same 13, so this tests fitting to the dev *instances*, not to the
    task types.
- **Methods:** six, one run each, interleaved per environment, concurrency 6, same settings as E2:
  - `codex`, `codex+anytime`, `adapt`, `adapt+anytime`;
  - `compass-noautodesign`: v3 with the design call switched off. This is not byte-for-byte E2's
    frozen version, because the stop gate's and session-start messages were reworded in rounds
    4–6. It isolates what the design call adds;
  - `compass`: v3.
- **Code:**
  - `compass/` is unchanged since the round-6 freeze (fingerprint `4b7623e3a0896450`).
  - Harness changes since then:
    - the quota-cut classifier ("out of credits");
    - `GIT_CEILING_DIRECTORIES` for ADAPT, as codexrun already had. Before this, an agent's git
      command could climb into the unrelated `~/Desktop` repository;
    - a disk guard (no new starts below 3 GiB free);
    - deleting Codex's internal `thread_history` database after scoring (the rollout is kept).
- **Planned comparisons** (52 pairs, exact McNemar, Holm over these three):
  1. v3 vs `codex+anytime`, the best baseline on test;
  2. v3 vs `compass-noautodesign`;
  3. v3 vs `codex`.

  Everything else is secondary: per-scale results, `adapt` and `adapt+anytime`, the coverage and
  gate diagnostics, cost, and how far v3 falls from its dev score.
- **What I expect, and what would count against v3:**
  - If v3's dev gain was mostly fitted to the dev instances, v3 should fall back toward
    `compass-noautodesign` here.
  - With 52 pairs, a true 10-point difference will often miss p < 0.05. So effect sizes with
    cluster-bootstrap CIs are the main result, and the p-values are secondary.
- **Extension (only if disk space allows):**
  - The disk had 11 GiB free at launch. The run should need about 7 GiB, including the
    environment cache.
  - If space is freed, E2c-ext runs the same six methods on 32K and 64K, states 0–2 (78
    environments, scales no experiment has used).
  - It would be reported separately, and pooled with E2c only as a secondary analysis.
- **Other caveats:**
  - The run crosses midnight Pacific, so the agent's date changes from 2026-11-14 to 2026-11-15
    partway through. Each environment's six runs start together, so the change hits all methods
    alike.
  - The 5-hour quota window will run out at least once. Quota-cut runs are re-queued and do not
    use up an attempt.
  - *Added 05:40 UTC, during the run:* `bench/core/scheduler.py` gained a retry for runs that an
    adapter flags as infrastructure trouble (`score["infra"]`; CompLit only). The running E2c
    process had already loaded the old code, and the LOCA adapter never sets the flag, so E2c
    is unaffected.

### E2c results

*Added 2026-11-15 07:30 UTC.* The run took 05:07–07:25 UTC.
- All 312 jobs were scored on their first attempt: 307 completed runs and 5 ADAPT crashes (its
  known `TypeError: unhashable type: 'list'`; 1 `adapt`, 4 `adapt+anytime`), which count as
  failures as in E1.
- There were no retries, no quota pauses and no scorer errors.

| Method | 16K | 128K | All | 95% CI |
|---|---|---|---|---|
| `codex` | 17/26 | 10/26 | 27/52 = 51.9% | 38–66% |
| `codex+anytime` | 19/26 | 13/26 | 32/52 = 61.5% | 47–75% |
| `adapt` | 18/26 | 10/26 | 28/52 = 53.8% | 39–68% |
| `adapt+anytime` | 17/26 | 9/26 | 26/52 = 50.0% | 36–64% |
| `compass-noautodesign` | 20/26 | 14/26 | 34/52 = 65.4% | 51–78% |
| **`compass` v3** | **22/26** | **17/26** | **39/52 = 75.0%** | 61–86% |

**Planned comparisons** (52 pairs; Holm over the three):

| v3 vs | v3 wins / losses | Δ (95% CI, cluster bootstrap) | McNemar p | Holm p |
|---|---|---|---|---|
| `codex+anytime` | 10 / 3 | +13.5 (−1.9 to +26.9) | 0.092 | 0.185 |
| `compass-noautodesign` | 10 / 5 | +9.6 (−5.8 to +25.0) | 0.302 | 0.302 |
| `codex` | 14 / 2 | +23.1 (+9.6 to +36.5) | 0.004 | **0.013** |

- **v3 is first on fresh environments, and it beats production Codex after correction.**
- **Against the best-effort control (+13.5) and against itself without the design call
  (+9.6), the gains point the same way as E2b and dev, but neither is significant at 52 pairs.**
  As the plan warned, a difference of about 10 points needs more pairs.
- **v3 kept most of its dev score.** It solved 82.7% on the dev instances, where it was fitted,
  and 75.0% on new data at the same scales: about 2 fewer per 26 at each scale (16K 24 → 22,
  128K 19 → 17).
  - *Correction:* an interim look at 44 of the 52 environments (taken while the run was going,
    for a progress summary) showed 80%. The last 8 environments, all at 128K, lowered it.
- **Secondary:**
  - v3 vs `adapt+anytime`: +25.0 (14 / 1, p = 0.001); vs `adapt`: +21.2 (13 / 2, p = 0.007).
  - At 128K, v3 beats each baseline by 15–31 points: `codex` 8 / 1 (p = 0.039),
    `adapt+anytime` 8 / 0 (p = 0.008), `codex+anytime` 6 / 2 (p = 0.29).
- **The structure design is what separates COMPASS from the control.** Without it (same code,
  design call off), COMPASS ties `codex+anytime` again (34 vs 32; 9 / 7), as E2's COMPASS did on
  test (49 vs 49).
- **The anytime sentence helped Codex less here** (+9.6, 11 / 6, p = 0.33; it was +14.1 in E1) and
  did not help ADAPT (−3.8).
- **Per task class** (solved of 4):
  - v3 leads clearly on UpdateMaterialInventory (4 vs at most 2 for any baseline) and
    CanvasListTest (4 vs 2).
  - v3 trails on CanvasArrangeExam (2 vs 4 for `codex+anytime` and `compass-noautodesign`) and
    solves no ApplyPhDEmail run (0/4; at most 1/4 for the others).
- **Gates and structures (v3):**
  - 9 settle blocks: 8 in runs that ended solved, 1 in a failed run;
  - 2 withhold blocks, both in failed runs;
  - 62 coverage tables, 60 with a recorded size, 58 of those backed by their source at the end.
    One NhlB2bAnalysis 128K run recorded 11 teams against a quoted "10 team rows" and failed.
  - Without the design call, the gate made 9 withhold blocks, 8 of them in runs that failed.
- **Cost (median input tokens, 16K / 128K):** v3 747K / 1,044K against 261K / 344K for
  `codex+anytime`, about 2.9× and 3.0×. The equal-budget comparison (E5) is still open.

## E2d: COMPASS v4.1 on LOCA, with same-day baselines

*Plan recorded 2026-11-17 00:35 UTC, before the run started. Results are added below it.*

- **Why:** the CompLit and OfficeQA test runs used v4.1 (compass/ `4f589d1862b8e8d0`). On LOCA,
  v4.1 has run only on dev (round 8: 37/52, the same as v3 run alongside it). The paper needs
  one frozen version on every benchmark.
- **Data:** 130 environments, all clones of cached builds, so they are identical to the earlier
  runs:
  - `e2d_loca_test`: E2's 78 test environments (8K/256K, states 0–2);
  - `e2d_loca_fresh`: E2c's 52 environments (16K/128K, states 1–2).
- **Methods:** `codex`, `codex+anytime` and `compass` (v4.1). One run each, interleaved per
  environment, with the same settings as E2–E2c. The two parts run at the same time (concurrency
  4 and 3), alongside the OfficeQA E4/E5 runs.
- **Why the baselines run again:** some LOCA tasks depend on the agent's date. For example,
  WoocommerceNewWelcome selects customers by a recent-days window, and the agent sees the real
  date. The earlier baselines ran on 2026-11-13/14 (E1) and 2026-11-14/15 (E2c, Pacific); this run
  is on 2026-11-16 (Pacific). Running the baselines alongside v4.1 keeps the date, and any
  service drift, out of the planned comparisons.
- **Code:**
  - compass/ `4f589d1862b8e8d0`, recomputed before launch;
  - harness as in git commit e26e312, unchanged since the CompLit and OfficeQA test runs.
- **Planned comparisons** (all 130 environments, exact McNemar, Holm over these two; Δ with a
  cluster bootstrap over task classes, as in E2b/E2c):
  1. v4.1 vs same-day `codex+anytime`;
  2. v4.1 vs same-day `codex`.

  Everything else is secondary:
  - each part and each scale separately;
  - v4.1 against v2 (E2b) and E2's COMPASS on the test environments, and against v3 and
    `compass-noautodesign` (E2c) on the fresh ones. These pairs differ in date as well as code;
  - today's baselines against their earlier runs on the same environments (retest);
  - gate blocks, design statistics and cost.
- **How test-clean it is:**
  - v4.1 has never run on these environments.
  - But both sets have scored earlier COMPASS versions (E2, E2b, E2c), and I had read those
    results before designing v4 and v4.1.
  - v4/v4.1's changes target tasks whose only deliverable is the final reply (the abstention flag
    and the commit and verify checks). Few LOCA tasks are like that, so on LOCA v4.1 should behave
    much like v3.
- **Before launch (00:45 UTC):** iCloud had offloaded both environment caches. They were read back
  in full. Their 73 empty `.lock` files could not be opened ("Operation timed out"), so they
  were replaced with new empty files. This is the likely cause of E2b's six `TimeoutError(60)`
  first attempts.
- **Expectation:** about v3's level: 75% on the fresh set and around v2's 73% on the test set.
  Against `codex+anytime`, E2b/E2c showed about +10 to +14 points. Even at 130 pairs that may
  not reach significance after correction.

### E2d results

*Added 2026-11-17 06:50 UTC.* The run took 00:45–06:46 UTC.

- **All 390 jobs were scored.** One `codex` run hit the 60-minute limit and counts as a failure.
  There were no startup failures and no scorer errors.

| Method | 8K | 16K | 128K | 256K | All | 95% CI |
|---|---|---|---|---|---|---|
| `codex` | 26/39 | 18/26 | 9/26 | 15/39 | 68/130 = 52.3% | 43–61% |
| `codex+anytime` | **29/39** | 16/26 | 11/26 | 16/39 | 72/130 = 55.4% | 46–64% |
| **`compass` v4.1** | 28/39 | **21/26** | **16/26** | **22/39** | **87/130 = 66.9%** | 58–75% |

By part, v4.1 solved 50/78 (64.1%) on the test environments and 37/52 (71.2%) on the fresh ones.

**Planned comparisons** (130 pairs; Holm over the two):

| v4.1 vs | v4.1 wins / losses | Δ (95% CI, cluster bootstrap) | McNemar p | Holm p |
|---|---|---|---|---|
| `codex+anytime` | 24 / 9 | +11.5 (+1.5 to +21.3) | 0.014 | **0.014** |
| `codex` | 27 / 8 | +14.6 (+4.6 to +24.8) | 0.002 | **0.004** |

- **Both planned comparisons are significant after correction.**
  - This is the first LOCA run where COMPASS beats the best-effort control after correction.
    Before, E2b gave +10.3 (raw p = 0.057) and E2c gave +13.5 (Holm p = 0.185).
  - The plan expected a gain of this size, but warned it might not reach significance even at
    130 pairs. It did.
- **The gain is at 16K and above. At 8K, v4.1 is level with the baselines.**

  | Scale | vs `codex+anytime` (wins / losses) | vs `codex` (wins / losses) |
  |---|---|---|
  | 8K | 5 / 6 | 6 / 4 |
  | 16K | 7 / 2 | 5 / 2 |
  | 128K | 6 / 1 | 8 / 1 (p = 0.039) |
  | 256K | 6 / 0 (p = 0.031) | 8 / 1 (p = 0.039) |

- **By part, almost all of the gain is on the fresh environments.**
  - Fresh: +19.2 against both baselines (13 / 3 each, p = 0.021).
  - Test: +6.4 against `codex+anytime` (11 / 6, p = 0.33) and +11.5 against `codex` (14 / 5,
    p = 0.064).
- **On the test environments v4.1 came in below expectation.**
  - It solved 50/78, against the expected level of about v2's 57/78. Against v2 it has 4 wins
    and 11 losses (−9.0, p = 0.12): 8K went from 33 to 28 and 256K from 24 to 22.
  - Three of v2's 11 wins are on WoocommerceNewWelcome, which no method can solve on the current
    date (see the next point). Without it, v2 leads 8 / 4.
  - The other losses are on ABTesting 8K (v2 2/3, v4.1 0/3, `codex+anytime` 3/3 today),
    ApplyPhDEmail (3 against 1) and CanvasArrangeExam (2 against 1).
  - On the fresh environments v4.1 is close to v3: 3 wins and 5 losses (37 vs 39, p = 0.73).
    Against v3 without the design call it is +5.8 (12 / 9).
  - So on LOCA, v4.1 performs about like v3 and somewhat below v2. That is consistent with v4's
    changes targeting reply-only tasks. These pairs differ in date as well as code.
- **WoocommerceNewWelcome became unsolvable between the end of E2c (11-15 07:25 UTC) and P3 dev
  round 8 (11-15 23:12 UTC).**
  - Before that, it was solved in 23 of 66 runs across E1, E2, E2b and E2c, and every method
    family solved some. Since then it has been solved in 0 of 38 runs: P3 dev round 8 and all
    30 E2d runs.
  - The task selects customers by a recent-days window, and the agent sees the real date.
  - Running the baselines on the same day keeps this out of the planned comparisons, since every
    method solved 0 of its 10 environments. But it lowers every method's accuracy by up to
    10/130 (7.7 points) relative to runs from earlier dates, and it distorts any comparison
    across dates.
- **Baseline retest (earlier run → today, same environments):**

  | Method | Test (E1 → today) | Fresh (E2c → today) | Both parts (gains / losses) |
  |---|---|---|---|
  | `codex` | 38 → 41 | 27 → 27 | 20 / 17 (p = 0.74) |
  | `codex+anytime` | 49 → 45 | 32 → 27 | 6 / 15 (p = 0.078) |

  - `codex` was steady.
  - `codex+anytime` dropped on both parts. Two of its losses are WoocommerceNewWelcome (on the
    test part). Neither part's drop is significant on its own (p = 0.39 and 0.18).
  - **So part of v4.1's margin over `codex+anytime` comes from `codex+anytime`'s weaker day.**
    Against the earlier `codex+anytime` runs, v4.1 would lead by +1.3 on test (9 / 8) and +9.6
    on fresh (10 / 5).
  - The same-day comparison is the one pre-registered, and the only one free of the date effect
    above, so it stands as the result. But the +11.5 is probably on the high side of what v4.1
    adds over the control on LOCA.
- **Gates (v4.1):**
  - 29 settle blocks, one per run: 19 of those runs ended solved and 10 failed.
  - 5 withhold blocks in 4 runs: 3 failed and 1 solved.
- **Withheld final messages** (harness detector): `compass` 5/130 (3.8%), against 30.0% for
  `codex` and 23.1% for `codex+anytime`.
- **Cost:**
  - Median input tokens per run: 849K for v4.1, 264K for `codex+anytime` and 254K for `codex`.
    That is 3.2× the control (3.1× in total tokens: 117.7M vs 38.4M).
  - By scale against `codex+anytime`: 8K 3.1×, 16K 3.4×, 128K 3.4×, 256K 2.8×.
  - Median wall clock: 190–327 s, against 60–101 s for `codex+anytime`.
  - There is no equal-budget comparison on LOCA. E5 ran on OfficeQA only.

## E2e: what C1 and C4 each add on LOCA (E3 Control 2 and the C4 ablation)

*Plan recorded 2026-11-18 20:20 UTC, before the run started at 20:22. Results are added below it.*

- **Why:**
  - ATTRIBUTION_REPORT.md reads the existing runs as follows: v4.1's gains come from C1's
    epistemic state, through the design call and the stop gate's checks against that state.
    C4's own parts showed no measurable effect.
  - That reading rests on older versions (E2, E2c) and on OfficeQA's one-run ablations. None of
    those comparisons is significant.
  - E3's Control 2 (`compass−epistemic` against `compass`) could not be tested in E2, because C1
    was never used there. v4.1 does use it on LOCA: the every-cell-terminal notice fired in 122
    of 130 runs, and there were 29 settle blocks.
- **Data:** E2d's 130 environments, as clones of the same cached builds: `e2e_loca_test`, the 78
  test environments (8K/256K, states 0–2); and `e2e_loca_fresh`, the 52 fresh ones (16K/128K,
  states 1–2). All 130 cache `.lock` files open, and no cache file is offloaded.
- **Methods:** one run each, interleaved per environment, same settings as E2d. The seed label is 2.
  - **`compass`:** v4.1 again, as the same-day reference. It also repeats E2d's run.
  - **`compass-noepistemic`:** C1 off, C4 on.
    - Off: the design call, the epistemic cells, `mark` and `gaps`.
    - On: C4's stop gate. Only its withhold check can fire, since the others read C1's state.
    - Also on: the time-based notices and the deadline fallback.
  - **`compass-nobudget`:** C4 off, C1 on.
    - Off: the stop gate and C4's finalization notices. The base's plain 80% / 95% time notices
      remain.
    - Kept: the deadline fallback.
- **Code:**
  - compass/ `4f589d1862b8e8d0`, recomputed before launch. compass/ is not changed while the run
    is in progress.
  - Harness fingerprint (`bench/core/`, `bench/codexrun/` and the LOCA adapter files):
    `c3a47db990e732b0`.
  - The LOCA adapter is unchanged since E2d. `bench/core/` and `bench/codexrun/` differ from E2d's
    (commit e26e312) only by DataSpace's environment plumbing, which is inactive for LOCA.
- **Planned comparisons** (all 130 environments, exact McNemar, Holm over the two; Δ with a cluster
  bootstrap over task classes, as in E2d):
  1. `compass` vs `compass-noepistemic` (E3 Control 2: what C1 adds, given C4);
  2. `compass` vs `compass-nobudget` (what C4 adds, given C1).
  - **Control 2's criterion:** `compass` beats `compass-noepistemic` after correction.
- **Secondary:**
  - each part and each scale;
  - today's `compass` against E2d's (a retest: same environments, different day);
  - each arm against E2d's `codex` and `codex+anytime` (different day);
  - gate blocks and notices per arm (`bench/analysis/gate_report.py`);
  - cost.
- **Expectation:**
  - **`compass-noepistemic`:** about 10 points below `compass`, near `codex+anytime`'s level
    (55.4% in E2d). Two earlier results point this way:
    - E2c: v3 led itself without the design call by +9.6 (10 / 5).
    - E2: C4 without C1 tied `codex+anytime`.
  - **`compass-nobudget`:** a few points below `compass` at most, and probably not significant.
    There were only 29 settle blocks in 130 runs.
  - **Significance:** a 10-point drop at 130 pairs may or may not survive correction. E2d's
    +11.5 did (Holm p = 0.014).
- **Infrastructure rule** (as in E2d and OFFICEQA_SETUP.md §9):
  - **Re-run without using an attempt:**
    - a run that failed at start-up or never reached the model;
    - a run that ended on a service error (HTTP 429 or other).
  - These are listed with the results.
  - **Guard:** a script stops each part, and only that part, once two of its runs have ended on a
    429.
- **Concurrency:** 3 for the test part and 2 for the fresh part. They run alongside CompLit's E5
  (COMPLIT_SETUP.md §9, 2 runs).
- **Analysis:**

  ```bash
  python3 -m bench.analysis.e1_report results/e2e_loca_test results/e2e_loca_fresh --pair compass-noepistemic:compass --pair compass-nobudget:compass --json results/e2e_summary.json
  python3 -m bench.analysis.e1_report results/e2d_loca_test results/e2d_loca_fresh results/e2e_loca_test results/e2e_loca_fresh --suffix e2d_loca_test=e2d --suffix e2d_loca_fresh=e2d --pair compass@e2d:compass --pair codex+anytime@e2d:compass-noepistemic --pair codex+anytime@e2d:compass-nobudget
  python3 -m bench.analysis.gate_report results/e2e_loca_test:compass results/e2e_loca_fresh:compass results/e2e_loca_test:compass-noepistemic results/e2e_loca_fresh:compass-noepistemic results/e2e_loca_test:compass-nobudget results/e2e_loca_fresh:compass-nobudget
  ```

### E2e results

*Added 2026-11-19 01:45 UTC.* The run took 20:22–00:38 UTC; the re-runs below took 01:07–01:31.
The three analysis commands above were run as written. The summary is in
`results/e2e_summary.json`.

- **All 390 jobs were scored and every run completed.** No run hit the time limit and there were
  no scorer errors.
- **Re-runs under the infrastructure rule: 29**, none of which used an attempt. Two network
  outages of about two minutes each (22:51–22:52 and 00:37–00:39 UTC) caused them:
  - 24 runs failed when `codex exec` started ("Failed to load cloud config bundle"), before any
    model request;
  - 5 runs ended on a 502 from the model proxy (the upstream DNS lookup failed).
  - **Test part (14):**
    - all three arms: ApplyPhDEmail 256K s1 and s2, MachineOperating 256K s0 and s1;
    - ApplyPhDEmail 256K s0: `compass` and `compass-noepistemic`.
  - **Fresh part (15):**
    - all three arms: NhlB2bAnalysis 128K s1 and s2, PayableInvoiceChecker 128K s1 and s2;
    - ABTesting 128K s1: `compass`;
    - CourseAssistant 128K s2 and WoocommerceStockAlert 128K s2: `compass-nobudget`.
  - The failed folders are kept and the list is in `results/infra_requeue.log`. Most re-runs are
    whole environments (all three arms), so the arms still ran side by side.
  - No 429 occurred, so the guard never stopped a part.
- **Code:**
  - compass/ was `4f589d1862b8e8d0` throughout.
  - The harness's Python files are unchanged. Without the guard script, the fingerprint is still
    `c3a47db990e732b0`. A copy of that script was added to `bench/core/` at 00:49 UTC, before the
    re-runs. It is a shell script that nothing imports, but it changes the fingerprint over that
    folder to `f1b37f33c9b5f081`.

| Method | 8K | 16K | 128K | 256K | All | 95% CI |
|---|---|---|---|---|---|---|
| **`compass`** (v4.1) | 27/39 | **22/26** | 15/26 | **21/39** | **85/130 = 65.4%** | 57–74% |
| `compass-noepistemic` (C1 off) | **30/39** | 19/26 | **16/26** | 18/39 | 83/130 = 63.8% | 55–72% |
| `compass-nobudget` (C4 off) | 29/39 | **22/26** | 14/26 | 18/39 | 83/130 = 63.8% | 55–72% |

By part: test 48 / 48 / 47 of 78; fresh 37 / 35 / 36 of 52 (`compass` / `-noepistemic` /
`-nobudget`).

**Planned comparisons** (130 pairs; Holm over the two):

| `compass` vs | `compass` wins / losses | Δ (95% CI, cluster bootstrap) | McNemar p | Holm p |
|---|---|---|---|---|
| `compass-noepistemic` (Control 2) | 15 / 13 | +1.5 (−7.5 to +10.4) | 0.851 | 1.00 |
| `compass-nobudget` | 13 / 11 | +1.5 (−5.1 to +8.4) | 0.839 | 1.00 |

- **Neither component adds a measurable gain on LOCA when the other is present.**
  - Each ablation solves 2 fewer environments than full v4.1. But the outcomes differ on 28
    environments (C1 off) and 24 (C4 off), so the near-tie is not a lack of differences: the
    wins and losses cancel.
  - **Control 2's criterion is not met:** `compass` does not beat `compass-noepistemic`.
  - The plan expected `compass-noepistemic` to fall about 10 points. It fell 1.5. The result for
    `compass-nobudget` was as expected: a few points at most, not significant.
- **Scales:** without C1, `compass` is ahead at 16K (4 / 1) and 256K (5 / 2) and behind at 8K
  (4 / 7). Without C4 the pattern is similar but smaller. No scale is significant (all p ≥ 0.375).
  - By part: test 9 / 9 and 8 / 7; fresh 6 / 4 (p = 0.75) and 5 / 4.
- **Retest:** today's `compass` solved 85 against E2d's 87 on the same environments (12 / 14,
  p = 0.85). By scale: 27, 22, 15, 21 against 28, 21, 16, 22. v4.1 is stable on LOCA from one day
  to the next.
- **Against E2d's baselines** (secondary, different day, uncorrected):

  | Arm | vs `codex+anytime` (72/130) | vs `codex` (68/130) |
  |---|---|---|
  | `compass` | +10.0 (85 vs 72) | +13.1 |
  | `compass-noepistemic` | +8.5, 20 / 9, p = 0.061 | +11.5 |
  | `compass-nobudget` | +8.5, 18 / 7, p = 0.043 | +11.5 |

  - **With either component removed, COMPASS keeps most of its lead over the control.**
  - So on LOCA the lead does not depend on C1 or on C4 alone. Two readings fit:
    - **The base layer carries it.** Common to all three arms: the context management and the
      plain time notices. `compass-noepistemic` also keeps the withhold check.
    - **C1 and C4 can stand in for each other.** Both make the agent check its work before it
      stops: C1 through the tables, C4 through the gate.
  - These runs cannot tell the two readings apart. There is no arm with both components off.
    The nearest one is E2's P2 base, an older version that tied `codex+anytime` (46 vs 49 of 78).
  - The E2d caveat also applies: `codex+anytime` had a weak day in E2d (6 / 15 against its earlier
    runs), so these margins are on the high side.
- **Gates:**

  | Arm | runs with a block (solved) | settle | withhold | notice: every cell terminal |
  |---|---|---|---|---|
  | `compass` | 37 (21) | 28 | 13 | 125 |
  | `compass-noepistemic` | 11 (4) | — | 11, all on the test part | — |
  | `compass-nobudget` | — | — | — | — |

  - As designed: `compass-noepistemic` made no design call and no `mark` call. `compass-nobudget`
    used the cells in every run (7,185 `mark` calls, against 5,698 for `compass`) and had no gate.
- **Withheld final messages** (harness detector): `compass` 2/130, `compass-noepistemic` 8/130,
  `compass-nobudget` 25/130. 22 of the latter's 25 are among its 47 failures.
  - So the gate does what it is built for: with it, runs rarely end on a withheld answer. But on
    LOCA, which scores the environment and not the message, that does not turn into more solved
    environments.
  - **Exploratory, not planned:** on the 25 environments where `compass-nobudget` withheld, full
    `compass` solved 10 and `compass-nobudget` 3. On the other 105, `compass-nobudget` leads 80 to
    75. The first split is chosen on `compass-nobudget`'s own failures, so it favors `compass` by
    construction. It is not evidence for the gate.
- **Cost:**

  | Arm | median input tokens per run | total tokens | median wall clock by scale |
  |---|---|---|---|
  | `compass` | 851K | 126.3M | 121–301 s |
  | `compass-noepistemic` | 432K (0.51×) | 71.4M (0.57×) | 55–174 s |
  | `compass-nobudget` | 643K (0.76×) | 96.2M (0.76×) | 97–234 s |

  - **C1 is the expensive part on LOCA.** Without it, a run uses about half the input tokens at
    about the same accuracy. E2d's `codex+anytime` used 264K median.
- **What this changes:**
  - On LOCA, the attribution to C1 drawn from E2 and E2c (ATTRIBUTION_REPORT.md §3) does not hold
    for v4.1. The direct ablation shows no measurable effect of C1, given C4.
  - The OfficeQA and CompLit evidence is from other benchmarks and stands as it was.
  - A cheaper LOCA configuration without C1 would be a reasonable choice, but that would be a new
    variant chosen after seeing these results. v4.1 stays the final version.

## E2f: ADAPT on LOCA, with a same-day Codex (not pre-registered)

*Recorded 2026-11-25 02:10 UTC. The runs started at 01:21 UTC; no result had been looked at.*

- **Why:** E2d ran v4.1 against `codex` and `codex+anytime` only, so the main table has no ADAPT
  number on the 130 environments v4.1 was tested on. Some LOCA tasks depend on the date the agent
  sees, so `codex` runs again on the same day as a reference for how far the date has moved.
- **Data:** E2d's 130 environments, as clones of the same cached builds: `e2f_loca_test`, the 78
  test environments (8K/256K, states 0–2, `_env_cache` symlinked to `e2_loca`'s); and
  `e2f_loca_fresh`, the 52 fresh ones (16K/128K, states 1–2, symlinked to `e2c_loca_fresh`'s).
- **Methods:** one run each, interleaved, same settings as E2d. The seed label is 1.
  - `adapt`: stock `ours` 2026.11.09-166c433f, as in E1.
  - `codex`: the same-day reference.
- **Code:**
  - compass/ is not used.
  - Harness: commit 80a051e, plus two changes inactive for these methods on LOCA: `ours` gets a
    non-login-shell wrapper only when an adapter sets `CODEXRUN_LOGIN_SHELL=0` (DataSpace,
    DATASPACE_SETUP.md §10), and `prune_codex_db` now deletes all of Codex's internal SQLite
    files after scoring, not only thread history.
  - From about 02:00 UTC, the re-check options for E2g were added to `bench/codexrun/` and
    `bench/core/methods.py`. They are off unless a run sets them, so E2f's runs do not change.
- **Comparisons:** not pre-registered, so every p value is secondary and uncorrected (exact
  McNemar, as in BASELINES_REPORT.md):
  - v4.1 (E2d) against `adapt`;
  - `adapt` against the same-day `codex`;
  - today's `codex` against E2d's (the date check).
- **Concurrency:** 2 per part. They run alongside the DataSpace batch of DATASPACE_SETUP.md §10.
- **Analysis:**

  ```bash
  python3 -m bench.analysis.baselines_report --runs results/e2d_loca_test:compass=v4.1,codex=codex@e2d,codex+anytime --runs results/e2d_loca_fresh:compass=v4.1,codex=codex@e2d,codex+anytime --runs results/e2f_loca_test:adapt,codex --runs results/e2f_loca_fresh:adapt,codex --ref v4.1 --ref codex
  ```

### E2f results

*Added 2026-11-25 04:03 UTC.* The runs took 01:21 to 04:01 UTC. The analysis command above was run as
written, plus `e1_report` for the by-scale table. The summary is in `results/e2f_summary.json`.

- **All 260 runs were scored.**
  - Two `adapt` runs crashed with ADAPT's known `TypeError: unhashable type: 'list'`
    (PHASE0_REPORT.md F5). As in E1 and E2c, they count as failures.
  - Two first attempts (16K/128K AcademicWarning, state 1, one per method) failed before any model
    request: iCloud had offloaded the empty `.lock` files of four cached environments, and they
    could not be opened (`TimeoutError(60)`), as in E2b. They were replaced with new empty files,
    and a watcher (`results/fix_offloaded_locks.sh`) replaces any that iCloud offloads later.
    Under the standing rule, both jobs are scored on their second attempt, the first that reached
    the model.
  - There were no service errors.

| Method (130 environments) | 8K | 16K | 128K | 256K | all | median input | withheld |
|---|---|---|---|---|---|---|---|
| v4.1 (E2d) | 28/39 | 21/26 | 16/26 | 22/39 | **87 (66.9%)** | 849K | 3.8% |
| `adapt` | 29/39 | 18/26 | 8/26 | 16/39 | 71 (54.6%) | 388K | 25.4% |
| `codex`, same day | 23/39 | 18/26 | 12/26 | 16/39 | 69 (53.1%) | 240K | 20.0% |
| `codex+anytime` (E2d) | 29/39 | 16/26 | 11/26 | 16/39 | 72 (55.4%) | 264K | 23.1% |
| `codex` (E2d) | 26/39 | 18/26 | 9/26 | 15/39 | 68 (52.3%) | 254K | 30.0% |

**Comparisons** (secondary, uncorrected; exact McNemar over the 130 pairs, Δ with the task-class
cluster bootstrap):

| | wins / losses | Δ (points) | p |
|---|---|---|---|
| v4.1 vs `adapt` | 25 / 9 | +12.3 (+2.3 to +22.0) | 0.009 |
| `adapt` vs same-day `codex` | 16 / 14 | +1.5 (−6.3 to +9.4) | 0.86 |
| same-day `codex` vs E2d's `codex` (date check) | 13 / 12 | +0.8 (−6.7 to +7.9) | 1.00 |
| v4.1 vs same-day `codex` | 29 / 11 | +13.8 (+3.0 to +24.6) | 0.006 |

- **v4.1 leads ADAPT by 12.3 points,** about as much as it leads `codex+anytime` (+11.5) and
  `codex` (+14.6). The lead is largest at 128K (16 vs 8 of 26, p = 0.021) and 256K (22 vs 16 of 39).
  At 8K ADAPT is level with v4.1 (29 vs 28).
- **ADAPT is no better than production Codex on these environments.** It leads at 8K (+15.4
  points) and trails at 128K (−15.4), and the two cancel out. This matches E1, where ADAPT also
  stayed below the ADAPT paper's numbers (PHASE1_REPORT.md).
- **ADAPT retest:** on the 78 test environments, ADAPT solved 45 against 42 in E1 (+3.8 points,
  p = 0.63).
- **The date has not moved the baseline.** Today's `codex` solved 69 against E2d's 68, with 13 /
  12 discordant pairs. E2d's comparisons against v4.1 can stand next to E2f's and E2g's.
- **Cost:** ADAPT used 1.6× `codex`'s median input tokens (388K against 240K) and about twice its
  wall clock (102–158 s by scale, against 51–102 s).

## E2g: equal budget on LOCA (pre-registered)

*Plan recorded 2026-11-25 02:10 UTC, before any E2g run started. Results are added below it.*

- **Why:**
  - On LOCA, v4.1 used 3.2× the input tokens of `codex+anytime` (E2d, median 849K against 264K)
    and 3.3× those of `codex`.
  - The equal-budget test of OfficeQA and CompLit, a majority vote over repeated Codex runs, does
    not apply here. LOCA scores the state a run leaves in its environment. Each run has its own
    environment, and there is no single answer to vote on.
  - So Codex spends the extra budget in the same session instead, by checking its own work again.
- **Method `codex+recheck`:**
  - It is `codex` (production Codex, code-only mode, same prompt and tools). After its task turns
    end, the runner resumes the session with one fixed message:

    > Before you finish, check your work again. Go through every requirement in the original task
    > one by one, and verify each against the actual files, data or system state you produced, not
    > your memory of them. Fix anything that is wrong, missing or incomplete. Then give your final
    > answer in the form the task asks for.

  - It sends the same message again after each re-check turn while all of these hold:
    - the run's input tokens so far are below the target;
    - fewer than 8 re-check turns have been sent;
    - more than 300 s of the 3,600 s wall clock is left;
    - the last turn completed.
  - "continue" resumes after a question work as for `codex`. There is no anytime suffix and no
    grace turn.
  - Tokens are counted from the rollout's per-request usage records, the same sum the run record
    reports, cached input included.
- **Targets:** v4.1's median input tokens per run at each scale in E2d, design call included:
  8K 687,940; 16K 704,583; 128K 1,023,899; 256K 921,084.
- **Data:** E2d's 130 environments, as clones of the same cached builds: `e2g_loca_test` (78) and
  `e2g_loca_fresh` (52), with `_env_cache` symlinked as in E2f. One run each, seed label 1.
- **Smoke check** (`configs/experiments/recheck_smoke.toml`, three dev environments at 16K, state 0,
  never used for testing):
  - every run completed and stopped at its target, after 3 to 6 re-check turns;
  - the runs used 1.01–1.11× the target;
  - all three were solved.
- **Code:**
  - compass/ is not used.
  - Harness: commit 80a051e plus the changes listed under E2f and the re-check options:
    - `bench/codexrun/cli.py`: `--recheck-target-input-tokens`, `--recheck-max` and the fixed
      message;
    - `bench/codexrun/record.py`: `input_tokens_so_far`;
    - `bench/core/methods.py`: `codex+recheck`, whose target comes from the experiment's
      `[shared.recheck_targets]`.
  - The LOCA adapter is unchanged since E2d.
- **Planned comparison** (one test): v4.1 (E2d's `compass` runs) against `codex+recheck`, over the
  130 environments.
  - Exact McNemar.
  - Δ with a cluster bootstrap over task classes, as in E2d.
- **Secondary:**
  - `codex+recheck` against the same-day `codex` of E2f: what re-checking adds to Codex;
  - `codex+recheck` against E2d's `codex+anytime`;
  - each part and each scale;
  - re-check turns per run and why each run stopped (target, cap, clock), with
    `bench/analysis/recheck_report.py`;
  - tokens against v4.1's, in total and per run;
  - withheld final messages and timeouts.
- **Expectation:**
  - Re-checking should fix some of Codex's omissions and withheld answers. `codex` withheld its
    final message in 30.0% of E2d's runs, against 3.8% for v4.1. So `codex+recheck` should land
    above `codex`.
  - v4.1 led `codex+anytime` by 87 to 72 (p = 0.014).
    - If re-checking closes most of that gap, v4.1's LOCA lead is mostly a matter of budget.
    - If it closes little, the lead does not come from spending more tokens alone.
  - A difference of under about 10 points may not be significant at 130 pairs.
- **Date:** E2d ran on 2026-11-16 and 2026-11-17, E2g runs from 2026-11-25. E2f's same-day `codex`
  measures how far the date moves the baseline.
- **Infrastructure rule** (as in E2e):
  - A run that failed at start-up, never reached the model, or ended on a service error (HTTP 429
    or other) is re-run without using an attempt. These are listed with the results.
  - **Guard:** `bench/core/guarded_run2.sh` stops a part once two of its runs have failed on an
    infrastructure error, requeues them, waits 10 minutes and restarts.
- **Concurrency:** 2 per part. Each part starts when the matching E2f part has finished.
- **Analysis:**

  ```bash
  python3 -m bench.analysis.baselines_report --runs results/e2d_loca_test:compass=v4.1,codex=codex@e2d,codex+anytime --runs results/e2d_loca_fresh:compass=v4.1,codex=codex@e2d,codex+anytime --runs results/e2f_loca_test:codex --runs results/e2f_loca_fresh:codex --runs results/e2g_loca_test:codex+recheck --runs results/e2g_loca_fresh:codex+recheck --ref v4.1 --ref codex+recheck
  python3 -m bench.analysis.e1_report results/e2d_loca_test results/e2d_loca_fresh results/e2g_loca_test results/e2g_loca_fresh --pair codex+recheck:compass --json results/e2g_summary.json
  python3 -m bench.analysis.recheck_report results/e2g_loca_test results/e2g_loca_fresh --v41 results/e2d_loca_test:compass --v41 results/e2d_loca_fresh:compass
  ```

  The first gives the exact McNemar test, the second the cluster-bootstrap Δ.

### E2g results

*Added 2026-11-25 07:11 UTC.* The runs took 03:22 to 07:08 UTC. The three analysis commands above were
run as written. Their output is in `results/e2g_baselines_report.txt`, `results/e2g_e1_report.txt`
and `results/e2g_recheck_report.txt`, and the summary in `results/e2g_summary.json`. Two more
`e1_report` runs give the cluster-bootstrap Δ of the secondary pairs (commands at the end).

- **All 130 runs were scored, each on its first counted attempt.** Every run completed, and none
  timed out.
- **Infrastructure re-runs,** none using an attempt. The guard stopped the fresh part at 03:54 and
  04:22 UTC and the test part at 04:09.
  - Seven runs ended on HTTP 429 (`exceeded retry limit, last status: 429 Too Many Requests`), one
    of them twice:
    - 16K AcademicWarning state 1, NhlB2bAnalysis state 2, UpdateMaterialInventory state 2 (twice),
      WoocommerceNewWelcome states 1 and 2;
    - 8K CanvasListTest states 0 and 2.
  - Five runs were cut off when the guard stopped a part: 16K PayableInvoiceChecker states 1 and 2,
    16K WoocommerceStockAlert state 1, 8K CanvasListTest state 1 and 8K CourseAssistant state 0.
  - No scored run shows a 429, a reconnect or a stream error. No run failed on an offloaded
    `.lock` file.

**The re-check loop:**

| Scale | runs | re-checks per run (median, max) | stopped at target / at the cap of 8 / on the clock | median input / target | input vs v4.1 (total) |
|---|---|---|---|---|---|
| 8K | 39 | 6, 8 | 33 / 6 / 0 | 1.05 | 1.04× |
| 16K | 26 | 5, 8 | 22 / 4 / 0 | 1.07 | 0.97× |
| 128K | 26 | 6, 8 | 20 / 6 / 0 | 1.07 | 0.99× |
| 256K | 39 | 6, 8 | 29 / 10 / 0 | 1.06 | 0.90× |
| all | 130 | | 104 / 26 / 0 | | **0.97×** |

In total, `codex+recheck` used 114.0M input tokens against v4.1's 117.7M. The median per run was
814K against 849K.

| Method (130 environments) | 8K | 16K | 128K | 256K | all | median input | withheld |
|---|---|---|---|---|---|---|---|
| v4.1 (E2d) | 28/39 | 21/26 | 16/26 | 22/39 | **87 (66.9%)** | 849K | 3.8% |
| `codex+recheck` | 32/39 | 20/26 | 14/26 | 15/39 | 81 (62.3%) | 814K | 14.6% |
| `codex`, same day (E2f) | 23/39 | 18/26 | 12/26 | 16/39 | 69 (53.1%) | 240K | 20.0% |
| `codex+anytime` (E2d) | 29/39 | 16/26 | 11/26 | 16/39 | 72 (55.4%) | 264K | 23.1% |

**Planned comparison:** v4.1 against `codex+recheck`, 17 wins and 11 losses. Δ = +4.6 points
(cluster bootstrap −4.6 to +13.3), exact McNemar p = 0.345. **Not significant.**

**Secondary comparisons** (uncorrected; exact McNemar, Δ with the task-class cluster bootstrap):

| | wins / losses | Δ (points) | p |
|---|---|---|---|
| `codex+recheck` vs same-day `codex` | 24 / 12 | +9.2 (+0.0 to +18.9) | 0.065 |
| `codex+recheck` vs `codex+anytime` (E2d) | 19 / 10 | +6.9 (−1.5 to +15.8) | 0.136 |
| v4.1 vs `codex+recheck`, test part (8K/256K, 78) | 9 / 6 | +3.8 (50 vs 47) | 0.61 |
| v4.1 vs `codex+recheck`, fresh part (16K/128K, 52) | 8 / 5 | +5.8 (37 vs 34) | 0.58 |
| v4.1 vs `codex+recheck` at 8K | 2 / 6 | −10.3 (−30.8 to +5.1) | 0.29 |
| at 16K | 3 / 2 | +3.8 (−15.4 to +23.1) | 1.00 |
| at 128K | 5 / 3 | +7.7 (−7.7 to +23.1) | 0.73 |
| at 256K | 7 / 0 | +17.9 (+7.7 to +30.8) | 0.016 |

- **At equal tokens, v4.1's lead on LOCA is not significant.** With 0.97× v4.1's tokens,
  `codex+recheck` solved 81 against 87. Re-checking closed 9 of the 15 environments between
  `codex+anytime` and v4.1, and the lead fell from +11.5 points to +4.6. By the plan's expectation,
  most of v4.1's LOCA lead over Codex is a matter of budget.
- **What is left of the lead is at 256K.** There v4.1 solved 22 of 39 against 15, with 7 wins and no
  losses (p = 0.016, secondary and uncorrected). At 256K, re-checking added nothing to Codex: 15
  against the same-day `codex`'s 16. At 8K, `codex+recheck` solved the most of any method, 32
  against v4.1's 28.
  - At 256K, `codex+recheck` used 0.90× v4.1's tokens in total. That is because 10 of its 39 runs
    used all 8 re-checks at 0.70–0.92× the target.
  - This shortfall does not explain the gap. Nine of those 10 runs had the same outcome as v4.1's;
    7 were on task classes that none of the four methods above solves at 256K. Only one of v4.1's 7 wins (CourseAssistant,
    state 0) was a capped run.
- **Re-checking helps Codex, mostly at small scale.** It gained +9.2 points over the same-day
  `codex` (p = 0.065). The gain is largest at 8K, +23.1 points (10 wins, 1 loss). Re-checking cut
  withheld final messages from 20.0% to 14.6%, still about four times v4.1's 3.8%.
- **Cost:** `codex+recheck` took about as long as v4.1 (median 252 s against 249 s) and wrote more
  output tokens (median 8–17K per run by scale, against 5–12K).

Secondary pairs:

```bash
python3 -m bench.analysis.e1_report results/e2f_loca_test results/e2f_loca_fresh results/e2g_loca_test results/e2g_loca_fresh --pair codex:codex+recheck
python3 -m bench.analysis.e1_report results/e2d_loca_test results/e2d_loca_fresh results/e2g_loca_test results/e2g_loca_fresh --pair codex+anytime:codex+recheck
```
