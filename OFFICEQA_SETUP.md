# OfficeQA Pro setup

2026-11-15. OfficeQA Pro wired into the harness as COMPASS_PLAN.md §4.3 describes it: exact numbers
from a large fixed corpus (C2 and C3), corpus-only, deterministic scoring. It needs no OpenAI key.

## 1. Sources and versions

| What | Where | Version | License |
|---|---|---|---|
| Questions (`officeqa_pro.csv` 133, `officeqa_full.csv` 246) | HF `databricks/officeqa`, gated "auto" (accept the terms, then `hf auth login`) | revision `763a8366` | CC BY-SA 4.0 |
| Corpus: transformed text, 697 Treasury Bulletins (1939–2025), 367 MB | same repo, `treasury_bulletins_parsed/transformed/*.txt` | same | CC BY-SA 4.0 |
| Scorer `reward.py` | github.com/databricks/officeqa | commit `7b9a3c15` | Apache 2.0 |

- Local copies:
  - `third_party/officeqa_data.nosync/`: questions and corpus. The `.nosync` suffix keeps iCloud
    from evicting the files, which LOCA's data suffered from.
  - `third_party/officeqa_repo/`: the official repository.
- The adapter checks the SHA-256 of both CSVs and of `reward.py` before use.
- Re-download:

```bash
hf download databricks/officeqa --type dataset --revision 763a8366abf2a3605c381d53586d844dc60fa756 --include "officeqa_pro.csv" --include "officeqa_full.csv" --include "treasury_bulletins_parsed/transformed/*.txt" --local-dir third_party/officeqa_data.nosync
```

## 2. How it is wired into the harness

- **Adapter:** `bench/adapters/officeqa.py`.
  - Each run gets an empty seed folder and one MCP server, `corpus`. The corpus is never copied
    into the workspace: ADAPT versions its whole workspace in git, and 367 MB per run would not fit.
  - The final agent message (`result/answer.txt`) is scored with `reward.score_answer`.
- **Corpus server:** `bench/adapters/corpus_mcp.py`, standard library only, read-only. It is the
  plan's shared `corpus_mcp`, so FQ or WikiCeleb could reuse it. Three tools:
  - `list_files(pattern)`: file names with line and character counts;
  - `search(query, file_pattern, regex, case_sensitive, max_results ≤ 200, context ≤ 5)`:
    matching lines as `file:line: text`, cut at 400 characters, plus the total count;
  - `read(file, start_line, num_lines ≤ 400)`: numbered lines, at most 30,000 characters per call.
  - Speed: a search over one year's files takes about 0.04 s, a full-corpus search about 2 s
    (well under Codex's 60 s tool timeout), and a read is instant.
  - Every call is logged to `corpus_calls.jsonl` in the job folder; the agent never sees the log.
- **Prompt:** the question; one paragraph describing the corpus (file naming, tables as
  Markdown) and the three tools ("There is no web access"); and the answer contract: the final
  answer alone inside `<FINAL_ANSWER></FINAL_ANSWER>`, on one line, in the form and units the
  question asks for. The example value is generic (`1,234.5`) so it cannot leak an answer.
- **Scoring:** `reward.py` unchanged.
  - Headline: tolerance 0 (exact after its normalization). Also stored per run: 0.1%, 1% and 5%.
  - The scorer's own rules apply: the last `<FINAL_ANSWER>` tag counts; one line; at most 250
    characters; the same count of numbers as the gold answer (year-like numbers are ignored, so a
    short phrase around the right number still passes).
  - A run without a tag scores 0, and so does an abstention.
  - Each score also records the extracted answer, whether it was tagged, the scorer's
    direct-answer check, and tool statistics: calls per tool, files read, and whether every gold
    source file was found in search results (`gold_found`) or read (`gold_read`).

## 3. Sampling

- **Split:** questions are assigned to dev or test by a salted hash of their uid (seed
  20261115, dev share 0.2). For the Pro set that gives 23 dev and 110 test questions; the plan
  had estimated 27/106.
- **Order:** within a split, questions are ordered by a second salted hash, so a smaller sample
  is a prefix of a larger one.
- **All Pro questions are "hard".** 66 of the 133 need two or more source files; this is
  recorded as stratum `n_sources`.

## 4. Smoke run

`configs/experiments/officeqa_smoke.toml`: the first 3 dev questions × `codex` and `compass`
(2026-11-15). All 6 runs ended normally and were scored; there were no errors or retries.

| Question (gold) | `codex` | `compass` |
|---|---|---|
| UID0196 (−156.11) | 1,346.94 ✗ | -156.11 ✓ |
| UID0039 (180681) | 177,507 ✗ (✓ at 5%) | 180,222 ✗ (✓ at 1%) |
| UID0204 (0.17) | 0.17 trillion dollars ✓ | 0.17 trillion dollars ✓ |

- **Answers:** every run gave a tagged one-line answer. The scorer handled the Unicode minus in
  the gold answer and the unit words.
- **Cost:**
  - `codex`: 17–28 s and 52K–163K input tokens per run;
  - `compass`: 35–106 s and 134K–593K input tokens, with one compaction.
- **`gold_found` is a weak signal:** `compass` answered UID0196 correctly without touching the
  listed source file. The same figure is repeated in later bulletins.
- **ADAPT check** (`officeqa_adaptcheck.toml`, UID0196): `ours` started the corpus server and
  used it (8 and 12 calls).
  - `adapt` answered "Cannot determine from the available corpus data." (scored 0);
  - `adapt+anytime` answered 417.05 (wrong).

## 4b. officeqa_dev (2026-11-15)

`codex` and `compass` (v3) on the 23 dev questions. All 46 runs completed and were scored on the
first attempt.

| Method | exact | ≤0.1% | ≤1% | ≤5% | median input | median wall | median tool calls |
|---|---|---|---|---|---|---|---|
| `codex` | 3/23 | 4 | 6 | 9 | 151K | 25 s | 8 |
| `compass` | 3/23 | 5 | 8 | 12 | 390K | 68 s | 14 |

- **The two methods solve different questions** (3 each; McNemar p = 1.0). At this size, dev
  cannot separate them.
- **Run-to-run variance is large.** Three questions also ran in the smoke run, and outcomes
  changed between the two runs for both methods (UID0196: `compass` right, then wrong; UID0204:
  both right, then both 0.18 instead of 0.17).
- **`compass` misses narrowly more often.** It is within 1% but not exact on 5 questions, e.g.
  UID0039 (180,696 vs 180681) and UID0172 (372,535.02 vs 372,507.20). That pattern fits taking
  the figure from a different bulletin issue (revised versus originally reported) or a
  neighbouring column: the scoping and restatement problems that C2/C3 target.
- **`compass` failure modes worth fixing before the test run:**
  - *An intermediate result in the answer* (UID0009). The design call made "determine which
    bureau …" a requirement, and the answer became "Financial Management Service; $32.546 per
    bill". The scorer needs the number alone. The number was wrong as well.
  - *"Unavailable" answers* (UID0110, UID0223). These questions need GDP data that is not in
    the corpus. `compass` answered "unavailable" inside the tags; `codex` guessed (also wrong).
    OfficeQA scores an abstention as 0, the same as a wrong guess, so the loss here is small.
    But the withhold gate did not treat this as withholding.
  - Both fixes change `compass/`, so they wait until E2c has finished.
- **More dev data without touching test:** the 113 easy questions of `officeqa_full.csv` are
  not in the Pro set, so they could serve as an extra tuning pool.

## 4c. officeqa_dev2: COMPASS v4 (2026-11-15)

COMPASS v4 (compass/ fingerprint `cd5068538ca3f532`) changes three things:
- the design prompt: when a task asks for one final answer, that answer is one requirement, and
  the facts needed to reach it are steps;
- one instruction: follow the task's answer format exactly, and do not add other checklist
  results to the answer;
- the stop gate: "unavailable" and the like in the answer slot count as withheld when the task
  does not allow abstaining.

It ran on the same 23 dev questions. All runs completed on the first attempt. `codex` is
officeqa_dev's.

| Method | exact | ≤0.1% | ≤1% | ≤5% | "unavailable" answers | median input |
|---|---|---|---|---|---|---|
| `codex` | 3/23 | 4 | 6 | 9 | 1 | 151K |
| `compass` v3 | 3/23 | 5 | 8 | 12 | 2 | 390K |
| `compass` v4 | **8/23** | 10 | 10 | 14 | 0 | 311K |

- **Paired comparisons:**
  - v3 → v4: 5 questions gained, none lost (p = 0.062);
  - `codex` vs v4: `codex` alone 1, v4 alone 6 (p = 0.125).
- **The targeted failures are gone.** UID0009 now answers `$32.703` (correct) instead of
  "Financial Management Service; $32.546". UID0110 and UID0223 give estimates instead of
  "unavailable", though both are wrong.
- **The median design now has 1 requirement instead of 2,** and input tokens fell by about 20%.
- **Caveats:**
  - Some questions flip between identical reruns (UID0204 did before), so part of the gain may
    be noise.
  - These 23 questions have now informed a design decision. The test split is the clean check.
- **Gate:** the stop gate made 12 settle blocks and 1 withhold block. The abstention flag was
  never set (correct: OfficeQA does not allow abstaining).

## 4d. officeqa_dev3: COMPASS v4.1 (2026-11-15)

- **What changed:** v4.1 (compass/ `4f589d1862b8e8d0`) narrows the single-answer design rule to
  tasks whose only deliverable is the reply, and adds a verify-before-commit check for tasks that
  allow abstaining. For OfficeQA the code path is effectively the same as v4: the verify check
  never fired (0 blocks), and OfficeQA tasks are reply-only either way.
- **Result:** 23 dev questions, all completed on the first attempt.

| Method | exact | ≤0.1% | ≤1% | ≤5% | median input |
|---|---|---|---|---|---|
| `codex` | 3/23 | 4 | 6 | 9 | 151K |
| `compass` v3 | 3/23 | 5 | 8 | 12 | 390K |
| `compass` v4 | 8/23 | 10 | 10 | 14 | 311K |
| `compass` v4.1 | 5/23 | 5 | 9 | 11 | 316K |

- **v4 → v4.1:** v4 alone 4, v4.1 alone 1 (p = 0.38). With practically the same code, this
  measures run-to-run noise: a single pass over 23 questions moves by several questions.
- **The two runs together** solved 9 distinct questions. The v4 generation's level on dev is
  about 5–8 of 23, against 3 for `codex` and v3, but the evidence is weak.
  - v4.1 vs `codex`: `codex` alone 1, v4.1 alone 3 (p = 0.63).
  - v4.1 vs v3: v3 alone 2, v4.1 alone 4.
- **Consequence:** only the test split (110 questions) can show whether COMPASS beats Codex
  here.

## 5. Proposed experiments

1. **`officeqa_dev.toml`:** `codex` and `compass` on the 23 dev questions, 46 runs. Anything
   tuned for COMPASS on OfficeQA is tuned here and frozen before the test run. COMPASS code
   changes wait until the E2c LOCA run has finished.
2. **`officeqa_test.toml`** (proposed, not run): 110 test questions × `codex`, `codex+anytime`,
   `adapt`, `adapt+anytime`, `compass` = 550 runs.
   - At 110 questions, the standard error of one accuracy is about 4.7 points near 50%.

## 6. Caveats

- **Not comparable to Databricks' published agent numbers.** Their agents read the PDFs and had
  web search and code execution. Here it is corpus text only, no web, the same 48K context and
  60-minute budget as the other benchmarks.
- **Corpus-only caps the score equally for every method.** A third-party source says about 22%
  of the questions need data from outside the corpus (unverified).
- **Parsing.** The transformed text comes from scanned PDFs, and some tables are garbled (cells
  shifted, `nan` placeholders). Every method sees the same text.
- **Scorer leniency.** Year-like numbers in the answer are ignored, and units are normalized.
  These are upstream rules, kept so scores match the official scorer.

## 6. Test run (pre-registered)

*Plan recorded 2026-11-16 01:10 UTC, before the run started. Results are added below it.*

- **Config:** `configs/experiments/officeqa_test.toml`.
- **Data:** the 110 Pro test questions, corpus-only. None has been run by any method.
- **Methods:** `codex`, `codex+anytime`, `adapt`, `adapt+anytime`, `compass` (v4.1, frozen at
  compass/ `4f589d1862b8e8d0`; harness fingerprint `b86e35c6a5e8c674`).
  - One run each, 550 runs, interleaved per question.
  - Concurrency 3, 60-minute wall clock.
- **Metric:** `reward.py` at tolerance 0 (exact). 0.1%, 1% and 5% are secondary.
- **Planned comparisons** (110 questions paired, exact McNemar, Holm over these two):
  1. `compass` vs `codex+anytime`;
  2. `compass` vs `codex`.

  Secondary:
  - the tolerance levels;
  - single-source vs multi-source questions (`n_sources`);
  - `adapt` and `adapt+anytime`;
  - tagged and non-numeric answers, gold-file found/read;
  - stop-gate blocks and cost.
- **Expectation from dev** (23 questions, noisy): the v4 generation solved 5–8 against 3 for
  `codex`; two passes with practically the same code differed by 3 questions. The test result
  is the evidence; dev is not.

### Test results

*Added 2026-11-16 07:00 UTC.*
- **Run:** started 2026-11-15 ~00:40 UTC. Paused once by the subscription quota (01:33–02:01 UTC);
  the scheduler was restarted after the quota came back, and no run was cut mid-way.
- **Completion:** all 550 jobs were scored on their first attempt. 4 ADAPT runs crashed (its known
  `unhashable type` error) and 1 `codex+anytime` run failed; all 5 are scored as wrong.
- **Analysis:** `python3 -m bench.analysis.paired_report results/officeqa_test --planned
  compass:codex+anytime,compass:codex --strata n_sources --tolerances`; summary in
  `results/officeqa_test_summary.json`.

| Method | exact | accuracy (95% CI) | ≤0.1% | ≤1% | ≤5% | median input | median wall |
|---|---|---|---|---|---|---|---|
| `codex` | 32/110 | 29.1% (21–39) | 36 | 44 | 50 | 129K | 29 s |
| `codex+anytime` | 26/110 | 23.6% (16–33) | 30 | 34 | 45 | 119K | 27 s |
| `adapt` | 34/110 | 30.9% (22–40) | 38 | 44 | 53 | 151K | n/a |
| `adapt+anytime` | 31/110 | 28.2% (20–38) | 34 | 41 | 49 | 147K | n/a |
| **`compass` v4.1** | **41/110** | **37.3% (28–47)** | **45** | **57** | **65** | 330K | 75 s |

**Planned comparisons** (Holm over the two):

| COMPASS vs | wins / losses | Δ (95% CI, bootstrap over questions) | McNemar p | Holm p |
|---|---|---|---|---|
| `codex+anytime` | 19 / 4 | +13.6 (+5.5 to +21.8) | 0.003 | **0.005** |
| `codex` | 18 / 9 | +8.2 (−0.9 to +17.3) | 0.122 | 0.122 |

- **COMPASS ranks first on exact match and leads at every tolerance.** The gap widens as the
  tolerance loosens: +15 over `codex` at 5%. That fits dev's observation that many COMPASS misses
  are near misses.
- **The planned control comparison is significant, but partly because the control is weak here.**
  The never-withhold sentence *lowers* Codex on OfficeQA (−5.5; 8 / 14, p = 0.29), the opposite of
  LOCA. The strongest baseline here is `adapt` (30.9%). Against it COMPASS is +6.4 (14 / 7,
  p = 0.19), and against `codex` +8.2 (p = 0.12); neither is significant.
- **By number of source documents:**
  - single-source (57): COMPASS 22, `codex` 18, `codex+anytime` 14;
  - multi-source (53): COMPASS 19, `codex` 14, `codex+anytime` 12;
  - the direction is the same in both.
- **Answer format:** COMPASS left no answer untagged. `adapt` left 5 untagged; `codex+anytime` and
  `adapt+anytime` 1 each.
- **Gate:** 57 settle blocks and 4 withhold blocks across 110 runs.
- **Cost:** about 2.6× `codex`'s input tokens and wall clock. ADAPT's wall clock is missing from
  its run records (a reporting gap in our harness, not a zero).
- **Dev vs test:** dev (23 questions) under-predicted `codex` (3/23 = 13%, test 29%) and roughly
  matched COMPASS (5–8/23 = 22–35%, test 37%). The dev split was too small to rank methods.

### Control 1 (E3) on the test runs

*Added 2026-11-17 01:00 UTC, from §6's runs (no new runs).* COMPASS_PLAN.md §4.5 sets the
criterion: COMPASS must beat `adapt+anytime` on **both** answer rate and precision. An answer
counts as given when it is tagged and is not a non-answer such as "unavailable" (the stop gate's
`non_answer` test). Precision is exact matches among the answers given.

| Method | answered | precision when answered | exact |
|---|---|---|---|
| `codex` | 100/110 (90.9%) | 32.0% | 32 |
| `codex+anytime` | 100/110 (90.9%) | 26.0% | 26 |
| `adapt` | 94/110 (85.5%) | 36.2% | 34 |
| `adapt+anytime` | 101/110 (91.8%) | 30.7% | 31 |
| **`compass`** | **110/110 (100%)** | **37.3%** | **41** |

- **Control 1 is met on OfficeQA.** COMPASS answered every question; `adapt+anytime` withheld 9.
  The paired difference in answer rate is 9 / 0 (McNemar p = 0.004).
- COMPASS was also more precise: 37.3% against 30.7%. That difference is descriptive only.
- **The forced-answer sentence did not make the baselines answer more.** `codex+anytime`
  answered as often as `codex` (100 each) and was less precise.

## 7. E4 and E5 on the test split (pre-registered)

*Plan recorded 2026-11-17 00:35 UTC, before either run started. Results are added below it.*

Both runs use the 110 test questions and the same settings as §6. COMPASS is v4.1 (compass/
`4f589d1862b8e8d0`, recomputed before launch); the harness is as in git commit e26e312. The
seed number only labels a repeat; it does not change the question or the prompt.

**E5: equal budget** (`configs/experiments/officeqa_e5.toml`).
- **Runs:** two more `codex` runs per question (seeds 2 and 3). With §6's seed-1 run, each
  question has three Codex answers, at about 3× Codex's cost. On test, COMPASS used about 2.6×
  Codex's input tokens, so three runs give Codex slightly more budget than COMPASS had.
- **Vote rule** (fixed before the run, `bench/analysis/vote_report.py`):
  - two answers agree if the official scorer at tolerance 0 accepts each one with the other as
    the gold answer;
  - a run without a `<FINAL_ANSWER>` tag does not vote;
  - the largest group of agreeing answers wins; a tie, including three different answers, goes
    to the group with the lowest seed;
  - if no run is tagged, the question counts as wrong.
- **Planned comparison** (one test, exact McNemar over 110 questions): `compass` (§6's run) vs
  `codex` majority of 3.
- **Secondary:**
  - each Codex seed alone (run-to-run spread);
  - "any of 3 correct", an oracle upper bound that is not a fair comparison;
  - the tolerance levels;
  - cost: the three Codex runs' total input tokens against COMPASS's one run.

**E4: ablations** (`configs/experiments/officeqa_e4.toml`).
- **Runs:** three methods, one run per question each, interleaved, at the same time:
  - `compass`: full v4.1, a second run per question (seed 2);
  - `compass-nostopgate`: the stop hook logs but never blocks;
  - `compass-noautodesign`: no design call, so no requirements or coverage tables. The stop gate
    still runs. On OfficeQA abstention is not allowed with or without the design.
- **Planned comparisons** (exact McNemar over 110 questions, Holm over the two):
  1. `compass` (seed 2) vs `compass-nostopgate`;
  2. `compass` (seed 2) vs `compass-noautodesign`.
- **Secondary:**
  - `compass` seed 1 (§6) vs seed 2 (retest);
  - each ablation against §6's baselines;
  - gate blocks and cost.
- **Expectation:** small effects. On test the gate blocked 61 times in 110 runs (57 settle, 4
  withhold), and the median design had one requirement. A difference of a few points will not be
  significant at 110 questions, so effect sizes are the main result.

**Note during the run (2026-11-17 02:00 UTC).**
- **What happened:** 13 runs failed at Codex CLI start-up with "timed out waiting for cloud config
  bundle after 20s". No model request was made. They are 12 E5 `codex` runs (01:41–01:42 UTC) and
  1 E4 `compass` run (01:02 UTC).
- **Why the harness scored them:** its start-up check knows only MCP-server failures, so it scored
  these runs as wrong. The standing rule scores each job on its first attempt that made a model
  request, so they are re-run.
- **How:** they keep their folders and go back to pending without using an attempt. E5's 12 were
  re-queued at once. E4's one will be re-queued after E4's scheduler finishes.
- **Earlier experiments are not affected.** No scored run in any earlier experiment has this error.
- **What I had seen:** only the E5 log's closing per-stratum line. No comparison had been computed.

### E5 results (equal budget)

*Added 2026-11-17 02:10 UTC.*
- **Run:** 00:45–01:56 UTC. All 220 runs were scored: 208 on their first attempt, and the 12
  start-up failures (note above) on their re-run.
- **Analysis:** `python3 -m bench.analysis.vote_report --vote codex --exps results/officeqa_test
  results/officeqa_e5 --against compass --against-exp results/officeqa_test`; summary in
  `results/officeqa_e5_summary.json`.

| Run | exact | ≤0.1% | ≤1% | ≤5% | median input per question |
|---|---|---|---|---|---|
| `codex` seed 1 (§6) | 32 | 36 | 44 | 50 | 129K |
| `codex` seed 2 | 27 | 30 | 36 | 47 | 144K |
| `codex` seed 3 | 28 | 31 | 39 | 51 | 147K |
| **`codex` majority of 3** | **35** | 38 | 46 | 52 | 458K (three runs) |
| `codex` any of 3 (oracle, not a fair comparison) | 48 | 52 | 61 | 70 | — |
| `compass` (§6, one run) | **41** | 45 | 57 | 65 | 330K |

**Planned comparison:** `compass` vs `codex` majority of 3: 14 / 8, Δ = +5.5 points (−2.7 to
+13.6), McNemar p = 0.29. **Not significant.**

- **At equal or larger budget, Codex closes about half of the gap.**
  - The three Codex runs used 1.2× COMPASS's input tokens in total (53.5M vs 44.0M; median per
    question 1.4×) and about the same wall clock (208 vs 194 minutes summed).
  - The vote raised Codex from 32 to 35. COMPASS's lead over Codex fell from +8.2 to +5.5 points.
- **Seed 1 was Codex's best run.** Seeds 2 and 3 solved 27 and 28, so one Codex run averages
  29.0 (26.4%). §6's comparison against seed 1 therefore did not flatter COMPASS.
- **Voting helps little because Codex's answers rarely agree.**
  - In 64 of 110 questions no two answers matched, so the vote fell back to seed 1 by the tie
    rule. All three agreed on only 16.
  - The gap between the vote (35) and "any of 3" (48) shows that Codex often reaches the right
    number in some run but has no way to tell which run.
- **COMPASS still leads at every tolerance.** At 1% the lead is 57 vs 46, at 5% 65 vs 52.
- **Caveat:** seeds 2 and 3 ran a day after seed 1 and COMPASS. OfficeQA's data do not depend on
  the date, but service drift cannot be ruled out.

### E4 results (ablations)

*Added 2026-11-17 07:30 UTC.*
- **Completion:** all 330 jobs were scored, and every run completed. The one start-up failure
  (UID0246 `compass`) was re-run as planned and is scored on the re-run. No other scored run
  has the start-up error.
- **Analysis:** `python3 -m bench.analysis.paired_report results/officeqa_e4 --planned
  compass:compass-nostopgate,compass:compass-noautodesign --tolerances`. The summary is in
  `results/officeqa_e4_summary.json`.

| Method | exact | accuracy (95% CI) | ≤0.1% | ≤1% | ≤5% | median input | median wall |
|---|---|---|---|---|---|---|---|
| `compass` seed 1 (§6) | 41/110 | 37.3% (28–47) | 45 | 57 | 65 | 330K | 75 s |
| **`compass` seed 2** | **38/110** | 34.5% (26–44) | 44 | 50 | 58 | 344K | 64 s |
| `compass-nostopgate` | 33/110 | 30.0% (22–39) | 33 | 43 | 54 | 207K | 46 s |
| `compass-noautodesign` | 32/110 | 29.1% (21–39) | 34 | 44 | 55 | 175K | 36 s |
| `codex` (§6, for reference) | 32/110 | 29.1% (21–39) | 36 | 44 | 50 | 129K | 29 s |

**Planned comparisons** (Holm over the two):

| `compass` seed 2 vs | wins / losses | Δ (95% CI, bootstrap over questions) | McNemar p | Holm p |
|---|---|---|---|---|
| `compass-nostopgate` | 9 / 4 | +4.5 (−1.8 to +10.9) | 0.267 | 0.476 |
| `compass-noautodesign` | 12 / 6 | +5.5 (−1.8 to +12.7) | 0.238 | 0.476 |

- **Neither planned comparison is significant, as the plan expected.**
  - Each component is worth about 5 points. Removing either one brings COMPASS down to Codex's
    level: 33 and 32, against 32 for `codex`.
  - Against §6's seed-1 run the gaps are larger: +7.3 over the no-gate ablation (14 / 6,
    p = 0.12) and +8.2 over the no-design ablation (19 / 10, p = 0.14).
- **The gate's effect can also be read off directly, and it agrees with the ablation.**
  - Seed 2: the gate blocked at least once in 65 of 110 runs (62 settle and 15 withhold blocks).
  - Comparing the answer at the first block with the final answer: 5 went from wrong to right
    and none from right to wrong. 24 runs changed their answer after the block; 41 kept it.
  - Seed 1 (§6): 57 runs had a block; 7 went from wrong to right and none from right to wrong.
  - So across both runs, the blocks fixed 12 answers and broke none. Seed 2's net +5 equals the
    ablation's 9 − 4.
- **Without the design call, the gate checks only for withheld answers.** There are no
  requirements, so the settle check never fires. This ablation therefore removes the design and
  the settle blocks together. It made 10 withhold blocks, and 1 answer went from wrong to right.
- **Retest:** seed 2 solved 38 and seed 1 solved 41 (9 / 12, p = 0.66).
  - 29 questions were solved by both runs, and 50 by at least one.
  - The 3-point gap between two runs of the same method is about as large as each component's
    effect. One run per arm cannot separate them.
- **Against §6's baselines, seed 2 points the same way, by smaller margins:**

  | Baseline | Δ | wins / losses | p |
  |---|---|---|---|
  | `codex+anytime` | +10.9 | 19 / 7 | 0.029 |
  | `adapt+anytime` | +6.4 | 15 / 8 | 0.21 |
  | `codex` | +5.5 | 15 / 9 | 0.31 |
  | `adapt` | +3.6 | 15 / 11 | 0.56 |

  Both ablations are within 2 points of `codex`, `adapt` and `adapt+anytime`. They lead
  `codex+anytime` by 5.5 and 6.4 points, not significantly.
- **Tolerance:** full COMPASS leads both ablations at every level. The gap is widest at 0.1%:
  44 against 33 and 34.
- **Cost:** the two components account for most of COMPASS's extra tokens.
  - Median input per run: 344K with both components, 207K without the gate, 175K without the
    design, and 129K for `codex`.
  - Total input: 45.6M, 31.6M and 24.5M, against 18.1M for `codex`.
  - So the gate costs about 1.4× the tokens for its +4.5 points. The design call, with the
    settle checks that depend on it, costs about 1.9× for +5.5.

## 8. Development after v4.1: a larger dev split, C2/C3, corroboration (2026-11-17)

Everything in this section ran on dev questions only. The test split was not touched.

**Where the code is (added 2026-11-18).** Neither C2/C3 nor corroboration is part of the final
version, so main keeps COMPASS v4.1 (`4f589d1862b8e8d0`) and a harness without them:
- **C2/C3 for OfficeQA** (§8.3): branch `c2c3`.
- **Corroboration** (§8.4–8.5, §9): branch `c2c3-dataspace`. This covers `bench/core/corroborate.py`,
  `bench/analysis/corr_report.py`, the adapter's `same_answer` rule, `vote_report.py --agree
  either`, and the configs `officeqa_corrcheck` and `officeqa_corrtest`. The commands in §8.4–§9
  run from that branch.
- **On main:** the `dev_ext` and `dev_check` splits, and the configs `officeqa_devx`,
  `officeqa_devx2` and `officeqa_e5b` (plain `codex` and `compass` runs).

### 8.1 Larger dev split

The Pro dev split (23 questions) was too small to tune on. `bench/adapters/officeqa.py` adds two
splits built from `officeqa_full.csv`, which holds the 133 Pro questions plus 113 easier ones that
no earlier experiment used:
- **`dev_ext`, 92 questions:** the 23 Pro dev questions plus 69 of the easy ones. All tuning uses it.
- **`dev_check`, 44 questions:** the other easy questions (salted hash, tag `check`, share 1/3),
  held out for one check before a version is frozen.
- Neither split overlaps the 110 test questions.

### 8.2 Baselines and the noise floor

| Run (`dev_ext`, 92 questions) | exact |
|---|---|
| `codex`, five runs (`officeqa_devx` seed 1, `officeqa_devx_codex` seeds 4–5, and the fresh second runs of `officeqa_corrdev1`'s `codex+corr` seeds 1–2) | 34, 34, 37, 33, 31 (mean 33.8) |
| COMPASS v4.1, two runs (`officeqa_devx` seed 1, `officeqa_devx2` seed 2) | 49, 45 (mean 47.0) |

- **Single runs are noisy.** The two v4.1 runs disagree on 28 questions.
  - Over the eight COMPASS runs of §8.2–8.3, 68 of the 92 questions were solved in some runs and
    missed in others. Only 11 were solved every time and 13 never.
  - From the per-question solve rates, one run's total has a standard deviation of about 3.6
    questions.
  - So a 3–5 point difference between two single runs, on dev or on test, is within noise. This
    applies to §6 and §7 as well, where each arm had one run.
- **Where v4.1 fails** (the 43 misses of seed 1):
  - 14 runs never reached a source file of the gold answer;
  - 10 saw it only in search results;
  - 19 read it but reported a wrong number.

### 8.3 C2/C3: three design rounds, no gain (negative result)

C2 (corpus-side views) and C3 (normalization and reconciliation) were built as COMPASS_PLAN §3.6
describes them. The code is on branch `c2c3` and is **not** part of any frozen version:
- **Segmenter:** Treasury Bulletin tables with their titles, codes, units and periods.
- **Index:** a task-agnostic SQLite/FTS5 index of every table in the corpus, built once without
  seeing any question.
- **`query` tool:** `tables` / `rows` / `series` views over the index.
- **Ledger:** segment ranges are added to the coverage ledger.
- **C3:** parsed values with units and scales, and a `series` view that groups one quantity across
  every issue that reprints it and marks revisions.

| Round | Change | Runs (exact / 92) | median input | index queries per question |
|---|---|---|---|---|
| 1 | C2 + C3, and C2 alone (`compass-noreconcile`) | 46, 48 | 369–377K | 14–17 |
| 2 | + the stop gate blocks an answer resting on index rows whose table was never read | 44, 43 | 369K | 10 |
| 3 | index only for table work, prose search left to `search`; two runs of the same code | 37, 49 | 308–333K | 7–8 |

- **No gain.**
  - The six runs average 44.5, against 47.0 for v4.1's two runs, at 1.2–1.45× the tokens.
  - The deficit is within the noise of §8.2, but no run beat v4.1.
- **C3 had no effect of its own:** C2 + C3 against C2 alone, 16 / 15 in round 1 and 11 / 13 in
  round 2.
- **C2 changes which questions are solved, not how many.**
  - Of the 31 questions both v4.1 runs missed, C2 solved 9 in at least half of its six runs.
  - Of the 33 both v4.1 runs solved, C2 missed 12 in at least half of its runs.
- **Failure modes seen in the traces:**
  - answering from index rows without reading the table;
  - choosing the wrong issue of a table that is reprinted with revisions;
  - the index's ranked text search replacing exact-phrase search;
  - narrowing to the issue named after a month, when that month's data appear only in a later
    issue.
- **Conclusion:**
  - On OfficeQA the bottleneck is not finding the table. Most misses are reached-but-wrong, or
    vary from run to run.
  - C2/C3 stay on the branch as a documented negative result.
  - SLIDERS FQ, with scales, prior-period columns and restatements, would be a fairer second test
    of them once its data are available.

### 8.4 Corroboration: dev round 1

**Idea.** Per-question outcomes vary between runs, while wrong answers scatter and right ones
agree:
- A plurality vote over the eight runs of §8.2–8.3 solves 62 of 92, against 45 for one run.
- One run uses about a minute of its 60-minute budget.

So the unused wall clock is spent on independent derivations (`bench/core/corroborate.py`):
- `<base>+corr`:
  - sub-runs 1 and 2 are independent runs of the base method;
  - if their answers agree, that is the answer;
  - otherwise a third run decides by majority (three different answers: the first run's).
- `<base>+adj`: as `+corr`, but on a disagreement the third sub-run is a **reconciliation run**.
  - It gets the task plus both attempts' records: the answer, the rows of the attempt's data
    structures (C1 cells with the values used and how the answer was computed), and the corpus
    file and lines each source points to.
  - It must find where the attempts diverge, check those points in the corpus, and answer. Its
    answer is final.
  - The records exist only for COMPASS runs, so this variant is COMPASS-specific.
- **Shared rules:**
  - Every sub-run is a complete run in its own folder (workspace, session, store).
  - A new sub-run starts only while at least 300 s of the task's wall clock remain.
  - Answers agree if the official scorer at tolerance 0 accepts one with the other as gold, **in
    either direction**.
  - The scorer is asymmetric, so E5's both-directions rule split 6 of the 92 v4.1 pairs that give
    the same number with and without units (all scored alike).

**Design** (`officeqa_corrdev1`, branch `c2c3`):
- Sub-runs 1 and 2 were **reused** from the existing runs:
  - v4.1 from `officeqa_devx` seed 1 and `officeqa_devx2` seed 2;
  - Codex from `officeqa_devx` seed 1 plus a fresh second run.
- So the two COMPASS variants differ only in the third step, which runs on the 51 questions where
  the two v4.1 answers disagree.
- Seeds 1 and 2 are two draws of that third step.

| Method | exact, seeds 1 / 2 | total input (92 questions) |
|---|---|---|
| `codex`, one run (mean of five) | 33.8 | 14.6M |
| `codex` majority of 3 / of 5 (order-averaged over the five runs) | 38.4 / 45.0 | ≈44M / 73.1M |
| v4.1, one run (mean of two) | 47.0 | 32.6M |
| `compass@v4.1+corr` (majority of 3) | 56 / 55 as run; **53.0 / 51.5 order-neutral** | 88.2M / 84.4M |
| **`compass@v4.1+adj`** | **56 / 56** | 74.4M / 74.4M |

- **The reused first run was the better one** (49 against 45). That biases `+corr`, whose
  three-way ties go to sub-run 1.
  - With ties sent to sub-run 2 instead, `+corr` solves 50 / 48. In a fresh composite, sub-run 1
    is a random draw, so the order-neutral mean is the fair figure.
  - `+adj` does not depend on the tie rule. Its prompt shows the better run first, as Attempt A.
    The reconciliation run picked A in 21 and 26 of its 51 cases, and B in 19 and 12.
  - It picked the right attempt 72% of the time when A was the right one and 62.5% when B was.
    Swapping the order would move its total by less than half a question.
- **What the reconciliation run did** with the 51 disagreements, per seed:
  - **28 had one right answer:** it picked the right one 19 times.
  - **23 had none:** it found the right answer 4 times. A majority vote cannot recover these.
- **`+adj` against `+corr`:** +3.0 and +4.5 questions order-neutral (seeds 1 and 2), with 12–16%
  fewer tokens. This is suggestive at dev scale, not established.
- **Against Codex:**
  - Corroboration helps Codex too: from 33.8 to 38.4 with three runs and 45.0 with five.
  - Codex's answers seldom agree, so voting gains less for it. At about the same tokens, `+adj`
    solves 56 against Codex's 45.0.
  - With three runs each, `compass@v4.1+corr` against `codex+corr`: 20 / 4 (p = 0.002) and
    20 / 5 (p = 0.004).
- **The gain is on the easy questions:**

  | | easy (69) | hard, Pro dev (23) |
  |---|---|---|
  | v4.1, one run | 44, 40 | 5, 5 |
  | `compass@v4.1+adj` | 50, 50 | 6, 6 |
  | `codex`, one run | 31 | 3 |

  The test split has only Pro questions, so the effect there may be much smaller.
- **Cost:**
  - `+adj` used 2.3× v4.1's input tokens and 2.55 sub-runs per question.
  - Wall clock per question: median 140 s, longest 15 min.

### 8.5 Frozen: v4.1 + reconciliation (2026-11-17 21:05 UTC)

- **Method:** `compass@v4.1+adj`.
- **COMPASS:** `results/compass_v4.1_pkg`, extracted from `results/compass_v4.1_snapshot.tar.gz`,
  fingerprint `4f589d1862b8e8d0`. Identical to `compass/` on main, which is unchanged since v4.1.
- **Corroboration:** `bench/core/corroborate.py`, sha256[:16] `5d2f36d487f6b638`. The same file
  ran in §8.4.
- **Harness:** fingerprint `f4a1db27dacedb33`, computed like the COMPASS fingerprint over
  `bench/core/`, `bench/codexrun/`, `bench/adapters/officeqa.py` and
  `bench/adapters/corpus_mcp.py`.
- **Scope:** corroboration applies to tasks with one final answer that two runs can be compared
  on. On tasks scored by an environment's final state (LOCA), the version is plain v4.1.
- No `reuse` option from here on: every sub-run is launched fresh.

## 9. v4.1 + reconciliation: freeze check and test (pre-registered)

*Plan recorded 2026-11-17 21:09 UTC, before either run started. Results are added below it.*

Version: §8.5 (`compass@v4.1+adj`; COMPASS `4f589d1862b8e8d0`, corroboration `5d2f36d487f6b638`,
harness `f4a1db27dacedb33`). Settings as in §6: `gpt-6-luna`, 48K context, 60-minute wall clock per
question for all of a composite's sub-runs together, ChatGPT subscription lane. Every sub-run is
launched fresh. The seed number only labels a repeat.

**Step 1: freeze check on `dev_check`** (`configs/experiments/officeqa_corrcheck.toml`)
- **Runs:** `compass@v4.1+adj` and `codex+corr`, one run each per question, on the 44 held-out
  easy questions.
- **Pass criterion:** `compass@v4.1+adj` solves at least as many questions as its own first
  sub-run, which is one plain v4.1 run of the same question.
  - If it fails, the test run does not start, and development goes back to `dev_ext`.
- **Also reported:**
  - the gain over the first sub-run, and the decisions;
  - `codex+corr` against its own first sub-run;
  - `compass@v4.1+adj` against `codex+corr`.
- **Expectation:** all 44 are easy questions. On easy dev questions the gain was +8 of 69.

**Step 2: test** (`configs/experiments/officeqa_corrtest.toml`, `configs/experiments/officeqa_e5b.toml`)
- **Runs** on the 110 test questions, all at the same time:
  - `compass@v4.1+adj`, the frozen version;
  - `compass@v4.1+corr`, a majority of three, secondary;
  - two more plain `codex` runs (seeds 4 and 5). With §6's seed 1 and E5's seeds 2 and 3, each
    question then has five Codex answers.
- **Codex majority of 5** (`bench/analysis/vote_report.py --agree either`):
  - two answers agree if the official scorer at tolerance 0 accepts one with the other as gold,
    in either direction (the rule corroboration uses);
  - a run without a `<FINAL_ANSWER>` tag does not vote;
  - the largest group wins, and a tie goes to the group with the lowest seed;
  - if no run is tagged, the question counts as wrong.
  - Seed 1 was Codex's best test run (32 against 27 and 28), so the tie rule favours Codex.
- **Planned comparisons** (exact McNemar over the 110 questions, Holm over the two):
  1. `compass@v4.1+adj` vs Codex majority of 5. On dev the two cost about the same input tokens.
  2. `compass@v4.1+adj` vs its own first sub-run (one plain v4.1 run, scored alone).
- **Secondary:**
  - `compass@v4.1+corr`, against the same two references and against `+adj`. These are separate
    fresh draws, not paired on the first two runs as on dev.
  - Codex majority of 5 under E5's both-directions rule, and averaged over the order of the five
    runs.
  - Codex majority of 3 (E5) for continuity.
  - `compass@v4.1+adj` against §6's `compass` (seed 1) and E4's `compass` (seed 2).
  - The tolerance levels.
  - The decisions (agree / reconciled / vote / out of time) and their accuracy.
  - Cost: total input tokens of all sub-runs, against the five Codex runs and against one v4.1 run.
- **Expectation:** the test questions are all Pro questions. On the 23 Pro dev questions,
  `+adj` gained only 1 (5 to 6), so the effect on test may be small. A tie with Codex's
  majority of 5 is a plausible outcome. Planned comparison 2 has little power: on dev the same
  comparison gave 13 / 6 and 10 / 3 (p = 0.17 and 0.09), so only a large effect would be
  significant.
- **Analysis:**
  - `python3 -m bench.analysis.corr_report results/officeqa_corrtest`;
  - `python3 -m bench.analysis.vote_report --vote codex --exps results/officeqa_test results/officeqa_e5 results/officeqa_e5b --against compass@v4.1+adj --against-exp results/officeqa_corrtest --agree either`.

### Freeze check results (`dev_check`)

*Added 2026-11-17 21:35 UTC.*
- **Run:** 21:10–21:32 UTC. All 88 jobs were scored on their first attempt, and every sub-run
  completed.
- **Analysis:** `python3 -m bench.analysis.corr_report results/officeqa_corrcheck --pair
  compass@v4.1+adj:codex+corr`; summary in `results/officeqa_corrcheck_summary.json`.

| Method (44 questions) | exact | sub-run 1 alone | sub-run 2 alone | decisions (right / n) | total input |
|---|---|---|---|---|---|
| **`compass@v4.1+adj`** | **34** | 29 | 23 | agree 18 / 22, reconciled 16 / 22 | 30.0M |
| `codex+corr` | 29 | 25 | 26 | agree 16 / 18, vote 13 / 26 | 16.6M |

- **Passed.** `compass@v4.1+adj` solved 34 against 29 for its own first sub-run: 5 / 0,
  p = 0.062. Against the mean of its two single runs (26.0) the gain is 8.
- **The reconciliation run:**
  - **16 disagreements had one right answer:** it picked the right one in 15.
  - **6 had none:** it found the right answer in 1.
- **Against `codex+corr`:** 6 / 1 (p = 0.125). `codex+corr` against its own first sub-run:
  4 / 0.
- **Cost:**
  - `+adj` averaged 2.5 sub-runs per question, at 1.8× `codex+corr`'s tokens.
  - Wall clock per question: median 117 s, longest 6.3 min.
- The test runs started at 21:32 UTC as planned.

### Note: a service error during the test runs (rule fixed before any test result was looked at)

*Added 2026-11-17 22:02 UTC, while `officeqa_corrtest` was running. No test score had been looked at.*
- **What happened:** one `officeqa_e5b` run (UID0117, `codex` seed 4) ended `failed`. After 7
  model requests, the service answered HTTP 400 `model_not_found`: "The 'gpt-6-luna' model is not
  supported when using Codex with a ChatGPT account".
  - Across every run of the project, including all sub-runs, this is the only occurrence.
  - It is a service fault, not an agent outcome. The harness, frozen for this test, does not
    classify it as infrastructure trouble, so it was scored like an ordinary failed run.
- **Rule:**
  - A run or sub-run that ended on this 400 `model_not_found` error is infrastructure trouble,
    whatever was scored.
  - Its job goes back to pending without using an attempt, keeps its folder, and is re-run from
    scratch, as E5's start-up failures were.
  - For a composite, the whole composite is re-run.
  - All scored jobs of `officeqa_corrtest` and `officeqa_e5b` are scanned for the error once the
    runs end, and every re-run is listed with the results.
- **Network outage, 22:56–23:00 UTC (added 23:07 UTC; no test score had been looked at).**
  - **What happened:** DNS lookups on the machine running the experiments failed.
    - Sub-runs started in that window failed at Codex CLI start-up with "Failed to load cloud
      config bundle (workspace-managed policies)". No model request was made: the same class as
      E5's start-up failures (§7 note).
    - One running sub-run failed mid-run when the COMPASS proxy could not resolve the service host
      (HTTP 502, `gaierror 8`).
    - The harness scored 6 composites whose three sub-runs all failed at start-up as errors. It
      scored one composite (UID0083 `+corr`), whose second sub-run hit the 502 and whose third
      failed at start-up, on its first sub-run alone.
  - **Action:** the scheduler was stopped at 23:03 UTC.
    - Those 7 composites, and the 8 composites that were running when it stopped, went back to
      pending without using an attempt. They keep their folders.
    - The standing rule applies: a job is scored on an attempt whose sub-runs all reached the
      model.
    - The scheduler was restarted once DNS resolved again (23:06 UTC).
  - **No other scored composite has a failed sub-run.** The remaining 156 scored composites:
    every sub-run completed.

### Test results

*Added 2026-11-17 23:38 UTC.*
- **Run:** 21:32–23:36 UTC, with the outage restart noted above. All 220 composite jobs and all
  220 Codex runs were scored. Every sub-run completed, and none has a service error.
- **Analysis:**
  - `python3 -m bench.analysis.corr_report results/officeqa_corrtest --pair compass@v4.1+adj:compass@v4.1+corr`;
  - `python3 -m bench.analysis.vote_report --vote codex --exps results/officeqa_test results/officeqa_e5 results/officeqa_e5b --against compass@v4.1+adj --against-exp results/officeqa_corrtest --agree either`;
  - summaries in `results/officeqa_corrtest_summary.json` and `results/officeqa_corrtest_vote5.json`.

| Method (110 test questions) | exact | ≤0.1% | ≤1% | ≤5% | total input | median input |
|---|---|---|---|---|---|---|
| `codex`, one run (mean of five) | 28.8 | — | — | — | 18.1M (seed 1) | 129–147K |
| `codex` majority of 5 (tie → seed 1) | 39 | 42 | 50 | 58 | 87.3M | 747K |
| `codex` majority of 5, order-averaged | 37.0 | — | — | — | 87.3M | — |
| COMPASS v4.1, one run (mean of six: §6, E4, and the first two sub-runs of each composite) | 38.3 | — | — | — | 44.0–45.6M | 330–344K |
| `compass@v4.1+corr` (majority of 3) | 40 | 43 | 49 | 59 | 123.4M | 889K |
| **`compass@v4.1+adj`** | **43** | **50** | **60** | **65** | 107.9M | 743K |

**Planned comparisons** (exact McNemar, Holm over the two):

| `compass@v4.1+adj` vs | wins / losses | Δ | McNemar p | Holm p |
|---|---|---|---|---|
| `codex` majority of 5 | 10 / 6 | +3.6 points (−3.6 to +10.9) | 0.454 | 0.454 |
| its own first sub-run (one v4.1 run, 38) | 8 / 3 | +4.5 points | 0.227 | 0.454 |

- **Neither planned comparison is significant.**
  - The direction matches dev, but the effect is about half its dev size: +5 questions over one
    v4.1 run, against +9 on `dev_ext` and +8 on `dev_check`.
  - This is what the plan expected from the Pro dev questions (5 to 6).
- **Why the effect is small on test:** most disagreements had no right answer to reconcile.
  - The first two sub-runs agreed on 45 questions, and 26 of those were right (58%, against 80% on
    `dev_ext`).
  - **Of the 65 disagreements, 43 had no right answer in either attempt.** The reconciliation run
    found the right answer in 2 of them.
  - **22 had one right answer:** it picked the right one 15 times (68%, as on dev).
- **At about equal tokens, COMPASS still leads Codex, by less.**
  - Median input per question was the same (743K vs 747K). Total input was 1.24× the five Codex
    runs.
  - One run each: 38.3 vs 28.8, a lead of 9.5 questions.
  - Against Codex's majority of 5 the lead is 4 questions, or 6 against the order-averaged vote
    (37.0). Seed 1, Codex's best run, wins its ties.
  - Voting gains Codex more on test than reconciliation gains COMPASS: +10.2 against +4.7 over
    one run.
- **Secondary results:**
  - `+adj` against `+corr`: 8 / 5 (p = 0.58), the same direction as dev. `+corr` gained nothing
    over its own first sub-run (3 / 4); that first sub-run was a good draw (41).
  - Against §6's `compass` (41): `+adj` 12 / 10, `+corr` 7 / 8. Against E4's `compass` (38):
    `+adj` 10 / 5, `+corr` 10 / 8. None is significant.
  - Codex majority of 5 under E5's both-directions rule: 39, the same.
  - **Tolerance:** `+adj` leads Codex's majority of 5 at every level, most at 0.1% and 1% (50 vs 42,
    60 vs 50).
- **Cost:**
  - `+adj` averaged 2.59 sub-runs: 2.4× the input of one v4.1 run and 6.0× one Codex run.
  - Wall clock per question: median 169 s, 90th percentile 6.2 min, longest 40 min, within the
    60-minute budget.
- **Conclusion:**
  - Reconciling two independent v4.1 runs is a modest, not significant, improvement on the hard
    test questions, at 2.4× the tokens.
  - Most of its dev gain came from easy questions, where the two attempts usually include a right
    answer.
  - At equal tokens it keeps COMPASS ahead of a Codex majority vote by 4–6 questions, not
    significantly. E5 had found that at about equal budget Codex closes part of the gap; this
    run agrees.
