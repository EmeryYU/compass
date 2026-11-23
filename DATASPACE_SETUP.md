# DataSpace setup: complete tables from heterogeneous workspaces

2026-11-17. DataSpace (HKUSTDial, arXiv:2608.03451) gives an agent a question and a workspace of
mixed files: CSV, JSON, SQLite, Markdown, PDF and video. The agent must return the complete
requested relation as one CSV.

It was chosen as the benchmark where C2/C3 are most likely to matter:
- the evidence is spread across file types that one text search does not cover;
- answers need joins and aggregates across files;
- the result must be complete;
- the official evaluator compares typed values under per-task precision and unit rules.

It needs no API key: the evaluator uses only Python's standard library, with no LLM judge.

## 1. Sources and versions

| What | Where | Version | License |
|---|---|---|---|
| Benchmark release (410 task inputs; references for 60) | HF dataset `HKUSTDial/DataSpace`, `release/DataSpace-Benchmark.zip` (2.88 GB, not gated) | revision `96be1925`, zip sha256 `68f221fa…` | MIT |
| Evaluator `evaluation/evaluate.py`, baseline harness | github.com/HKUSTDial/DataSpace | commit `6491caa4` | MIT |

- **Local copies:**
  - `third_party/dataspace_data.nosync/`: the zip, plus the inputs of the 60 public-reference
    tasks (2.2 GB) and `metadata/`.
  - `third_party/dataspace_repo/`: the repository.
  - All 1,155 extracted files match the release's `checksums.sha256`.
- **Gold answers and configs are never unpacked.** The scorer reads them from the zip into a
  temporary folder for each run and removes it afterwards.
- The adapter checks the SHA-256 of the evaluator and of `metadata/task_metadata.csv` before use.
- **Re-download:**

```bash
curl -L -o third_party/dataspace_data.nosync/DataSpace-Benchmark.zip https://huggingface.co/datasets/HKUSTDial/DataSpace/resolve/96be19257d7aa251dbce4771d46a26fc36f6dc52/release/DataSpace-Benchmark.zip
```

- Then extract the 60 tasks' inputs and `metadata/`, with every member path checked for traversal
  and every file checked against the release checksums:

```bash
python3 -I bench/adapters/dataspace_extract.py third_party/dataspace_data.nosync
```

## 2. How it is wired into the harness

- **Adapter:** `bench/adapters/dataspace.py`.
  - **Inputs:** the task's `context/` is cloned copy-on-write (APFS `cp -c`, no extra space) into
    `<job>/input/context`. That is outside the agent's workspace, so Codex's workspace-write sandbox
    makes it read-only. The official harness mounts it read-only too. Only that task's files are
    there.
  - **Prompt:** the official native-harness contract (`relation-v2`,
    `baseline/src/dataspace_baselines/core/prompt.py`), verbatim except for three paths: the input
    folder; `./prediction.csv`, since Codex's working directory is the run's workspace, as the
    official harness runs Codex in its output folder; and the tool manifest.
    `tests/test_dataspace.py` checks the text against the official source.
  - **Answer:** `<run>/workspace/prediction.csv`, scored by the official `evaluate_task` under the
    task's frozen config. Binary: correct only if the whole table matches.
  - **Audit:** every run's events (commands, scripts it wrote, messages) are searched for the
    release zip, `gold.csv`, `evaluation/configs` and the repository path. A hit is reported as
    `gold_access` and marks the run `suspect`.
- **Data Workbench** (`third_party/dataspace_workbench.conda`): the official Dockerfile's tool list,
  built natively for arm64 from conda-forge only, in the project.
  - Programs: Python 3.11, poppler (`pdftotext`, `pdfinfo`, `pdftoppm`), `ffmpeg`/`ffprobe`,
    `ripgrep`, `jq`, `sqlite3`, `tesseract` with English and Simplified Chinese.
  - Python packages, pinned as in the Dockerfile: numpy 2.4.6, opencv-python-headless 5.0.0.93,
    pandas 3.0.3, pdfplumber 0.11.10, pillow 12.3.0, pyarrow 25.0.0, pymupdf 1.28.0, pypdf 6.14.2,
    pytesseract 0.3.13.
  - Exact package lists: `configs/dataspace_workbench_conda.txt`, `configs/dataspace_workbench_pip.txt`.
  - Manifest shown to the agent: `bench/adapters/dataspace_TOOLS.md`. It is the official
    `TOOLS.md`, plus one sentence saying that the tools are first on PATH and where the output
    folder is.
- **Two harness additions,** used only by this adapter:
  - `Prepared.env`: an adapter's extra environment for the agent process, the same for every
    method. DataSpace puts the workbench first on PATH and sets the Dockerfile's thread limits.
  - `CODEXRUN_LOGIN_SHELL=0`: the Codex config gets `allow_login_shell = false`, as in the
    official DataSpace Codex harness.
    - **Why it is needed:** Codex 0.159 runs commands with `bash -lc`. The login profile on this
      machine then moved the system Python 3.12 and an Intel Tesseract ahead of the workbench. A
      probe run found this.
    - With the switch, commands run with `bash -c`. `python3`, `pdftotext`, `tesseract` and
      `ffmpeg` resolve to the workbench (second probe). `rg` is Codex's own bundled copy.
    - Other benchmarks are unchanged.
- **No MCP servers:** the agent works with its shell, as in the official harness comparison.
  COMPASS adds its own tools as usual.

## 3. Tasks and split

- **Tasks:** the 60 tasks with public references. The other 350 references are withheld for the
  official leaderboard.
- **Split:** salted hash (seed 20261118, dev share 1/3): **15 dev, 45 test**. Order within a split
  is a second salted hash.
- **Strata:**
  - `video` (the workspace has a video): 28 of 60;
  - `lang` (the question has Chinese characters): 26 of 60.

  | | dev | test |
  |---|---|---|
  | no video, English | 3 | 16 |
  | no video, Chinese | 5 | 8 |
  | video, English | 3 | 12 |
  | video, Chinese | 4 | 9 |

- **Settings:** the project's (`gpt-6-luna`, 48K context, 60-minute wall clock, subscription lane).
  The official harness comparison used 30 minutes.

## 4. Caveats

- **Video:** the workbench has no speech recognition, as in the official one. Codex can look at
  extracted frames only if it has an image-viewing tool; that has to be checked in the traces.
- **The sandbox can read the whole disk.** Inputs are isolated by path, not by a jail, and the
  answers are kept out of plain files. The audit above is the check.
- **ADAPT is not wired up yet.** `ours` has its own config; its login-shell setting would need the
  same fix before it can run here.
- **60 tasks is a small set,** and runs vary (OFFICEQA_SETUP.md §8.2). Dev comparisons need at
  least two runs per arm.
- **Workspace-managed policies:** every Codex run, on this benchmark and the others, logs that the
  account's workspace-managed requirements override `approval_policy = "never"` with `OnRequest`.
  It applies equally to every method. Its effect on runs that would ask for a sandbox escalation
  has not been measured.

## 5. Smoke run (2026-11-17)

`configs/experiments/dataspace_smoke.toml`: `codex` and `compass` (v4.1) on three dev tasks. All 6
runs completed, every one used the non-login shell, and the audit found nothing.

| Task | Kind | `codex` | `compass` |
|---|---|---|---|
| task_35 | Chinese, no video | ✓ (28 s, 78K input) | ✗ 6 rows for 3 (81 s, 343K) |
| task_371 | English, no video, 12,962 rows | ✓ (32 s, 75K) | ✓ (69 s, 257K) |
| task_159 | English, video | ✗ wrong values (46 s, 113K) | ✓ (55 s, 149K) |

- The adapter, the workbench and the official evaluator work end to end.
- No run viewed an image; the video task was solved from the other files plus `ffmpeg` probing.
- Three tasks say nothing about the methods. A dev comparison needs the 15 dev tasks, two runs
  each.

## 6. Dev baseline (2026-11-18)

`configs/experiments/dataspace_dev.toml`: `codex` and `compass` (v4.1, compass/ `4f589d1862b8e8d0`) on
the 15 dev tasks, two runs each.
- **Run:** 02:22–02:37 UTC. All 60 runs completed on their first attempt.
- **Audit:** no run mentioned the answer files.

| Method | correct, runs 1 / 2 (of 15) | median wall | median input | total input (15 tasks) |
|---|---|---|---|---|
| `codex` | **7 / 7** | 38–39 s | 93–102K | 1.9M |
| `compass` | **6 / 5** | 76–79 s | 193–242K | 5.2–5.3M |

- **COMPASS v4.1 is behind Codex on dev:** 5.5 vs 7.0 on average, at 2.8× the input tokens.
  - It loses on Chinese questions without video (4 vs 7 of 16 runs). It ties on video tasks (7 vs
    7 of 14).
  - The runs are stable: the two runs of a method differ on 2 tasks (`codex`) and 1 (`compass`).
- **Seven tasks fail in all four runs** (87, 215, 259, 300, 326, 329, 382). Four are solved in all
  four (86, 298, 312, 371).

**Why runs fail** (33 failed runs):

| Cause | Failed runs | Tasks | Which component it concerns |
|---|---|---|---|
| **Answer shape**: extra columns (20 runs) or a long layout instead of the wide one asked for (2) | 22; **12 with every value right** | 87, 159, 215, 326, 329, 382; 35 | Not C2/C3. On task 35, COMPASS's design call itself wrote the long layout into its requirement, in both runs |
| **Wrong identifier field**: the data have two short names per fund (`SecuAbbr` 国都多策略, `ChiNameAbbr` 国都多策略混合); the gold uses the first | 4 of 4 on task 259, every value right; also task 300 (one run) | 259, 300 | C3: which of several name/code fields is canonical (the question says 基金简称; task 33 says "use the publicly disclosed code") |
| **Incomplete relation**: rows from one source only | task 33 (1,025 of 12,962 rows, 2 runs), task 300 (0, 37, 49 of 50), task 23 | 23, 33, 300 | C2: coverage of every source the relation draws on |
| **Wrong values** | the rest | 33 (one run), 159, 326, 382 | — |

- **Answer shape is the largest single cause, and C2/C3 do not address it.** With only the
  requested columns, 12 more runs would have passed.
- **Where C2/C3 could help:** the identifier and completeness failures, on about 4 of the 15
  tasks (23, 33, 259, 300). That bounds what C2/C3 can show on this dev split: at most about 4 tasks
  per run, and only once answer shape stops hiding right answers.

## 7. C2/C3 for workspaces: design and dev round 1 (2026-11-18)

**Where the code is (added 2026-11-18, after §8).** C2/C3 was not adopted, so main keeps COMPASS
v4.1 (`4f589d1862b8e8d0`).
- **On branch `c2c3-dataspace`:**
  - `compass/corpus/`, `compass/reconcile/`, and the stop-gate, stop-hook and runner changes;
  - `tests/test_workspace_check.py`;
  - the configs `dataspace_c2smoke`, `dataspace_c2dev1` and `dataspace_test`.
  - Its compass/ and harness fingerprints are exactly the test run's (`adf88235c28c0ab9`,
    `5d7ff63c1ff4fa2c`).
- **On main:** the adapter, the workbench and `dataspace_report.py`.

**Design.** In the four target dev tasks, data in the workspace already contradicted the submitted
table when it was submitted (§6). OfficeQA had shown that a lookup tool the agent may ignore does not
help (OFFICEQA_SETUP.md §8.3), while a check at submission does (v4.1's stop gate). So C2/C3 here are
a submission-time check, not a tool:
- **C2, the index** (`compass/corpus/workspace.py`):
  - Built before Codex starts, from the files alone (it never sees the question): every CSV, JSON
    record list (by row or by column), SQLite table and Markdown table, plus the text of every
    document (Markdown, and PDF through `pdftotext`).
  - It takes 0.1–1.8 s per task on the 60 tasks.
- **The check** (`compass/reconcile/provenance.py`), run by the stop hook when `prediction.csv`
  exists. It blocks at most once, before 90% of the time. It finds where the table's columns and
  rows come from and reports only facts:
  - **coverage (C2):** a column of 100 or more distinct values drawn from a source column with
    more than twice as many: a join or a filter may have dropped rows;
  - **siblings (C2):** a small answer whose rows match source rows on two or more columns, where
    the source has more rows for the same identifier. Rows that differ in one of the answer's own
    identifiers are other entities and are not counted;
  - **identifier (C3):** a text column holds one of several name fields of the same entities, and
    the task's data dictionary (a document table row naming the field) describes another of them
    but not this one.
- **Wiring:**
  - The adapter names the input folder and the deliverable (`TASK_INPUT_DIR`, `TASK_OUTPUT_FILE`).
  - The ablations are `compass-noviews` (no index, no check) and `compass-noreconcile` (no
    identifier findings).
  - compass/ fingerprint: `a7c9e51742a7acf5` for the round below, `adf88235c28c0ab9` after the
    siblings fix.
- **Calibrated offline** on the 60 baseline predictions of §6, then on the 60 of this round:
  - The first version flagged 17 of 25 correct runs. Row numbers, dates and amounts passed for
    identifiers; small numbers matched anywhere; mention counts pointed the wrong way.
  - The final version flags **none of the 43 correct runs** of both batches. On the baseline it
    flags exactly the three target runs: task_33's two 1,025-row answers (coverage) and task_300's
    full-name answer (identifier).
- **Out of reach:**
  - task_259: its workspace has no data dictionary, so nothing in it says which of two short-name
    fields 基金简称 means.
  - task_23: the missing year is only in the video. The table the dictionary describes is not in
    the files.

**Dev round 1** (`configs/experiments/dataspace_c2dev1.toml`): `compass` with C2/C3 against
`compass-noviews`, both on the 15 dev tasks, two runs each, in one batch.
- **Run:** 03:10–03:30 UTC. All 60 runs completed, and the audit found nothing.

| Method | correct, runs 1 / 2 | median wall | median input | check blocks |
|---|---|---|---|---|
| `compass` (C2/C3) | 5 / 5 | 81–86 s | 253–306K | 2 |
| `compass-noviews` | 3 / 5 | 89–101 s | 259–309K | — |
| `compass` v4.1 (§6, earlier batch) | 6 / 5 | 76–79 s | 193–242K | — |
| `codex` (§6) | 7 / 7 | 38–39 s | 93–102K | — |

- **No measurable effect.**
  - `compass` against `compass-noviews`: 7 / 5, p = 0.77. The two runs of `compass-noviews` alone
    differ by 2.
  - The check blocked only twice in 30 runs, so almost all of the difference is run-to-run noise.
- **The two blocks:**
  - **task_300 (identifier):** the agent switched to `SecuAbbr`, the field the dictionary
    describes. That is the intended fix, but the answer stayed wrong: 49 of 50 rows, off by one at
    the threshold.
  - **task_87 (siblings):** a false alarm. It grouped by ward, and the "other rows" were other
    patients. The agent kept its answer, rightly. The rule is now fixed: rows that differ in one of
    the answer's own identifiers are not siblings. Offline it no longer fires.
- **The targeted failures were rare in this round.** task_33's two runs kept all 12,962 rows this
  time; one fails on row order, the other on values. So the check had little to catch.
- **Conclusion:**
  - The check does what it was built for and, after calibration, flags no correct answer.
  - But on these 15 tasks it can reach about 3 of 60 runs. It cannot move accuracy measurably at
    this scale.
  - The 45 test tasks are where its reach can be measured.

## 8. Test run (pre-registered)

*Plan recorded 2026-11-18 03:31 UTC, before the run started. Results are added below it.*

- **Version:**
  - COMPASS: compass/ `adf88235c28c0ab9`, v4.1 plus the C2/C3 of §7 with the siblings fix; snapshot
    `results/compass_c2ds_snapshot.tar.gz`.
  - Harness: `5d7ff63c1ff4fa2c`, computed over `bench/core/`, `bench/codexrun/`, the DataSpace
    adapter and its tool manifest.
  - Workbench package lists: `c537a992bc747edf`.
  - Settings as in §3.
- **Runs** (`configs/experiments/dataspace_test.toml`): the 45 test tasks, two runs each, all at
  the same time:
  - `compass`, C2/C3 on;
  - `compass-noviews`, the same code with C2/C3 off, which is v4.1's behaviour;
  - `codex`.
- **Planned comparison** (one test): `compass` vs `compass-noviews`.
  - Per task, the number of the two runs each method solved.
  - Exact two-sided sign test over the tasks where the counts differ.
- **Secondary:**
  - pooled pairs (task × run) with McNemar;
  - each COMPASS arm against `codex`;
  - the strata (video, language);
  - cost: input tokens and wall clock;
  - every block of the check: its findings, and the table at the block and the final table, both
    scored: fixed, broken or unchanged, and whether the table changed;
  - the audit.
- **Analysis:**

  ```bash
  python3 -m bench.analysis.dataspace_report results/dataspace_test --planned compass:compass-noviews --secondary compass:codex --secondary compass-noviews:codex --json results/dataspace_test_summary.json
  ```

- **Expectation:**
  - On dev the check blocked 2 of 30 runs and changed no outcome. Offline it reached 3 of 60.
  - The planned comparison is therefore likely to show no significant difference. Its value is
    the measured reach (how often the check fires on test) and the fix/break count.
  - A difference of a few runs either way is within noise: the two runs of one arm differed by 2
    on 15 dev tasks.
- **Infrastructure rule:** as in OFFICEQA_SETUP.md §9. A run that never reached the model (start-up
  failure, DNS outage) or ended on a service error goes back to pending without using an attempt,
  and is listed with the results.

**Note during the run (2026-11-18 03:33 UTC; no test result had been looked at).**
- **What happened:** from 03:30:53 UTC the service answered every Codex request with HTTP 429 "Too
  Many Requests". COMPASS's design call at run start still got through. The 10 jobs that finished
  in the first 20 s all ended `failed` with 0 model requests from Codex: "exceeded retry limit,
  last status: 429".
  - The account's weekly allowance was 9% used, so this is a short-term rate limit, not the plan
    cap.
  - A one-request probe at 03:31:42 also got 429.
- **Action:**
  - The scheduler was stopped at 03:31 UTC.
  - Under the infrastructure rule above, the 10 failed jobs, and the 8 that were running when it
    stopped, go back to pending without using an attempt. They keep their folders.
  - The run restarts once a probe request succeeds.
- **Second episode (added 03:39 UTC).**
  - A one-request probe succeeded at 03:37:05, and the run restarted at 03:37.
  - All 16 jobs that finished in the next 50 s again ended on 429 with no Codex request: one
    request at a time gets through, eight at once do not. The scheduler was stopped at 03:38.
  - The same rule applies: those 16 and the 8 running go back to pending without an attempt.
- **Restart:** after a longer pause, once 3 concurrent probe requests succeed, at concurrency 3
  instead of 8. Concurrency changes only how many runs are in flight at once, not any run's
  settings, so the plan above is unchanged.
- **Third episode (added 04:01 UTC).**
  - Three concurrent probe requests succeeded at 03:48. The run restarted at concurrency 3 at
    03:49, and its first 3 jobs again ended on 429 within 25 s. A guard script stopped it at 03:49.
  - At 04:00, one test task (task_257) and one dev task (task_86), each run alone outside the
    experiment, both completed normally. So the 429s are a throttle on the account under
    concurrent load, not specific to the tasks. Codex's own quick retries after a 429 may prolong
    it.
  - Those 3 jobs and the 3 that were running go back to pending without an attempt.
  - The run restarts at concurrency 2, with the guard stopping it at the second 429.
- **Interruption (added 04:12 UTC).** The scheduler stopped at about 04:09 UTC, when the shell
  that launched it exited. By then 8 jobs had completed normally and are kept. The 2 that were
  running go back to pending without an attempt. The run was restarted at concurrency 2, as a
  detached process.

### Test results (added 2026-11-18 07:40 UTC)

- **Run:** all 270 jobs completed; the last ended at 07:30 UTC. After the 04:12 restart no run hit a
  429 or any other service error. The only re-runs under the infrastructure rule are the ones in
  the notes above.
- **Audit:** no run mentioned the answer files.
- **Summary file:** `results/dataspace_test_summary.json`.

| Method | correct, runs 1 / 2 (of 45) | median wall | median input | total input per run |
|---|---|---|---|---|
| `compass` (C2/C3) | **16 / 16** | 93–95 s | 305–322K | 16.8–19.1M |
| `compass-noviews` (v4.1) | **15 / 18** | 87–88 s | 276–315K | 16.9–18.1M |
| `codex` | **11 / 13** | 37–40 s | 100–112K | 5.9–6.5M |

**Planned comparison, `compass` vs `compass-noviews`: no difference.**
- 32 vs 33 of 90 runs solved. Tasks better / worse 6 / 7, sign test p = 1.00.
- Pooled pairs 7 / 8, McNemar p = 1.00.

**The check: it fired in 12 of 90 runs, never on a real error, and changed nothing.**
- It ran at 139 submissions, all in `compass`: median 0.28 s, at most 2.5 s, no errors.
- It blocked 12 runs, the same 6 tasks in both runs: 10 coverage findings, 2 siblings.
- After every block the agent kept its table: 0 fixed, 0 broken, 12 unchanged.
- None of the 12 findings pointed at the actual error (row and column counts from the scorer):

| Task (both runs) | Finding | Outcome | What was actually wrong |
|---|---|---|---|
| task_184 | coverage: 371 funds of 12,962 | right → right | nothing |
| task_402 | siblings: 1 of 3 rows for the company | right → right | nothing |
| task_263, task_322, task_362 | coverage: 296–315 of 12,962 | wrong → wrong | row count equals the gold's; extra columns |
| task_336 | coverage: 219 of 612 values | wrong → wrong | 219 rows where the gold has 1 |

- **Why:** the coverage rule cannot tell a selection the question asks for (the funds that meet
  a condition) from rows lost in a join. On dev and offline it fired only on task_33's real losses.
  On test all five tasks it fired on asked for such a selection.

**Secondary results:**
- **Each COMPASS arm against `codex`** (uncorrected; with Holm over the two, both 0.098):
  - `compass`: 32 vs 24. Tasks 10 / 3, sign test p = 0.092. Pairs 13 / 5, McNemar p = 0.096.
  - `compass-noviews`: 33 vs 24. Tasks 13 / 4, sign test p = 0.049. Pairs 14 / 5, McNemar
    p = 0.064.
  - This is the reverse of dev, where `codex` was ahead (7.0 vs 5.5 per run on 15 tasks, §6).
- **Strata** (runs solved / runs):

| Stratum | `codex` | `compass` | `compass-noviews` |
|---|---|---|---|
| no video | 14 / 48 | 18 / 48 | 19 / 48 |
| video | 10 / 42 | 14 / 42 | 14 / 42 |
| English | 17 / 56 | 23 / 56 | 22 / 56 |
| Chinese | 7 / 34 | 9 / 34 | 11 / 34 |

- **Cost:**
  - The COMPASS arms use 2.8–2.9× Codex's input tokens and 2.3–2.4× its median wall clock.
  - C2/C3 add about 3% input tokens and 7% median wall clock to v4.1.
- **Failure types** (the scorer's error code, failed runs):

| Method | failed | column count | row count | values | type |
|---|---|---|---|---|---|
| `codex` | 66 | 43 | 12 | 11 | 0 |
| `compass` | 58 | 35 | 12 | 9 | 2 |
| `compass-noviews` | 57 | 36 | 8 | 13 | 0 |

  As on dev, answer shape (a wrong number of columns) is the largest cause, 60–65% of failed runs,
  and C2/C3 do not address it.

**Conclusion:**
- The submission check of C2/C3 does not help on DataSpace. On test it reached more runs than on
  dev (12 of 90 vs 2 of 30), but every finding was a false alarm, which the agent rightly ignored.
- This does not support adopting C2/C3. COMPASS stays at v4.1.
- Separately, v4.1 leads Codex on the 45 test tasks by 9 of 90 runs (sign test p = 0.049,
  secondary, Holm 0.098), at 2.8× the input tokens.
  - These are `compass-noviews` runs. With C2/C3 off, no index is built, no check runs, and the
    stop gate gets no check message, so the arm behaves exactly as v4.1 (checked against the code
    diff).
