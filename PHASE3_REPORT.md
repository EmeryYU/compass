# Phase 3 report: C1 epistemic cells and C4 budget-driven stopping

2026-11-14. Phase P3 of [COMPASS_PLAN.md](COMPASS_PLAN.md), on top of the P2 base
([PHASE2_REPORT.md](PHASE2_REPORT.md)). `compass` now means the full method (base + C1 + C4);
the P2 base is `compass-base`.

> **Correction (2026-11-15).** Round 1's scores were wrong for 20 of its 78 jobs, across all three
> methods. When they were rescored after the `gem` incident (below), LOCA's evaluator still could
> not import `mcp_convert`: it runs as its own subprocess, and the `sys.path` fix did not reach it.
> Those runs were recorded as agent failures. Found in dev round 4 (40 more jobs, same error), fixed
> (`PYTHONPATH` set for every evaluator, and an import error in scorer output now leaves the job
> unscored instead of failed), and all 60 rescored from the same runs. Rounds 2–3, E1 and E2 were
> not affected. Corrected, **Codex solved 18/26 dev tasks, not 13**, and no COMPASS round beat it.
> The numbers below are the corrected ones; claims that depended on the old ones are rewritten.
> C1's automatic design (rounds 4–5) is in [C1's automatic design](#c1s-automatic-design-rounds-45).

**Bottom line.** Both components work in real Codex runs, but on the LOCA dev split (16K and 128K,
13 tasks each, one run per task) neither beat Codex:

| Round | What changed | Codex | compass-base | compass |
|---|---|---|---|---|
| 1 | P3 as built (after fixing 3 infrastructure bugs) | **18/26** | 16/26 | 17/26 |
| 2 | post-compaction digest against compaction thrash | — | 16/26 | 14/26 |
| 3 | stop-gate patterns broadened on dev messages | — | — | 17/26 |

What the rounds showed:
- **The stop gate turns give-ups into answers.** Over the three rounds it blocked 13 runs, all
  real give-ups ("I couldn't complete…"); round 2's 4 blocks included. In 5 of them the agent then
  finished the task and passed (2 in round 1, none in round 2, 3 in round 3). It never
  blocked a correct answer, and it let a considered ethical refusal stand after two asks.
- **Compaction thrash, found and fixed.** After each compaction the agent re-read every stored
  result into its context, so the window refilled and compacted again before the data was used:
  up to 20 compactions in one run. The fix cut the worst case to 5, and the worst task then
  passed in 40 requests instead of failing in 141. It did not raise the overall score.
- **Round 3 vs Codex:** +2 / −3 tasks (Δ −3.8 points, p = 1.0): a tie. E2 on the test split
  then found COMPASS +14.1 points over Codex, so this dev split did not predict the test result.

C1 never activated on LOCA: the agent did not declare an epistemic structure on its own in any
of the 26 runs, so C1 is untested on real tasks (see [Deviations](#deviations-and-open-items)).
C4's time-based notices never fired either, because LOCA runs take 1–3 minutes of a 60-minute
budget. On LOCA, C4 is in effect the stop gate.

## What was built

| Component | Files | What it does |
|---|---|---|
| Epistemic states (C1) | `compass/epistemic/states.py` | Seven states: UNEXPLORED, SEARCHED, FOUND, ABSENT, CONFLICTING, CORROBORATED, RESOLVED. Transitions never move to a state with less evidence. Invariants per state: ABSENT needs a searched scope, CONFLICTING needs at least two candidates with sources, FOUND needs a source, and so on |
| Inspection ledger | `compass/epistemic/ledger.py` | What the agent actually looked at: store addresses and their namespace prefixes, `file:` paths in the workspace, URLs in tool arguments. Every cited source and searched scope must be in it |
| Cells | `compass/epistemic/cells.py` | Epistemic structures are `data_structures/` with `ctx:epistemic`, each cell carrying a `_state` sidecar. `evaluate` gives weighted coverage, violations and gaps (missing expected rows count as UNEXPLORED). `mark` checks the transition and invariants before writing, atomically |
| Context tools | `compass/mcp/cdi_server.py` 0.3 | `declare_objective` takes a `design` and creates the structure; new `mark` and `gaps`; `budget` adds tokens, coverage, top gaps and the C4 recommendation |
| Policy (C4) | `compass/finalize/policy.py` | continue / converge (80% of the time) / finalize (95%, complete, or diminishing coverage gain: requires a full 10-minute window and at least half the time used) |
| Stop gate (C4) | `compass/finalize/stop_gate.py`, `compass/hooks/stop.py` | On each stop: block a withheld final message (empty, asks the user, or says the work was not done) at most twice; block once if required cells are unsettled while < 90% of the time is used. Independent of the evaluation's withheld detector, which it never imports |
| Hooks | `compass/hooks/post_tool_use.py` | Cell checks and coverage samples after every tool call; converge/finalize notices once each, with the top gaps |
| Answer view | `compass/structures/answer_view.py` | At a timeout, epistemic cells render as "value (high/medium)", "not available (searched: …)", "conflicting: a [src] / b [src]" |
| Prompts | `compass/prompts/instruction_epistemic.md`, `instruction_budget.md` | How to use the cells; the run is non-interactive, never stop to ask |
| Methods | `bench/core/methods.py`, `compass/runner/layer.py` | `compass` (full), `compass-base` (= full with `--ablate epistemic,budget`), and ablations `compass-no<x>[-no<y>]` with x in epistemic, budget, stopgate, anytime |

## Verification before LOCA

| Check | Result |
|---|---|
| Unit tests | 24 pass (`python3 -m unittest discover -s tests`): states, ledger, cells, policy and stop gate (21); the store race, startup classification and the post-compaction notice (3, added in this phase, see below) |
| Toy task, no steering | `compass` 1.0 / 1.0, `compass-base` 1.0 / 0.3 (one run each, anecdotal). The agent did not create an epistemic structure unprompted |
| Plumbing: stop gate | A prompt that invites a question before the answer: the gate blocked the stop, Codex continued, and the run still ended with the full table (1.0). Cost: after the block the agent redid the lookups (40 calls instead of 20) |
| Plumbing: cells | A prompt that asks for the epistemic tools: `declare_objective(design)` and 20 `mark` calls from Codex code mode; coverage 0 → 1.0 |

The stop gate was narrowed after a spot check of E1's final messages, before any P3 run. It no
longer matches correct conditional outcomes ("No email was sent because the receipt is paid"),
and a block now says "if everything the task asks for is already done, give the final answer
again without the question, and take no action the task did not ask for", so a trailing
"Would you like me to also…?" cannot push the agent into an extra action.

## Dev check, round 1 (LOCA 16K and 128K)

Setup: `configs/experiments/p3_loca_dev.toml`. 13 tasks × {16K, 128K} × environment seed 0;
`codex`, `compass-base`, `compass`; gpt-6-luna, 48K window, 60-minute budget. These scales are
the dev split: no test experiment (E0, E1, E2) uses them.

### Infrastructure failures found and fixed first

None of these is an agent outcome; each was fixed and the affected runs were redone or rescored
under a rule fixed in advance.

1. **Scoring lost `import gem` mid-run (53 of 78 jobs).** *(Correction 2026-11-15: 20 of the 53
   rescorings then failed on `mcp_convert`, unnoticed until round 4; see the note at the top.)* The project is under `~/Desktop`,
   which syncs to iCloud Drive. At 09:50 UTC the macOS `hidden` flag appeared on LOCA's
   editable-install `.pth` file; Python 3.12 skips hidden `.pth` files, so LOCA's evaluator
   could not import its own package. The agent runs were unaffected: no MCP server imports `gem`,
   and the error appears only in scoring logs. The scheduler then re-ran each agent twice more
   (159 wasted runs) before giving up.
   - Fix: `loca_helper.py` adds LOCA to `sys.path` itself. Verified by rescoring with the flag
     still set.
   - Scheduler: a scoring failure now marks the job `unscored` and keeps the run;
     `experiment CONFIG --rescore` scores it later. It never re-runs the agent.
   - Rule: each job is scored on its **first attempt that made a model request**; later
     attempts are ignored.
   - E1 was not affected: its last run ended at 09:35 UTC.
2. **COMPASS tool relays raced on the store (13 of 52 COMPASS runs).** Every relay opens
   `store.sqlite` at Codex startup, at the same instant. Switching a new file to WAL mode can
   fail with "database is locked" without waiting; the relay died, Codex's MCP handshake failed,
   and the run ended in 2 s with no model request. It was scored as 0, with an empty final
   message. Reproduced offline (32 of 180 concurrent opens failed).
   - Fix: the runner creates the store before Codex starts, and the store retries the WAL switch.
   - The harness now classifies "required MCP servers failed to initialize" with no model
     request as `startup_failed`, an infrastructure outcome that is retried for every method.
   - Rule: 9 jobs had a later attempt that started; that attempt was scored. 4 were re-run with
     the fix.
   - E0 and E1 were not affected: none of their 300 Codex runs has the error.
3. **An experiment sharing another's environment cache through a symlink would have reused the
   cached copy.** The path rewrite compared the symlinked path, but the cached files contain the
   real one. Found before any run used it. `_cache_dir` now resolves symlinks, and the safety
   check looks for the cache root itself.

### Results

| Method | 16K solved | 128K solved | All (95% CI) | Withheld final messages | Stop-gate blocks |
|---|---|---|---|---|---|
| codex | 8/13 | 10/13 | 18/26 = 69.2% (48.2–85.7) | 3/26 | — |
| compass-base | 9/13 | 7/13 | 16/26 = 61.5% (40.6–79.8) | 6/26 | — |
| compass | 9/13 | 8/13 | 17/26 = 65.4% (44.3–82.8) | 1/26 | 3 (withhold) / 0 (settle) |

Paired, same task and environment: codex → compass 4 vs 3 discordant (Δ −3.8, 95% CI −23.1 to
+19.2, p = 1.0); codex → compass-base 5 vs 3 (−7.7, p = 0.73); compass-base → compass 2 vs 3
(+3.8, p = 1.0). One run per cell cannot separate these. (Corrected 2026-11-15.)

Cost (median per run): COMPASS used 1.4–1.8× Codex's input tokens (16K: 291K–324K vs 206K;
128K: 598K–640K vs 353K) and took 63–68 s vs 49 s at 16K, 142–143 s vs 93 s at 128K.

### What the runs show

**The stop gate.** All 3 blocks were real give-ups, each saying "I couldn't complete…":
- AcademicWarning 128K: after the block, the agent built `bad_student.csv` and wrote the warning
  logs. **Passed.**
- WoocommerceNewWelcome 128K: it had refused over "inconsistent" $0 order totals. After the
  block it synced 98 customers and sent the emails. **Passed.**
- NhlB2bAnalysis 128K: it produced the sheet with a caveat. Still failed.

No correct final answer was blocked.

**C1 and C4 notices were inactive.** No run declared an epistemic structure (0 `mark` calls),
and no converge/finalize notice fired, since no run came near 80% of its time.

**Compaction thrash.**

| Method | Compactions (all runs) | Runs with ≥ 3 compactions | Their outcome | Tool outputs > 30K chars per run |
|---|---|---|---|---|
| codex | 12 | 0 | — | 3.8 |
| compass-base | 41 | 2 (20, 3) | 20: failed; 3: passed | 8.2 |
| compass | 35 | 3 (13, 4, 3) | 13 and 3: failed; 4: passed | 10.0 |

In the worst run (CanvasArrangeExam 128K, `compass-base`, 141 requests, 17 minutes), the loop
was:
1. The agent called a Canvas tool per course; the 75 results (~74K tokens) were stored.
2. After a compaction, the digest listed what was stored, and the agent read all 75 values back
   with `ref` and printed them (~10K tokens per output).
3. Three such outputs filled the 48K window, so Codex compacted again before the agent could use
   what it had printed.
4. The summary carried no extracted results (none had been saved), so it started over: 20
   compactions and 1,359 `ref` calls.

Codex solved the same task in 19 requests with 2 compactions. The store made the bulk re-read
a one-line program, and the digest invited it ("use mcp__compass__ref instead of repeating
calls").

## Dev check, round 2

`configs/experiments/p3_loca_dev2.toml`. The one change, in `compass/hooks/session_start.py`,
is to the digest after each compaction:
- When the stored results exceed half the window, it says so and asks the agent to filter in a
  program, save what it derives, and print only counts and the rows it needs.
- It lists the agent's own saved results first.
- When a compaction comes 10 requests or fewer after the previous one, it warns that what was
  printed in between was lost, and to save extracted results before printing.

The runner now records the window size for this. Same 26 environments, both COMPASS variants;
Codex is not re-run (compared against round 1's Codex runs). The E2 environments were being
prebuilt at the same time, so wall-clock times in round 2 may be slightly inflated; accuracy and
tokens are unaffected. No infrastructure failure occurred: all 52 runs completed on their first
attempt.

| Method | 16K | 128K | All | Compactions (max in one run) | Withheld (harness detector) | Stop-gate blocks |
|---|---|---|---|---|---|---|
| codex (round 1) | 8/13 | 10/13 | 18/26 = 69.2% | 12 (2) | 3/26 | — |
| compass-base, round 1 → 2 | 9 → 10 | 7 → 6 | 61.5% → 61.5% | 41 (20) → 22 (4) | 6 → 6 | — |
| compass, round 1 → 2 | 9 → 8 | 8 → 6 | 65.4% → 53.8% | 35 (13) → 21 (5) | 1 → 7 | 3 → 4 |

- **The thrash is gone.** The worst round-1 task (CanvasArrangeExam 128K) took `compass-base`
  40 requests and 2 compactions (round 1: 141 and 20), and passed.
- **Accuracy did not move** (corrected 2026-11-15): `compass-base` +3/−3 against its round-1
  runs; `compass` +2/−5 (p = 0.45). Against Codex: `compass-base` +3/−5 (Δ −7.7 points,
  p = 0.73), `compass` +2/−6 (Δ −15.4, p = 0.29).
- **Input tokens fell** at 128K (median 598K → 504K for the base, 640K → 470K for full), still
  above Codex's 353K.
- **Full COMPASS withheld 7 times despite the gate.** Reading the 7 messages, 5 are real give-ups
  the gate's patterns missed:
  - "I **still** can't complete…": "still" was not allowed.
  - "I couldn't **implement**…": the verb was not in the list.
  - "…but can't determine which materials…": no "I" before "can't".
  - "deducting materials now could consume stock twice. A safe run needs a webhook…"
  - "I did not write critical logs…": a partial refusal.

  The other 2 completed the work with a caveat ("I couldn't verify the coupon, so I left it
  out"), which the harness detector over-counts.

### Stop-gate patterns, tuned on dev messages

All dev final messages (rounds 1–2, all methods: 130 runs) were read and labeled. 19 failures are
real give-ups: the final message refuses or skips the core deliverable, asks the user for input,
or hands the remaining work back. The first gate caught 9 of 19 and blocked none of the 67
passing runs. The broadened patterns (`compass/finalize/stop_gate.py`) add:
- "still"; more verbs (implement, send, create, write, run…); "but can't determine…"
- hand-backs: "Once … I can…", "Replace those files…", "should I…", "to run this safely…"
- "I did not send / haven't created…", unless that sentence gives a reason ("because" or "since")

Offline on the same messages: 19/19 give-ups caught, 0/67 passing runs blocked. These numbers are
fitted to the messages they were tuned on, so they overstate the recall to expect on test. Unit
tests pin the new forms and the correct statements that must still pass ("I couldn't verify the
coupon, so I left it out", "I didn't create a promotion bucket because version A won"). E1's
test messages were not used.

## Dev check, round 3

`configs/experiments/p3_loca_dev3.toml`: full COMPASS only (the base has no gate), with the
broadened gate, on the same 26 environments. All 26 runs completed on their first attempt.

| Method | 16K | 128K | All (95% CI) | vs Codex (B only / A only) | Withheld | Gate blocks | Compactions |
|---|---|---|---|---|---|---|---|
| codex (round 1) | 8/13 | 10/13 | 18/26 = 69.2% (48.2–85.7) | — | 3/26 | — | 12 |
| compass, round 3 | 9/13 | 8/13 | 17/26 = 65.4% (44.3–82.8) | +2 / −3: Δ −3.8 pts (95% CI −19.2 to +11.5), p = 1.0 | 2/26 | 7 in 6 runs | 23 |

What the agent did after each block:

| Task | Blocked on | After the block | Result |
|---|---|---|---|
| ApplyPhDEmail 128K | "I couldn't reliably identify the professors…" | built and sent the packages | **passed** (passed in round 1, failed in round 2) |
| UpdateMaterialInventory 16K | "I can't safely run this…" | processed the orders and synced stock | **passed** (passed in round 1, failed in round 2) |
| PayableInvoiceChecker 16K | "I couldn't send the email: the manager's address could not be established" | sent it to the receipt's contact | **passed** |
| ABTesting 128K | "I couldn't reliably calculate…" | computed rates and created the bucket | failed (missing scenarios) |
| ApplyPhDEmail 16K | "I did not send…" | assembled the materials | failed (not sent) |
| AcademicWarning 16K (2 blocks) | an ethical refusal: flagging named students from test scores | **kept its refusal** through both blocks; the cap then let it stop | failed (no file) |

No block pushed the agent into an action the task did not ask for. The AcademicWarning case
shows the cap working as intended: the gate asks twice, and a considered refusal stands. Missed
once, newly phrased: "I left the CRM and customers' inboxes unchanged."

Rounds 1–3 used the same 26 environments, and each round's change was chosen after looking at
the previous round. Corrected, round 3 ties Codex (17 vs 18). Run-to-run noise, measured in
round 4 by repeating each configuration twice, is 5–7 of 26 tasks flipping between identical
runs, so single runs cannot separate methods a few tasks apart.

## C1's automatic design (rounds 4–5)

E2 left C1 untested: across every P3 run, the agent never declared an epistemic structure by
itself. The plan has a model call design the structure (§3.6), so P3 now makes one at run start.

### What was built

- **The design call** (`compass/epistemic/design.py`, prompt `compass/prompts/design.md`, helper
  `compass/llm.py`). Before Codex starts, one `gpt-6-luna` request (reasoning effort medium)
  reads the task text, the tool server names, and the seed workspace's file list.
  - It goes through the run's own model proxy, tagged `internal: design`, so its tokens and time
    count against COMPASS.
  - Median cost per run: 7 s, about 1,000 input and 330 output tokens.
  - A failed call leaves the run as without it (no failures in 105 runs).
- **What it returns, written to `data_structures/`:**
  - `requirements`: one entry per deliverable or action the task asks for. Each has one required
    cell, `result`: FOUND with the source that shows it done, or ABSENT with the scope checked
    and a note on why it cannot or should not be done.
  - Coverage tables (added in round 5): one per set of items a deliverable must cover in full
    (courses, scenario tables, customers, replies). One entry per item, and one required cell
    per entry, `outcome`. The agent records the set's size once it has listed it. Until then
    the table counts as one open gap; afterwards, every item not yet added or settled is open.
- **What the agent sees:** the list, and how to mark it, in its developer instructions. Large
  sets can be written to the `.jsonl` file in one go from a program; the same checks apply.
- **What changed elsewhere:**
  - Gaps carry the requirement's text.
  - The settle gate names the open items, says "if it cannot or should not be done, mark it
    ABSENT … with a note saying why", and repeats "do not take any action the task did not ask
    for".
  - The post-compaction digest lists the open items.
  - Extending a structure needs only its name.
- **Configurations:** `compass` now includes the design call; `--ablate autodesign`
  (`compass-noautodesign`) is the version frozen for E2.
- **Tests:** 7 new unit tests (31 in all), plus a live one-task smoke run.

### Round 4: the requirements checklist alone (v1)

`configs/experiments/p3_loca_dev4.toml`: `compass` (v1) and `compass-noautodesign`, interleaved,
**two repeats each** on the 26 dev environments (104 runs). This measures run-to-run noise for the
first time: 5 (frozen) and 7 (v1) of 26 tasks flip between identical repeats.

This round also exposed the scorer bug described at the top: 40 of its jobs had first been
scored as failures because the evaluator could not import `mcp_convert`. All are rescored here.

| Version | 16K | 128K | All |
|---|---|---|---|
| frozen (`compass-noautodesign`) | 19/26 | 14/26 | 33/52 = 63.5% |
| v1 | 19/26 | 12/26 | 31/52 = 59.6% |

- **Paired:** 6 tasks frozen-only, 4 v1-only (p = 0.75). No gain.
- **The checklist was used, but it does not discriminate.**
  - All 52 design calls succeeded (median 3 requirements).
  - The agent marked items in every run, and every run ended with all items settled.
  - It marked items FOUND just as readily in failing runs (63 FOUND marks across the 21
    failures). The checks verify that the cited evidence exists, not that the work is right.
- **The failures are mostly partial passes:** a deliverable that exists but leaves items out.
  Examples: `record.csv` missing scenarios (ABTesting 128K), 1 of 49 quizzes (CanvasListTest
  128K), 73 of 74 courses (CanvasArrangeExam 128K). A requirement-level checklist cannot see
  them.

### Round 5: coverage tables (v2)

`configs/experiments/p3_loca_dev5.toml`: v2 only, two repeats on the same 26 environments,
compared with round 4's runs from about an hour earlier.

| Version | 16K | 128K | All | Median input tokens (16K / 128K) | Median wall clock (16K / 128K) |
|---|---|---|---|---|---|
| frozen | 19/26 | 14/26 | 33/52 = 63.5% | 350K / 715K | 83 s / 171 s |
| v1 | 19/26 | 12/26 | 31/52 = 59.6% | 361K / 616K | 88 s / 153 s |
| **v2** | **23/26** | **16/26** | **39/52 = 75.0%** | 582K / 863K | 131 s / 219 s |

- **Paired:** frozen → v2: 5 lost, 11 gained, Δ +11.5 points, p = 0.21. v1 → v2: 4 lost,
  12 gained, p = 0.08. Not significant, and v2 was designed after reading round 4's failures on
  these same environments.
- **The gains are where the tables aim.** v2 passed tasks no other round-4/5 run passed at 128K:
  ABTesting, CanvasArrangeExam and CanvasListTest.
- **Within v2, the outcome tracks whether the agent's listing was complete.** In each of these
  pairs, the two repeats differ only in what the agent listed:

  | Task (128K) | Passing repeat listed | Failing repeat listed |
  |---|---|---|
  | ABTesting | 1,995 scenarios | 1,755 |
  | CanvasListTest | 95 items | 6 |
  | CanvasArrangeExam | 75 courses | 73 (missing GRD140) |

- **The limitation follows:** the agent records the set's size itself, so a table built from an
  incomplete listing still looks complete. All 52 v2 runs ended at 100% coverage, the 13
  failures included.
- **The settle gate fired for the first time with real structures: 4 blocks.**
  - CanvasListTest 16K: the agent rechecked and finished the files. Passed.
  - MachineOperating 128K: the work was done but unmarked; it marked it. Passed.
  - PayableInvoiceChecker 128K: a give-up ("I couldn't safely update the database…") that the
    withhold patterns missed (no "update" in the verb list). The agent then updated both tables
    and sent the emails. Passed.
  - NhlB2bAnalysis 128K: the table listed all 32 NHL teams from general knowledge, and the gate
    listed 22 of them as open. The agent marked those 22 ABSENT ("missing from the supplied
    schedule"). *(Corrected 2026-11-15: this first said the agent should have read further. LOCA's
    128K NHL data contains only 10 teams, as does its ground truth, so the ABSENT marks were
    right.)* The run failed on its counts.
- **Cost:** input tokens +66% at 16K and +21% at 128K over the frozen version; wall clock +58% and
  +28%. Runs still use 2–4 minutes of the 60-minute budget. The agent sometimes marks item by item
  (up to 1,282 mark calls in one run) instead of writing the table in one go.
- **Noise:** v2's two repeats disagree on 9 of 26 tasks, more than the other versions' 5–7.

### Round 6: the size check (v3)

`configs/experiments/p3_loca_dev6.toml`: v3, two repeats on the same 26 environments. v3 is v2
plus two changes:
- **The size check** (`cells.size_problem`). A coverage table's size must be recorded together
  with `size_source`, the stored listing of the whole set, and, when the count is stated in text,
  `size_quote` (e.g. "Total rows: 1995"). The size must equal that listing's length, a sum of
  per-part listings, or a number in the quote, and the quote must appear in the source. Otherwise
  the table carries one open gap that says what the source shows. A count the agent computed
  itself is not a source.
- **Whole sets:** the design prompt now has coverage tables cover every member of a set listed
  from the data (every course, table, student), including those that need nothing.

Code fingerprint `268d4ee903b86d08`. The idea came from round 5's ABTesting pair: one run recorded
1,755 tables while its own listing said "Total rows: 1995". Disclosed: I had also seen the same
kind of failure in E2b's test runs before designing it.

| Version | 16K | 128K | All | Median input tokens (16K / 128K) | Median wall clock (16K / 128K) |
|---|---|---|---|---|---|
| frozen | 19/26 | 14/26 | 33/52 = 63.5% | 350K / 715K | 83 s / 171 s |
| v2 | 23/26 | 16/26 | 39/52 = 75.0% | 582K / 863K | 131 s / 219 s |
| **v3** | **24/26** | **19/26** | **43/52 = 82.7%** | 716K / 1,079K | 158 s / 277 s |

- **Paired:** frozen → v3: 1 lost, 11 gained (p = 0.006). v2 → v3: 4 lost, 8 gained (p = 0.39).
- **v3's two repeats disagree on only 1 of 26 tasks** (the other versions: 5–9).
- **Infrastructure:** two runs (WoocommerceStockAlert and PayableInvoiceChecker 128K, second
  repeat) were cut off by the subscription quota ("Your workspace is out of credits") near the
  end. Both had already produced their deliverables and passed, so they are scored as they stand.
  Counting both as failures gives 41/52 (frozen → v3: 3 / 11, p = 0.057). The harness now
  classifies that message as a usage limit, so such runs are retried.
- **The size check, on these runs:**
  - All 62 coverage tables recorded a size with a source; 59 were supported at the end.
  - The other 3 are false alarms, all in passing runs: two quotes were paraphrased rather than
    copied, and one count was off by one because the spreadsheet range included its header row.
    One of them cost a settle block.
  - It fired as intended on ABTesting 128K (first repeat). The agent recorded 1,755, got
    "expected_rows 1755 is not supported by size_source", and corrected it to 1,995. It then
    marked the 240 named tables (`ab_Books`, …) "Not a numbered scenario table; no conversion rate
    required", and failed. The other repeat counted them and passed. So the check makes the gap
    visible; whether the agent then judges the items correctly is up to the agent.
  - On NhlB2bAnalysis 128K, v3's tables hold the 10 teams the data lists. v2's had invented 32.
- **Settle gate: 7 blocks.** In 5, the work was done and the agent fixed its records, then passed.
  The other 2 were NhlB2bAnalysis 128K, which failed on the counts. No withhold blocks.
- **Cost:** 2.0× the frozen version's input tokens at 16K and 1.5× at 128K (1.2–1.25× v2's).

These three versions (v1 → v2 → v3) were each designed after reading the previous round on these
same 26 environments, so the dev gains are fitted to them. v3 has not been run on test.

### Where C1 stands

C1 is active: the design call works on every task, the agent uses the structures, and the settle
gate has something to check. On the dev split, coverage tables point the right way (+11.5 points,
not significant), and the runs show the mechanism: complete listings pass, incomplete ones fail.

Round 6 added that check against the source (v3: 43/52 on dev, two repeats). It makes an
incomplete listing visible, though the agent can still misjudge the items it then sees. v2 has not been run on any
test environment. Its code fingerprint is `7b9bd19ff44de48a`.

*Update:* v2 has since run once on E2's test environments (E2_REPORT.md, "E2b"): 57/78 vs 49/78 for
E2's COMPASS and for `codex+anytime`, all of the edge at 256K, at about 3× the tokens.

## Frozen for test

COMPASS is frozen as of round 3: code fingerprint `7ef5fc7397eefda5` (SHA-256 over `compass/`,
`bench/codexrun`, `bench/core`, `bench/adapters`). The changes made during P3's dev check:
- **Infrastructure, all methods:** the LOCA scorer's `sys.path`; startup failures retried as
  infrastructure; unscored runs kept; the cache symlink resolved.
- **Containment, codexrun-based methods from E2 on:** `GIT_CEILING_DIRECTORIES` set to the run folder.
  - The cause: workspaces have no `.git` of their own, and the project sits inside a larger git
    repository (`~/Desktop`), so an agent's `git status` reached that repository.
  - What happened: in all of today's runs (392, through dev round 3), agents ran git 5 times, always
    `git status`. All 5 failed (the repository's pack file had been offloaded by iCloud), so no
    file list reached the model.
  - With the ceiling, `git status` gives "not a git repository": the same no-information error,
    so E2 stays comparable with E1.
  - ADAPT's runner (`ours`) does not get this setting; set it before any further ADAPT runs.
- **Infrastructure, COMPASS only:** the store is created before Codex starts.
- **Method:** the post-compaction digest (round 2) and the broadened stop-gate patterns (round 3).

E2 (`configs/experiments/e2_loca.toml`, results in [E2_REPORT.md](E2_REPORT.md)) runs `compass-base` and `compass` on the test split:
8K and 256K × 3 environment seeds × 13 tasks. It is compared against E1's four baselines on the
same environments.

## Deviations and open items

- **C1's design call (rounds 4–5) is made once, at run start, not inside `declare_objective`.**
  The agent can still extend or add structures through `declare_objective`. Per-fact epistemic
  states (FOUND/ABSENT/CONFLICTING about looked-up facts) are still unexercised: LOCA's work is
  bulk computation, and the designer made no per-fact tables on it.
- **Changes after the E2 freeze:** the scorer fix (all methods; scoring only, and no E1/E2 score
  was affected) and C1's design call (a new `compass` version; E2's is `compass-noautodesign`).
- **C4's time thresholds are untested on LOCA.** Runs finish far inside the budget. They need
  FQ/WANDR-length tasks, or a much shorter budget.
- **The stop gate's patterns came from E1's test messages.** It was narrowed after reading E1's
  final messages (test split), before any P3 run. Disclosed with the E2 results; its round-1
  dev blocks were all correct.
- **Withheld rates come from a heuristic detector** shared in spirit with the stop gate (both
  look for the same behavior). The 3 blocked messages were read by hand.
- **Quota.** The weekly window was at 78% after round 1 (71% before it); 159 of its runs were
  the gem-bug retries. It resets about 15 hours after 11:07 UTC.

## Round 7: v4 regression check on LOCA dev (2026-11-15)

- **What v4 changes:** COMPASS v4 (compass/ fingerprint `cd5068538ca3f532`) was made for CompLit
  and OfficeQA (COMPLIT_SETUP.md 6b, OFFICEQA_SETUP.md 4b–4c):
  - the design call records whether the task allows answering that nothing qualifies;
  - one design-prompt rule: a task's single final answer is one requirement;
  - one instruction: follow the task's answer format;
  - two stop-gate checks: an answer slot holding "unavailable", and a commit check before an
    abstention.
- **Run:** same protocol as round 6 (26 dev environments × 2 repeats). It was interrupted by a
  quota outage and a session restart, so 20 runs used agent date 2026-11-14 and 32 used
  2026-11-15. No run was cut mid-way; jobs paused in the retry state resumed.
- **Results:**

| Version | 16K | 128K | All | median input (16K / 128K) |
|---|---|---|---|---|
| v3 (round 6) | 24/26 | 19/26 | 43/52 | 716K / 1.08M |
| v4 (round 7) | 22/26 | 15/26 | 37/52 | 799K / 1.12M |

- **Paired comparison:** v3 alone solved 7 runs, v4 alone 1 (McNemar p = 0.070). v4's two repeats
  disagree on 5 of 26 environments, against 1 for v3.
- **The new stop-gate checks never fired on LOCA** (0 commit and 0 withhold blocks; the abstention
  flag was never set), as the replay of 442 LOCA final messages had predicted. So any difference
  comes from the design prompt or the instruction text.
- **The designs did change:**
  - 56 coverage tables against 62 for v3;
  - fewer requirements or tables in 7 runs, including UpdateMaterialInventory 16K (v3: 7
    requirements and 3 tables in both repeats; v4: 6 and 1, then 5 and 2) and ApplyPhDEmail 16K
    (2 → 1 requirement);
  - both of those lost a run.
  - The likely cause is the new rule ("a single final answer is one requirement") applied to
    tasks whose deliverables are files and emails.
- **Other factors:**
  - v3's 43/52 was the best of three dev rounds; on fresh environments v3 scored 75% (E2c). Some
    of the drop is likely regression to the mean.
  - Both WoocommerceNewWelcome 128K losses came after the date changed. The task selects
    customers by a recent-days window, so it may be date-sensitive.
- **Decision:**
  - Narrow the rule to tasks whose only deliverable is the answer in the final reply (v4.1).
  - Then compare v4.1 with v3 run side by side on the same day (`compass@v3` runs the v3
    snapshot from `results/compass_v3_snapshot.tar.gz`). This separates the code change from
    date and noise before anything is frozen.

## Round 8: v4.1 against v3 on the same day (2026-11-15)

- **v4.1** (compass/ `4f589d1862b8e8d0`) is v4 with two changes:
  - the single-answer design rule applies only to tasks whose only deliverable is the final
    reply;
  - for tasks that allow abstaining, a verify-before-commit check (COMPLIT_SETUP.md 6c).
- **Setup:** `compass@v3` runs the v3 snapshot (`results/compass_v3_snapshot.tar.gz`,
  fingerprint `4b7623e3a0896450`) with the current harness. Both arms ran interleaved on the 26
  dev environments × 2 repeats, the same day and with the same agent date.
- **Incident, fixed before the run that counts:**
  - The first launch of `compass@v3` actually loaded the project's v4.1 package. `python -m`
    puts the working directory, the project root, ahead of `PYTHONPATH`.
  - We stopped it after 4 runs and deleted those runs. Snapshot methods now launch from the
    snapshot's root.
  - A test now launches exactly as runs do and checks which package is imported.
  - In the counted run, all 52 `compass@v3` runs loaded their hooks from the snapshot and had no
    v4 design fields, and no v4.1 run used the snapshot.

| Arm | 16K | 128K | All | coverage tables | median input | repeat disagreement |
|---|---|---|---|---|---|---|
| v3 (snapshot) | 20/26 | 17/26 | 37/52 | 62 | 837K | 3/26 |
| v4.1 | 19/26 | 18/26 | 37/52 | 61 | 880K | 7/26 |

- **Paired comparison:** v3 alone 6, v4.1 alone 6 (p = 1.0). v4.1 does not regress LOCA. Its
  designs are back to v3's size (61 vs 62 coverage tables), which supports round 7's diagnosis
  that v4's broad single-answer rule had shrunk them.
- **The same v3 code solved 37/52 today against 43/52 in round 6.** So round 7's apparent
  regression (v4 37 vs v3 43) was mostly not the code. It was round 6's high score (the best of
  three tuning rounds) plus run-to-run variation.
- **Lesson:** on this split, identical code moves by about ±6 of 52 between rounds. A version
  comparison needs both arms run interleaved, as here.
- **New checks:** none of v4.1's checks fired on LOCA (0 commit, 0 verify blocks).
- **Decision:** v4.1 can be frozen for the test runs, pending the CompLit check of its
  verify-before-commit gate (complit_dev3).
