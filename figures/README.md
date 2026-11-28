# Figures and the cost table

Made by `python3 -m bench.analysis.figures` from the test runs in `results/`; it needs matplotlib.
Each figure is a PDF with embedded fonts, for the paper, and a PNG at 300 dpi, for the poster.
`figure_data.csv` holds every plotted number, and the cost table is in `cost_table.md` and
`cost_table.tex` (booktabs).

- **Colors:** blue is COMPASS (v4.1), orange is Codex given about COMPASS's token budget, and gray is
  every other method.
- **DataSpace:** COMPASS's runs there are `compass-noviews`, which behaves exactly as v4.1
  (DATASPACE_SETUP.md §8).
- **Codex w/o code-only** is `codex-nocode`, Codex with its code-only mode turned off. CLM and Scroll
  run on this mode. It is a later, pre-registered control (BASELINES_REPORT.md).

The caption drafts below give the numbers behind each figure. The tests are those of the reports.

## fig_main: accuracy on the four test splits

![](fig_main.png)

Accuracy on the four test splits, one run per item. Whiskers are 95% Clopper–Pearson intervals.
DataSpace's 90 items are 45 tasks × 2 runs. Its intervals treat the two runs of a task as
independent, so they are too narrow. COMPASS has the highest accuracy on every benchmark. In the
planned tests (exact McNemar, Holm over two), it beats `codex+anytime` on LOCA (p = 0.014), OfficeQA
Pro (p = 0.005) and CompLit (p = 0.018), and `codex` on LOCA (p = 0.004). On DataSpace, a secondary
sign test against `codex` gives p = 0.049. Codex w/o code-only is outside those tests; its own
planned comparisons are in BASELINES_REPORT.md.

## fig_cost: accuracy against tokens, and Codex at equal budget

![](fig_cost.png)

Accuracy against input tokens per item, cached input included, on a log scale. A vote's cost is the
sum over the runs it votes on.

The orange point is Codex given about COMPASS's tokens:
- on OfficeQA Pro and DataSpace, a majority vote over 3 runs;
- on CompLit, a vote over 10 runs;
- on LOCA, Codex re-checking its own work in the same session until it has used COMPASS's tokens.
  A LOCA run is scored on the state it leaves in its environment, so its runs cannot be voted on.

These arms used 0.97–1.21× COMPASS's tokens. COMPASS still leads each one, but significantly only on
CompLit:

| Benchmark | Lead (points) | p |
|---|---|---|
| LOCA | +4.6 | 0.35 |
| OfficeQA Pro | +5.5 | 0.29 |
| CompLit | +15.0 | 0.005 |
| DataSpace | +5.6 | 0.18 (sign test) |

On LOCA, Codex w/o code-only used 1.8× Codex's tokens per item and solved 26 fewer environments
(42 against E2d's 68). With the mode off, task-tool outputs enter the transcript.

## fig_ablation: removing components

![](fig_ablation.png)

The change in accuracy when components of COMPASS are removed, against full COMPASS run on the same
day on the same items.
- **LOCA:** E2e, 130 environments, with a 95% cluster bootstrap over task class × scale.
- **OfficeQA Pro:** E4, 110 questions, with a paired bootstrap. The same-day full run solved 38 (41
  in the main test run).
- **CompLit:** E4, 120 items, with a paired bootstrap (COMPLIT_SETUP.md §10). The same-day full
  run solved 76 (75 in the main test run).
- **"Design call off"** removes the requirements and coverage tables, and with them the stop gate's
  checks against those tables. **"Base layer only"** removes both the design call and the stop gate.
- "Better / worse" counts the items the ablated run solved and full COMPASS did not, and the
  reverse. p is from an exact McNemar test, before correction.
- **Only CompLit's differences are significant:** Holm p = 0.011 without the design call, 0.024
  without the stop gate and 0.011 with the base layer only. On LOCA Holm p = 1.00, and on OfficeQA
  Pro 0.48.
- On CompLit, the arm without the design call and the base layer solved the same 56 items in
  total. The design call without the gate is worth +5.0 points over the base layer (18 / 12,
  p = 0.36). So the gain there needs both the design call and the gate that checks against it.

## fig_loca_scale: LOCA by context scale

![](fig_loca_scale.png)

LOCA accuracy by context scale, with the number of environments in parentheses. Codex re-checking used
about COMPASS's tokens (0.90–1.04× by scale). Codex is E2d's run, as in fig_main. What is left of
COMPASS's lead is at 256K: 22 against 15 of 39, with 7 better and none worse (p = 0.016, secondary, uncorrected). Points
are nudged sideways so they do not overlap. At 256K, Codex and Codex re-checking both solved 15.
The dashed line is Codex w/o code-only. It is close to Codex at 8K (25 against 26 of 39), then falls
to 2 of 26 at 128K and 2 of 39 at 256K.

## cost_table: accuracy and cost per method

- **Input tokens include cached input.**
- **"Input per item"** is the total over all runs divided by the number of items, so a vote counts
  every run it used. "vs COMPASS" is the ratio of the totals.
- **Median input and wall clock are per run.** ADAPT's wall clock comes from its run record's start
  and end times.
