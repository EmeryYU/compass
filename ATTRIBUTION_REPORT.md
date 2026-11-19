# Attribution report: are COMPASS v4.1's gains from C1 or from C4?

2026-11-18. A reading of runs that already exist: the v4.1 test runs on LOCA (E2d), OfficeQA Pro,
CompLit and DataSpace, OfficeQA's E4 ablations, and LOCA's earlier E2 and E2c. No new runs. This
reading was not pre-registered. Only two comparisons in it were planned tests when they ran:
OfficeQA's E4 ablations and E2c's comparison with `compass-noautodesign`.

*Updated 2026-11-19 with E2e (E2_REPORT.md), a pre-registered LOCA ablation of v4.1 run to test
this reading. It changes the LOCA part (§3).*

**Short answer.**
- **On OfficeQA and CompLit,** the gains come from **C1's epistemic state**, and they reach the
  answer in two ways:
  - **Through the first answer.** The design call writes the requirements and coverage tables at
    run start, and the agent works to them.
  - **Through the stop gate.** It checks that state before the agent may stop.
- C4's own parts show no measurable effect on these benchmarks:
  - The time-based finalization (notices at 80% and 95%, the fallback answer at the deadline)
    never fired, because no run got near the time limit.
  - The never-withhold check is the only gate check that does not read C1's state. It fired
    13 times in 450 runs.
- So the contribution is best described as "C1's epistemic state, plus a check against it before
  stopping". The budget-aware part of C4 was not tested by these benchmarks.
- **On LOCA, neither component adds a measurable gain when the other is present** (E2e):
  - v4.1 solved 85/130, without C1 83, without C4 83 (Holm p = 1.00 for both).
  - Both ablations still lead E2d's `codex+anytime` by 8.5 points (different day). So on LOCA,
    either the base layer carries the gain or the two components can stand in for each other.
  - Without C1, a LOCA run uses about half the input tokens.

## 1. Which parts of C4 depend on C1

From the code (`compass/finalize/stop_gate.py`, `compass/finalize/policy.py`,
`compass/hooks/post_tool_use.py`):

| C4 part | When it fires | Reads C1's state? |
|---|---|---|
| Gate: **withhold** | the final message withholds the answer or asks the user | no |
| Gate: **settle** | required C1 cells are still UNEXPLORED or SEARCHED | yes, the cells |
| Gate: **commit** | the answer abstains, on a task where the design call allowed abstention | yes, the design's abstention flag |
| Gate: **verify** | the answer names a candidate, on such a task | yes, the design's abstention flag |
| Notice: **finalize, every required cell is terminal** | all required cells are settled | yes, the cells |
| Notice: **finalize, diminishing returns** | the coverage of required cells stops growing | yes, the coverage |
| Notices at 80% and 95% of the wall clock; fallback answer at the deadline | time | no |

## 2. What fired on the test runs

`python3 -m bench.analysis.gate_report results/e2d_loca_test:compass results/e2d_loca_fresh:compass
results/officeqa_test:compass results/complit_test:compass results/dataspace_test:compass-noviews`.
The summary, with the E4 arms, is in `results/gate_report_summary.json`.

| Benchmark (v4.1 runs) | runs | past 80% of wall clock | runs with a block | settle | commit | verify | withhold | notice: every cell terminal |
|---|---|---|---|---|---|---|---|---|
| LOCA, E2d | 130 | 0 | 32 | 29 | 0 | 0 | 5 | 122 |
| OfficeQA Pro test | 110 | 0 | 57 | 57 | 0 | 0 | 4 | 100 |
| CompLit test | 120 | 0 | 119 | 41 | 79 | 91 | 4 | 118 |
| DataSpace test | 90 | 0 | 58 | 58 | 0 | 0 | 0 | 79 |

- **No run reached 80% of its wall clock**, so the 80% and 95% notices and the deadline fallback
  never fired. The one diminishing-returns notice was in a CompLit run.
- **Of 368 gate blocks, 355 read C1's state.** The other 13 were withhold blocks.
- The every-cell-terminal notice fired in 88–98% of runs. No ablation separates its effect.
- DataSpace's runs are `compass-noviews`, which behaves exactly as v4.1 (DATASPACE_SETUP.md §8).

## 3. Evidence per benchmark

**LOCA: the earlier versions pointed to C1's design call, but the direct test of v4.1 does not
confirm it.** The first three items are from before E2e. v4.1 on LOCA was expected to behave like
v3, since v4's changes target final-answer tasks.
- **E2** (P3 version, 78 test environments): it had C4's gate, but no design call, and the agent
  never used C1's cells. It solved 49, the same as `codex+anytime` (49) and 3 more than the P2
  base (46).
- **E2c** (v3, 52 fresh environments):
  - v3 solved 39, and v3 without the design call (`compass-noautodesign`) 34. That is +9.6
    (10 / 5), a planned comparison with p = 0.30.
  - Without the design call, COMPASS again ties `codex+anytime` (34 vs 32; 9 / 7).
- **E2d** (v4.1, 130 environments):
  - 29 settle blocks and 5 withhold blocks; 20 of the 32 blocked runs ended solved.
  - E2d has no ablation, and LOCA's score is the environment's final state, so the answer at a
    block cannot be scored.
- **E2e** (v4.1, the same 130 environments, one day, pre-registered; E2_REPORT.md):

  | Arm | solved | vs `compass` (wins / losses) | median input tokens |
  |---|---|---|---|
  | `compass` | 85 | — | 851K |
  | `compass-noepistemic` (C1 off; only the gate's withhold check can fire) | 83 | 15 / 13, p = 0.85 | 432K |
  | `compass-nobudget` (C4 off) | 83 | 13 / 11, p = 0.84 | 643K |

  - Holm p = 1.00 for both. The plan expected about −10 points without C1. The drop was 1.5.
  - Today's `compass` repeats E2d's 87 (12 / 14), so v4.1 is stable on LOCA.
  - Without C4, 25 of 130 runs ended on a withheld answer, against 2 with it. On LOCA the score
    is the environment's state, so that does not change the solved count.
  - So the E2c result (v3 without the design call, −9.6) does not carry over to v4.1.

**OfficeQA Pro: both are needed, the design call and the gate that checks it** (E4, v4.1,
OFFICEQA_SETUP.md §7).

| Arm (one run each) | design | gate | solved |
|---|---|---|---|
| `compass` (seed 2) | yes | all checks | 38 (seed 1: 41) |
| `compass-nostopgate` | yes | none | 33 |
| `compass-noautodesign` | no | withhold only (no cells, so no settle check and no cell notice) | 32 |
| `codex` | — | — | 32 |

- Full against each ablation: 9 / 4 (p = 0.27) and 12 / 6 (p = 0.24). Holm p = 0.48 for both.
- **The gate's direct effect:** the answer at the first block was compared with the final one.
  Across seeds 1 and 2, settle blocks fixed 12 answers and broke none.
- **The withhold check alone does nothing measurable:** without the design call it blocked 10
  runs and fixed 1.

**CompLit: about half of the 13-item lead over `codex` comes from the gate's re-checks**
(COMPLIT_SETUP.md §8).
- COMPASS 75/120 vs `codex` 62/120.
- **Re-checks:** the first answer each run tried to stop with was scored against the final one.
  - Standard: 3 fixed, 4 broken. Unmet: 12 fixed, 4 broken.
  - Net +7.
  - Almost all of those blocks were commit, verify and settle checks. All three read C1's state.
- **The other ~6 items were already in the first answers.**
  - On unmet items, COMPASS read the near-miss paper in 51 of 60 items and abstained in 31. `codex`
    read it in 34 and abstained in 2.
  - CompLit has no ablation, so this part cannot be split between the design call and the base
    layer.
- This is an approximation: a run without the gate is not certain to stop at its first answer.

**DataSpace: not separable.**
- v4.1 solved 33/90 against `codex`'s 24/90 (sign test p = 0.049, secondary; DATASPACE_SETUP.md §8).
- 58 of 90 runs had a settle block. The table at a settle block is not saved, so its effect cannot
  be scored. There is no ablation.

## 4. Caveats

- **No single ablation is significant.** OfficeQA ran each arm once, and two runs of full COMPASS
  differ by 3 questions (41 vs 38), about the size of each effect. LOCA's design-call ablation
  (p = 0.30) is v3 on 52 environments, and E2e's v4.1 ablations are null (Holm p = 1.00).
- **The two OfficeQA ablations are not orthogonal.** Removing the design call also removes the
  settle check and the every-cell-terminal notice. There is no arm with neither the design call
  nor the gate, on OfficeQA or on LOCA, so E2e cannot tell whether the base layer carries LOCA's
  gain or whether the two components stand in for each other.
- **The fix/break counts are approximate** (CompLit, OfficeQA): they assume a run without the gate
  would have stopped at its first answer.
- **C4's time-based part was not tested.** These benchmarks rarely press on the time limit: median
  wall clock was 2–9% of the hour. This finding says nothing about C4 on tasks where time binds
  (WANDR, WebChoreArena).
