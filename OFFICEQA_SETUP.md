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
