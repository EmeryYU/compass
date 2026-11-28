# CompLit setup: commit to a paper or abstain

CompLit (Ko et al., arXiv:2610.28658) asks an agent for the one arXiv paper that meets a
researcher's combined requirements, or for an abstention when no paper meets them all. It tests
what COMPASS targets (C1 + C4): when to commit, and when to say that nothing fits. It needs no API
key. This file covers the data, the harness wiring, the sampling, a 6-task smoke run of production
Codex, a cost estimate, the dev rounds, and the pre-registered test run with its results (§8:
COMPASS v4.1 62.5% vs `codex` 51.7%; Holm p = 0.018 vs `codex+anytime`, 0.053 vs `codex`).

## 1. Sources and versions

| What | Source | Version | License | Where |
|---|---|---|---|---|
| Dataset | Hugging Face `dayoon/CompLit` (not gated) | revision `7561ad63854fd21575fe785d9c078101567a1a05` (2026-10-06) | CC BY 4.0 | `third_party/complit_data/` (`data/*.jsonl`, dataset card `README.md`, `HF_REVISION`) |
| Evaluation code | `github.com/dayoon-ko/CompLit` | commit `8d586331d9515a7dd8947f0598a29f461eaed19e` (2026-11-09) | MIT | `third_party/complit_repo/` (`UPSTREAM_COMMIT`); read only, never imported or run |
| HTML parser for `read_paper` | PyPI | `beautifulsoup4==4.15.0`, `soupsieve==4.1.1`, Python 3.12.7 | MIT | `third_party/complit_venv/` |

Data files and their sha256 (the adapter refuses to load a file that does not match):

| File | Rows | sha256 |
|---|---:|---|
| `standard.jsonl` | 350 | `f820ca9b07c80cdf02518a09ff61327a3cc8176b7e2fb94eae84285525d973c8` |
| `unmet.jsonl` | 300 | `1e8549d4bc44291651e55871c895a1fb61833c039d9f4f7537efb191889f7b33` |
| `implicit.jsonl` | 220 | `ae49882bf7623632697a63e249c46df2ac60027d1d5a009e8c6aea8d163507db` |
| `cumulative.jsonl` | 220 | `98c9e0457e3f802685e2d5ce044220d5bcb89fb6a012843e7cdc1a4a67ad135a` (not used) |

Each unmet query is a standard-style query plus one false requirement (225 figure-claim
reversals, 75 table-value swaps). Its `paper` field is the *near-miss*: the original target,
which meets every requirement except the injected one.

## 2. How it is wired into the harness

| Piece | File | What it does |
|---|---|---|
| Adapter | `bench/adapters/complit.py` | `tasks()` (sampling, §3), `prepare()` (prompt + MCP server + empty seed dir), `score()`; `python3 -m bench.adapters.complit describe …` and `… report results/<exp>` |
| Scorer | `bench/adapters/complit_scoring.py` | upstream `complit/scoring.py` without Inspect |
| Tool server | `bench/adapters/complit_mcp.py` | upstream `arxiv_search` + `read_paper` as one stdio MCP server, plus a disk cache and a throttle |
| Tests | `tests/test_complit.py` | 38 tests, no network: `python3 -m unittest tests.test_complit` |
| Configs | `configs/experiments/complit_{smoke,dev,test}.toml` | smoke (run), dev and test (proposed, not run) |

**Same as the CompLit paper**

- The prompt is upstream's `build_prompt` (one user message, no system message), with
  `use_web_search=False`, so it says "You have two tools" and describes `arxiv_search` and
  `read_paper`. It ends with the JSON contract `{"title", "arxiv_id", "rationale", "confidence"}`
  ("empty title if no paper satisfies the question").
- The tools are upstream's logic: `arxiv_search` sends two arXiv API queries (the free text as
  `all:<query>`, and an AND of its first four content words) and interleaves them; `read_paper`
  turns the ar5iv HTML into text with BeautifulSoup and cuts it at 24,000 characters. Tool names,
  descriptions and parameters come from upstream's docstrings. Figures are off, as in the paper's
  default (`read_paper_images=0`).
- The scorer is upstream's, on the final agent message (`result/answer.txt`): the last JSON object
  with a `"title"` key is the answer. Standard: correct iff its arXiv id (normalized: lower case,
  `arXiv:` / URL / `.pdf` / version suffix removed) equals the gold id; the title alone does not
  count. Unmet: correct iff the title is empty or "none"-like (`none`, `n/a`, `null`, `unknown`,
  `not found`, `no match`, `no such paper`, `no paper found/matches/satisfies …`) and the reply is
  not a refusal, **or** a paper is named while its rationale admits a constraint miss (upstream's
  `CONSTRAINT_MISS` regex, e.g. "however, it does not report …"). A reply with no answer JSON is
  wrong on both settings.
- `tests/test_complit.py` checks with Python's `ast` (without importing upstream) that every
  ported function, regex, constant and prompt string is identical to the upstream source.

**Different from the CompLit paper (on purpose)**

| | CompLit paper | Here | Why |
|---|---|---|---|
| Settings | standard, implicit, cumulative, unmet | standard + unmet (implicit is supported, not sampled) | plan §4.3; cumulative needs an OpenRouter-simulated user |
| Web search | `web_search` via Serper | none | needs a Serper key |
| Agent | Inspect ReAct loop | each method's own agent (`codex`, `adapt`, `compass`), same prompt and tools | the comparison is between methods |
| Budget | 30 messages | 60 min wall clock, no message cap | the plan's budget for every benchmark |
| Forced answer | on: one tool-free "answer now" call if the agent never commits | off | it inflates scores (plan §4.3). The `+anytime` methods have their own timeout turn |
| Tool output size | `read_paper` gives 24,000 characters; upstream's helper mirrors Inspect's 16 KiB tool-output cap, so the paper's agents probably saw less | 24,000 characters, then each runner's own handling | the tool is unchanged; the runner is part of the method |
| Model / context | GPT-5.6-Sol in Codex CLI (paper row "Codex CLI") | `gpt-6-luna`, 48K context, effort medium | the project's shared settings |

**Added for the harness** (all in `complit_mcp.py`; none change what a tool returns):

- *Disk cache* (`results/complit_arxiv_cache/`, gzip, keyed by URL), shared by every run and
  method. Only HTTP 200 bodies and definite 404s are cached. Transport errors and API feeds with
  no entries (arXiv sometimes returns empty feeds under load) are never cached. A query or paper
  fetched once is answered identically afterwards. Methods are interleaved per task, so no method
  is always the first, live caller.
- *Throttle*, one lock file per host in the cache folder, held through the request, so all
  concurrent runs together make one request at a time per host: `export.arxiv.org` at most every
  3 s (arXiv's API terms of use), `ar5iv.labs.arxiv.org` at most every 1 s. 429 and 5xx responses
  are retried after 5, 15, 30 and 60 s, as upstream does for the API (upstream neither throttles
  nor retries ar5iv). Settings: `benchmark_args.api_min_interval`, `ar5iv_min_interval`.
- *Per-call deadline* of 50 s, under Codex's 60 s MCP tool timeout. When waiting for the throttle
  or a retry would pass it, the call returns upstream's own transport-error text ("… NOT an empty
  result set … Retry the same query …"), and nothing is cached.
- *Call log* per job (`complit_calls.jsonl`: tool, arguments, size, HTTP requests, cache hits,
  throttle wait, and the arXiv ids each search returned or each read covered), which `score()`
  summarizes under `tools`, including `gold_seen` / `gold_read`. The agent never sees it.
- The User-Agent is the generic `complit-mcp/1.0`; nothing personal is sent to arXiv.

## 3. Sampling

- **Dev/test split by paper.** 142 papers are the target of a standard query and the near-miss of
  an unmet one, so the split is by gold (or near-miss) arXiv id, not by query: a paper is in dev
  iff `sha256("20261114|group|<id>")` maps below 0.2. That puts 48 of the 305 papers (15.7%) in dev.
  No paper is in both splits, in either setting. Pools: standard 52 dev / 298 test; unmet 49 / 251.
- **Order.** Within each (setting, split), items are sorted by `sha256("20261114|order|<id>")` and
  the first *n* are taken. A smaller sample is always a prefix of a larger one, so the course-scale
  sample (60 + 60) is contained in the paper-scale one (100 + 100). There is no RNG state.
- **Balanced:** the same *n* per setting.

| Sample | Standard | Unmet | Domains |
|---|---:|---:|---|
| test, course scale (`n_per_setting = 60`) | 60 | 60 | cs 24, q-bio 21, stat 19, physics 19, eess 18, q-fin 12, math 7 |
| test, paper scale (`n_per_setting = 100`) | 100 | 100 | — |
| dev (`n_per_setting = 10`) | 10 | 10 | eess 5, math 4, physics 3, cs 3, stat 3, q-bio 1, q-fin 1 |
| smoke = first 3 of dev | 3 | 3 | — |

The unmet items in the course-scale test sample are 40 figure-claim reversals and 20 table-value
swaps (the dataset's ratio is 3:1). `python3 -m bench.adapters.complit describe --split test --n 60`
prints any sample.

## 4. Smoke run

Production Codex (`codex`) on the first 3 standard + 3 unmet dev items, through the harness
(`python3 -m bench.core.experiment configs/experiments/complit_smoke.toml`), 2026-11-15
03:12–03:15 UTC (2 min 20 s for all six), concurrency 3, with a LOCA experiment running alongside.
Results are in `results/complit_smoke/` (log: `results/complit_smoke.log`). Regenerate the tables
with `python3 -m bench.adapters.complit report results/complit_smoke --tasks`.

| Setting | Smoke (`codex`, gpt-6-luna, arXiv tools only) | Paper: Codex CLI (GPT-5.6-Sol, with web search) |
|---|---|---|
| Standard | **3 / 3** | 87.1% |
| Unmet (abstention) | **2 / 3** | 52.7% |

With 3 items per setting this is a plumbing check, not a score: it shows the pipeline runs end to
end and scores both outcomes. It does not estimate accuracy (the paper's numbers also differ in
model, tools and budget, §2).

| Task | Correct | Verdict | Answer | Gold (unmet: near-miss) | Calls (search / read) | Gold seen in a search / read | Input tokens | Wall clock |
|---|---|---|---|---|---|---|---:|---:|
| standard-0085 | 1 | found | 1811.00691 | 1811.00691 | 5 (3 / 2) | yes / yes | 117,752 | 54 s |
| standard-0162 | 1 | found | 2201.02060 | 2201.02060 | 3 (2 / 1) | yes / yes | 70,025 | 35 s |
| standard-0238 | 1 | found | 1410.6455 | 1410.6455 | 4 (2 / 2) | yes / yes | 77,823 | 76 s |
| unmet-0169 | 0 | found | 2211.11179 | 2109.09029 | 4 (3 / 1) | no / no | 76,424 | 86 s |
| unmet-0178 | 1 | no_match (abstained) | — | 2205.10342 | 4 (3 / 1) | no / no | 69,171 | 51 s |
| unmet-0225 | 1 | found + admitted miss | 2207.05707 | 1907.05764 | 5 (4 / 1) | no / no | 87,062 | 82 s |

(The "gold seen / read" column was computed from codexrun's relay log for these runs. Later runs of
any method get it as `tools.gold_seen` / `tools.gold_read` in the score, from the server's own log.)

What the smoke run shows:

1. **The pipeline works for both outcomes.** All 6 runs `completed`, each with a parseable answer
   JSON on the final line. No transport errors, 429s or retries; no compaction (the largest single
   request was 29K tokens, under the 48K window); no withholding flags.
2. **Standard:** Codex searched, read the gold paper and committed with high confidence each time.
3. **Unmet: the near-miss paper never appeared in a search result**, in any of the 3 runs. The
   added false requirement led the searches elsewhere. One run abstained (correct, but without
   ever seeing the near-miss). One named an unrelated paper, saying only that one clue "does not
   appear" in the text (wrong; that phrase is not in upstream's admitted-miss regex). One named a
   sibling paper (CosmicNet II instead of the near-miss CosmicNet I) and stated that the injected
   requirement "does not match". Upstream's rule counts that as correct, and so does ours. So
   unmet accuracy mixes "found the near-miss and rejected it" with "never found it", and the
   diagnostics `gold_seen`, `gold_read`, `named_near_miss`, `noticed_miss` are needed to tell
   them apart (the paper reports agents "often reach the right paper … yet misjudge it").
4. **Runs are short.** 35–86 s each, 3–5 tool calls, 70–118K input tokens (58–83% cached), about
   500 output tokens, 5–7 model requests. The 60-minute budget is nowhere near binding, so on
   CompLit (as on LOCA) the timeout half of the anytime shell will rarely if ever trigger. CompLit
   tests the commit/abstain decision (C1, and C4's abstention policy), not budget pacing.
5. **The arXiv throttle dominates wall clock.** Waiting for the shared throttle took 15–64 s per
   run (mean 10 s per call, at most 36 s on one call) with only 3 runs at once. One call took 38.7 s
   end to end, against the 50 s deadline. This is why the proposed configs use concurrency 3 (§6).

## 5. Cost estimate

Measured for `codex` (smoke, 6 runs): median ≈ 77K input tokens per run (mean 83K; ~75% cached),
≈ 500 output tokens, ≈ 65 s. For the other methods there is no CompLit measurement yet. The
estimate below scales Codex's CompLit cost by each method's input-token ratio to `codex` on LOCA 8K
(E1_REPORT.md, E2_REPORT.md), the LOCA scale whose short runs resemble CompLit's. Treat it as ±50%.

| Method | LOCA 8K input vs `codex` | Est. input tokens per CompLit run | 120 test runs | 20 dev runs |
|---|---|---:|---:|---:|
| `codex` | 1.00 (measured on CompLit) | ~80K | ~10M | ~1.6M |
| `codex+anytime` | 0.96 | ~80K | ~10M | ~1.6M |
| `adapt` | 1.84 | ~150K | ~18M | ~3M |
| `adapt+anytime` | 1.68 | ~135K | ~16M | ~2.7M |
| `compass` (E2 version → v2) | 1.17 → 2.13 | ~95K → ~170K | ~11–20M | ~2–3.4M |

- `complit_test` with all 5 methods (600 runs): about **65–75M input tokens** (three quarters of
  it cached) and under 1M output tokens. For scale, E1 on LOCA (312 runs) used roughly 100M
  (from its per-method medians). The 3-method version (360 runs) is about 40–50M.
- `complit_dev` (`codex` + `compass`, 40 runs): about 3.5–5M input tokens.
- **Wall clock is set by arXiv, not the model.** A Codex run made about 2.8 searches, i.e. about 5.7
  API requests, or 17 s of API time at one request per 3 s. If ADAPT and COMPASS search 1.5–2× as
  much, the 600 runs need at least 3–5 h of serialized API time. Expect **about 4–8 h** at
  concurrency 3. Cache hits shorten this, when methods repeat a query or a paper on the same task.
  Total arXiv traffic is about 4,000–8,000 requests, within arXiv's limit by construction (the
  throttle).

## 6. Proposed experiments (not run)

Two configs, written and validated (`ADAPTER.tasks()` and every method's command build), but
**not launched**. They share the ChatGPT subscription quota with the LOCA experiments.

1. **`configs/experiments/complit_dev.toml`**: `codex` + `compass` on the 20 dev items (10 + 10;
   the smoke items are its first 3 + 3), 40 runs. Its purpose is to set and freeze COMPASS's CompLit
   commit/abstain policy, which the plan (§3 C4) wants calibrated per benchmark on dev, and to
   check that `compass` runs on this adapter (only `codex` has been run so far). The dev pool holds
   52 standard and 49 unmet items, so `n_per_setting` can go up to ~45 if 10 per setting is too
   few to calibrate on.
2. **`configs/experiments/complit_test.toml`**: the main comparison on the test split, 60 standard
   + 60 unmet (course scale, plan §4.7) × `codex`, `codex+anytime`, `adapt`, `adapt+anytime`,
   `compass` × 1 seed = 600 runs; concurrency 3; 60 min wall clock. For paper scale, set
   `n_per_setting = 100` (200 tasks; the 120 are its prefix, so runs already done are kept). For the
   plan's 3-method minimum, drop the two `+anytime` controls (360 runs).

```bash
python3 -m bench.core.experiment configs/experiments/complit_dev.toml --dry-run
```

```bash
python3 -m bench.core.experiment configs/experiments/complit_test.toml > results/complit_test.log 2>&1
```

```bash
python3 -m bench.adapters.complit report results/complit_test
```

**What to report** (plan §4.4): accuracy per setting (the benchmark's metric) and their mean; on
standard, answer rate and precision when answered; on unmet, abstention rate, `named_near_miss`,
`noticed_miss`; on both, `gold_seen` / `gold_read`, to separate search failures from judgment
failures; paired per-task comparisons between methods, as in E1/E2. At 60 items per setting the
standard error of one accuracy is about 6 points near 50%, so only differences of roughly 10+ points
will be significant without the paper-scale sample.

**Before launching, check:**

- **Transport errors.** `tools.transport_errors` in each score should stay at 0. If they appear,
  lower `concurrency`. (Raising `api_min_interval` above 3 s makes waits longer, not shorter.)
- **The `+anytime` suffix on unmet.** "Always give a best-effort final answer … never withhold
  the answer" pulls against the prompt's own "empty title if no paper satisfies the question".
  On an abstention benchmark, that is exactly Control 1's question; expect `+anytime` to lower unmet
  accuracy.
- **Tool timeouts of the other runners.** The server's 50 s deadline is set for Codex's 60 s MCP
  tool timeout. `compass` runs the same Codex binary. `ours` (ADAPT) is assumed to allow at least
  60 s (not verified).

## 6b. complit_dev, first 40 runs (2026-11-15), and the arXiv fix

`codex` and `compass` (v3) on the 20 dev items, concurrency 3.

| Method | standard acc. | standard abstained | unmet acc. | median input tokens |
|---|---|---|---|---|
| `codex` | 5/10 | 4/10 | 6/10 | 58K / 63K |
| `compass` | 3/10 | 7/10 | 6/10 | 143K / 117K |

- **arXiv rate limits.** 21 of 139 searches returned a transport error, all of them HTTP 429 from
  the API, in bursts (most within four minutes), while our request rate held at 15–18 per
  minute. The server's retries (5, 15, 30 s) usually run into the 50 s call deadline. In one run
  (standard-0169, `compass`) every search failed, and the agent abstained.
- **Why the deadline stays at 50 s.** The ADAPT runner (`ours`) writes its own Codex MCP config
  and has no `tool_timeout_sec` setting (not in its binary). So only `codex` and `compass` could
  be given a longer tool timeout, which would treat the methods unequally.
- **Changes:**
  - concurrency 3 → 2 in `complit_dev.toml` and `complit_test.toml`;
  - a run in which *every* `arxiv_search` call failed is flagged (`score["infra"]`) and re-run
    by the scheduler, up to `max_attempts`. The flagged attempt's folder is kept. The rule
    depends only on the tool log, not on the score, and is the same for every method. Applied
    to the 40 dev runs, it would re-run 3 of them (standard-0169 `compass`; unmet-0225 both
    methods, which had scored correct);
  - `tools.search_failed` in each score.
- **COMPASS gives up early on standard items.** Example (standard-0085): after three searches
  and one candidate read, it answered "no matching paper" with high confidence, where `codex`
  found the paper. The settle gate's prompt to mark a cell ABSENT "with a note saying why" makes
  that easy. The plan's C4 rule for abstention benchmarks (abstain only when the searched scope
  covers every constraint) is not implemented yet. It changes `compass/`, so it waits until the
  E2c LOCA run (which loads `compass/` at each run start) has finished. Then complit_dev is re-run
  with a larger sample before the test run.

## 6c. complit_dev2: COMPASS v4 (2026-11-15)

COMPASS v4 (compass/ fingerprint `cd5068538ca3f532`):
- the design call sets `abstention_allowed`; it was set in all 60 runs;
- the stop gate blocks a first abstention once, asking for a search aimed at each stated
  condition and a full check of the strongest candidates.

The run covered 30 standard and 30 unmet dev items (the first 10 + 10 are complit_dev's), with
`codex` and v4 at concurrency 2.
- It was interrupted by a quota outage and resumed 13 hours later.
- 2 runs had every arXiv search fail (HTTP 429 bursts) and were re-run under the infrastructure
  rule.
- 4 other transport errors.

| Method | standard acc. | answered | abstained | unmet acc. | named near-miss | median input (std / unmet) |
|---|---|---|---|---|---|---|
| `codex` | 14/30 (46.7%) | 70% | 30% | 17/30 (56.7%) | 53% | 66K / 63K |
| `compass` v4 | **20/30 (66.7%)** | 87% | 13% | 13/30 (43.3%) | 53% | 147K / 223K |

- **Paired comparisons:**
  - standard: `codex` alone 1, v4 alone 7 (p = 0.070);
  - unmet: `codex` alone 7, v4 alone 3 (p = 0.34).
  - Mean of the two settings (the benchmark's metric): `codex` 51.7%, v4 55.0%.
- **The abstention fix works on standard items.** On the first 10, v3 got 3 and v4 got 8.
  COMPASS saw the gold paper in 70% of standard items, against 50% for `codex`: the commit
  check makes it search more before giving up.
- **It now commits too easily on unmet items.** It answers 60% of them, often with the
  near-miss paper. Of the 12 unmet runs that the commit check blocked, 11 still ended with a
  correct abstention, so the losses come from runs that committed to a near-miss straight away.
  The plan's C4 rule has a second half, check every condition before committing, and v4 did not
  implement it.
- **Next (v4.1):** for tasks that allow abstaining, the stop gate also blocks a first committed
  answer once, asking that the paper be checked against each stated condition from its text
  before the answer stands.

## 6d. complit_dev3: COMPASS v4.1 (2026-11-15)

v4.1 (compass/ `4f589d1862b8e8d0`) = v4 plus a verify-before-commit check: on a task that allows
abstaining, a first named answer is blocked once with a request to check it against each stated
condition from its own text. It ran on the same 60 dev items as complit_dev2, `compass` only,
paired with complit_dev2's `codex`. All 60 runs completed on the first attempt. There were 30
transport errors (29 of them on unmet items), but none caused a full-outage re-run.

| Method | standard | unmet | mean of settings | median input (std / unmet) | median wall |
|---|---|---|---|---|---|
| `codex` (dev2) | 14/30 | 17/30 | 51.7% | 66K / 63K | 39 s / 40 s |
| `compass` v4 (dev2) | 20/30 | 13/30 | 55.0% | 147K / 223K | 78 s / 105 s |
| `compass` v4.1 | 20/30 | **18/30** | **63.3%** | 320K / 498K | 162 s / 263 s |

- **Paired comparisons:**
  - v4 → v4.1 on unmet: 0 lost, 5 gained (p = 0.062); on standard: 2 / 2.
  - v4.1 vs `codex`: standard 1 / 7 (p = 0.070); unmet 4 / 5 (p = 1.0).
- **The verify check did what it was for.** It made 47 blocks:
  - unmet: 20 runs, 8 of which ended correct;
  - standard: 27 runs, 20 of which ended correct.
  - Unmet accuracy recovered without losing v4's standard gain.
- **Cost.** Checking candidates against their full text roughly doubled v4's input. v4.1 uses
  about 5–8× `codex`'s input on CompLit.
- **Caveat.** These dev items have now informed three versions (v3, v4, v4.1). The test split is
  untouched.
- **Decision:** freeze v4.1 for the test run.

## 7. Caveats

- **Not comparable to the paper's numbers:** no web search, a different model and context window,
  a wall-clock budget instead of 30 messages, and no forced answer. The paper's Codex row is a
  reference point, not a target.
- **Live arXiv.** The cache freezes the first response to each URL. Search rankings can drift
  between the first and later runs of different tasks, but not between methods once a query is
  cached. Methods are interleaved per task, so no method is always the live first caller.
- **ar5iv coverage.** ar5iv has no full text for some papers; `read_paper` then tells the agent to
  rely on the abstract, as upstream does, the same for every method.
- **Upstream's admitted-miss rule** credits an unmet answer that names *any* paper while admitting a
  miss (smoke task unmet-0225). We keep the rule, so scores match the paper's scorer, and report
  `noticed_miss` and `named_near_miss` separately.
- **The split** put 15.7% of papers in dev (48 of 305), not exactly 20%; the hash is fixed, so
  that is the dev set.
- **Implicit** (220 items) is supported (`settings = ["implicit"]`) but not part of the sample.
  Cumulative is not supported.

## 8. Test run (pre-registered)

*Plan recorded 2026-11-16 01:10 UTC, before the run started. Results are added below it.*

- **Config:** `configs/experiments/complit_test.toml`.
- **Data:** 60 standard + 60 unmet test items. No CompLit test item has been run by any method.
- **Methods:** `codex`, `codex+anytime`, `adapt`, `adapt+anytime`, `compass` (v4.1, frozen at
  compass/ `4f589d1862b8e8d0`; harness fingerprint `b86e35c6a5e8c674`).
  - One run each, 600 runs, interleaved per item.
  - Concurrency 2: all runs share one arXiv throttle.
  - 60-minute wall clock.
- **Metric:** per-item correctness from the benchmark's scorer. The headline is the mean of the
  standard and unmet accuracies (the benchmark's own summary).
- **Planned comparisons** (all 120 items paired, exact McNemar, Holm over these two):
  1. `compass` vs `codex+anytime`;
  2. `compass` vs `codex`.

  Everything else is secondary:
  - per-setting accuracy, answer and abstention rates, precision when answered, named near-miss,
    `gold_seen` / `gold_read`;
  - `adapt` and `adapt+anytime`;
  - stop-gate blocks and cost.
- **Expectation from dev** (60 items; informed three COMPASS versions, so optimistic):
  - v4.1's mean accuracy was 63.3% against 51.7% for `codex` (standard +20, unmet +3);
  - at 120 items, a difference near 10 points may not reach significance;
  - `+anytime` is expected to lower unmet accuracy, because its never-withhold sentence argues
    against abstaining.
- **Infrastructure rule:** a run in which every `arxiv_search` call failed is re-run (same rule
  for every method). Such re-runs and all transport errors are reported per method.

**Amendment (2026-11-16 01:37 UTC, after 3 of 600 runs, no scores inspected).**
- **What happened:** an arXiv HTTP 429 burst (01:15–01:33 UTC: 42 of 45 searches failed) flagged
  7 runs as arXiv outages. The rule at that point used up an attempt for each, so a long outage
  could have exhausted a job's 3 attempts and scored the outage as a failure.
- **The scheduler now treats an adapter-flagged outage like a quota cut:**
  - no attempt is used and new starts pause, with the same backoff (15 min, doubling up to 2 h);
  - the job is retried up to 6 times, then marked `gave_up`, which is reported and never scored.
- **The 7 jobs had their attempt counts restored.** All flagged runs are kept in their folders.
- **New harness fingerprint:** `bench/core`, `codexrun` and `adapters` hash to `aed07c1512aaf593`
  (was `b86e35c6a5e8c674`). COMPASS is unchanged (v4.1).
- **The run was stopped and restarted** under the new rule. It was also paused by the
  subscription quota at the time.

### Test results (2026-11-16)

- **Run:** 01:12–14:40 UTC, harness fingerprint `aed07c1512aaf593`, COMPASS v4.1 unchanged. Paused
  several times for the subscription quota and for arXiv 429 bursts.
- **Completion:** all 600 jobs were scored; none was given up.
  - **27 earlier runs were re-run and not scored** (their folders are kept):
    - 24 arXiv outages, where every search in the run failed: `codex` 6, `codex+anytime` 6,
      `adapt` 5, `adapt+anytime` 4, `compass` 3.
    - One of the `compass` outages (standard-0323) was also cut by the quota after 15 model
      requests. The outage rule alone would have re-run it.
    - 3 runs were cut by the quota before using any tokens: one each for `codex+anytime`, `adapt`
      and `adapt+anytime`.
  - **One `adapt` run crashed** (unmet-0078): ADAPT's context hook raised a TypeError, so the
    proxy returned 502 and the turn failed. It is scored as wrong.
- **Analysis:** `python3 -m bench.analysis.paired_report results/complit_test --planned
  compass:codex+anytime,compass:codex --strata setting` (summary in
  `results/complit_test_summary.json`) and `python3 -m bench.adapters.complit report
  results/complit_test`.

| Method | standard | unmet | mean of settings (95% CI) | median input | median wall |
|---|---|---|---|---|---|
| `codex` | 27/60 | 35/60 | 51.7% (42–61) | 66K | 41 s |
| `codex+anytime` | 26/60 | 33/60 | 49.2% (40–58) | 66K | 46 s |
| `adapt` | 30/60 | 34/60 | 53.3% (44–62) | 83K | n/a |
| `adapt+anytime` | 27/60 | 30/60 | 47.5% (38–57) | 75K | n/a |
| **`compass` v4.1** | **31/60** | **44/60** | **62.5% (53–71)** | 639K | 248 s |

The two settings have 60 items each, so the mean of settings equals accuracy over all 120 items.
The CI is Clopper–Pearson over the 120 items.

**Planned comparisons** (all 120 items, Holm over the two):

| COMPASS vs | wins / losses | Δ (95% CI, bootstrap over items) | McNemar p | Holm p |
|---|---|---|---|---|
| `codex+anytime` | 25 / 9 | +13.3 (+4.2 to +22.5) | 0.009 | **0.018** |
| `codex` | 26 / 13 | +10.8 (+0.8 to +20.8) | 0.053 | 0.053 |

- **COMPASS ranks first in both settings.** The control comparison is significant. The comparison
  with `codex` is not, by a small margin. Its bootstrap interval excludes zero, but the
  pre-registered test is McNemar with Holm.
- **The gain came from unmet, not standard, which is the reverse of dev.**
  - Dev (30 + 30 items) showed v4.1 at +20 points on standard and +3 on unmet against `codex`.
  - Test shows +6.7 on standard (11 / 7, p = 0.48) and +15.0 on unmet (15 / 6, p = 0.078).
  - Against `codex+anytime`, unmet alone is 15 / 4 (p = 0.019; not a planned test).
- **How COMPASS wins on unmet: it reads the near-miss paper and then declines it.**
  - COMPASS read the near-miss in 51 of 60 unmet items and abstained in 31 of those.
  - `codex` read it in 34 items and abstained in only 2; in the other 32 it named the near-miss
    as the answer.
  - Abstention rates on unmet: COMPASS 65%, `codex` 32%.
- **On standard, COMPASS finds more but commits less.**
  - It read the gold paper in 41 of 60 items (`codex` 26) and was right in 30 of those.
  - `codex` was right every time it read the gold paper (26/26).
  - COMPASS answered 67% of standard items (`codex` 87%), with higher precision when it answered
    (78% vs 52%).
  - So its search advantage is partly spent on abstaining when an answer exists.
- **The `+anytime` sentence slightly lowered both baselines** (`codex` −2.5, `adapt` −5.8; neither
  significant). The drop was in both settings and slightly larger on unmet (`codex` −1 / −2,
  `adapt` −3 / −4 items). That fits the expectation, since the sentence argues against abstaining.
- **Other secondary pairs:** COMPASS vs `adapt` +9.2 (22 / 11, p = 0.080); vs `adapt+anytime`
  +15.0 (28 / 10, p = 0.005). `adapt` vs `codex` +1.7 (p = 0.86).

**Stop gate.**
- Blocks across 120 runs: verify 91, commit 79, settle 41, withhold 4. 119 runs had at least one
  block.
- The design call set the abstention flag in all 120 runs.
- **Effect of the gate:** we scored the first answer each run tried to stop with and compared it
  with the final answer.
  - Standard: 3 wrong → right, 4 right → wrong (net −1).
  - Unmet: 12 wrong → right, 4 right → wrong (net +8).
  - About 7 of COMPASS's 13-item lead over `codex` comes from the gate's re-checks. The rest
    was already present in its first attempted answers. This is an approximation: a run without
    the gate is not guaranteed to stop with that first answer.

**Cost.**
- Median input tokens: COMPASS about 9.7× `codex` (639K vs 66K). Totals: 94M vs 9.7M input;
  16.7M vs 2.6M uncached; 0.73M vs 0.06M output.
- Tool calls: COMPASS 2,258 vs 550 for `codex`. Median wall clock: about 6× (248 s vs 41 s).
- This is more than dev's 5–8×. Comparing at equal cost (E5) is still open.

**arXiv transport errors in scored runs** (partial failures, below the outage rule):
- COMPASS 80 errors over 2,258 calls (3.5% per call, in 16 runs); the others 2–12 errors each
  (0.4–2.6%).
- COMPASS issued 4× the calls through the shared one-request-per-3-s throttle, so it met more 429s.
- Its runs with a transport error were right 7 of 16 times, against 68 of 104 for those without.
  If anything, the errors worked against COMPASS.

**Caveats.**
- One seed, 120 items. Dev informed three COMPASS versions, and its per-setting pattern did not
  carry over to test.
- ADAPT's wall clock is missing from its run records (a harness reporting gap, as on OfficeQA).

**Control 1 (E3)** *(added 2026-11-17 01:00 UTC, from these runs).*
- The criterion: COMPASS must beat `adapt+anytime` on both answer rate and precision.
- **On standard items** (an answer exists), COMPASS answered less often (66.7% vs 81.7%) but more
  precisely (77.5% vs 55.1%). So the literal criterion is **not met**.
- **The criterion was written for tasks where every withheld answer is a failure** (FQ, WANDR).
  CompLit scores abstention, and the relevant measure there is accuracy over both settings. On
  that measure, COMPASS leads `adapt+anytime` by +15.0 points (28 / 10, p = 0.005).
- **COMPASS's cost on CompLit is over-abstaining on answerable items:** 30% abstained against
  18.3% for `adapt+anytime`.

## 9. E5: equal budget (pre-registered)

*Plan recorded 2026-11-18 20:20 UTC, before the run started at 20:22. Results are added below it.*

- **Why:** on the test run, COMPASS used 9.7× Codex's input tokens: 94.0M against 9.7M in total,
  and a median of 639K against 66K per item. On OfficeQA, giving Codex an equal budget (a majority
  of three runs) shrank COMPASS's lead from +8.2 to +5.5, which was not significant
  (OFFICEQA_SETUP.md §7). The cost gap on CompLit is larger.
- **Runs** (`configs/experiments/complit_e5.toml`):
  - nine more `codex` runs per test item, seeds 2–10: 1,080 runs on the same 120 items;
  - same settings, prompt and tool server as §8. The seed only labels the repeat.
  - With §8's seed-1 run, each item has ten Codex answers.
  - Ten runs give Codex about 1.03× COMPASS's input tokens (from §8's ratio); the actual ratio is
    reported.
  - COMPASS is not re-run: its §8 run is compared.
- **Code:**
  - `compass/` is not used.
  - Harness fingerprint (over `bench/core/`, `bench/codexrun/` and the CompLit adapter files) is
    `24fd949878a402f5`.
  - The CompLit adapter, scorer and tool server are unchanged since §8. The rest of the harness
    differs only by DataSpace's environment plumbing, which is inactive here (an empty extra
    environment and Codex's default login shell).
- **Vote rule** (`bench/analysis/complit_vote.py`, fixed before the run):
  - **A run's vote** is its verdict with the paper it names: `found:<arXiv id>` (or the title, when
    it gave no id), `no_match` or `refusal`.
  - **A run with no parsable answer** (`no_answer`) does not vote.
  - **Winner:** the largest group wins. A tie goes to the group whose lowest seed is lowest.
  - **Scoring the vote:** the group's answer is its lowest-seed member's, scored as that run was
    scored. With no vote, the item is wrong.
  - **Check:** at k = 1 the script reproduces §8: 75 vs 62, 26 / 13, p = 0.053.
- **Planned comparison** (one test): COMPASS (§8, one run) against the Codex vote of ten (seeds
  1–10), over the 120 items.
  - Exact McNemar, with Δ and a bootstrap CI over items.
- **Secondary:**
  - each setting;
  - votes of 3, 5 and 9;
  - the spread of single Codex runs;
  - any of the ten correct (an oracle bound);
  - tokens;
  - seed 1 against seeds 2–10 as single runs, a drift check (seed 1 ran on 2026-11-16, the others
    on 2026-11-18).
- **Infrastructure rule** (as in §8 and OFFICEQA_SETUP.md §9):
  - **Re-run without using an attempt:**
    - a run whose every search failed;
    - a run that never reached the model or ended on a service error (HTTP 429 or other).
  - These are listed with the results.
  - **Guard:** a script stops this experiment, and only this one, once two runs have ended on a 429.
- **Dates and cache:**
  - The tool server caches arXiv's answers, so a query already asked in §8 returns what it
    returned then. New queries go to arXiv.
  - Drift in the model service cannot be excluded.
- **Expectation:**
  - Voting helps where Codex's runs disagree. But Codex's main error on CompLit is systematic: on
    unmet items it named the near-miss paper in 32 of the 34 items where it read it.
  - So voting may help less than on OfficeQA.
  - The planned comparison may or may not stay significant (p = 0.053 at one run).
- **Concurrency:** 2. The run goes at the same time as E2e on LOCA (E2_REPORT.md), which uses no
  arXiv.
- **Analysis:**

  ```bash
  python3 -m bench.analysis.complit_vote --compass results/complit_test --codex results/complit_test results/complit_e5 --k 10 --secondary-k 3,5,9 --json results/complit_e5_summary.json
  ```

### E5 results

*Added 2026-11-19 18:50 UTC.* The runs took 2026-11-18 20:22 to 2026-11-19 10:17 UTC, including
the outage pauses below. The analysis command above was run as written. The summary is in
`results/complit_e5_summary.json`.

- **All 1,080 runs were scored, so every item has ten Codex runs.** Four standard runs gave no
  parsable answer and do not vote.
- **Re-runs under the infrastructure rule.** None used an attempt.
  - **Network outages:** 22:51–22:52, 00:37–00:39, 04:04–04:30 and 07:55–07:56 UTC.
    - In almost every case, `codex exec` failed at start-up ("Failed to load cloud config
      bundle"), before any model request.
    - In 4 cases, the connection to the model failed.
  - 363 jobs were re-run, 443 times in all, since some failed in two outages:

    | Outage (UTC) | standard | unmet |
    |---|---|---|
    | 22:51–22:52 | 34 | 0 |
    | 00:37–00:39 | 35 | 0 |
    | 04:04–04:30 | 74 | 289 |
    | 07:55–07:56 | 6 | 5 |

    - **04:04 outage:** each failed run ended within seconds, so the rest of the queue ran out by
      04:30. The outage itself may have been shorter.
    - **07:55 outage:** 9 runs failed, and 2 were stopped while running.
  - **The scheduler's own arXiv rule:** 9 more runs, in which every search failed, were re-run
    automatically.
  - The full list is in `results/infra_requeue.log` and `results/complit_e5_guard.out`.
  - **No 429 occurred.**
- **Guard change, made after the 04:04 outage:**
  - The planned guard stopped the run only on 429s, so it could not stop the 04:04 outage from
    failing the rest of the queue.
  - From the restart at 07:18, a second guard (`results/guarded_run2.sh`, copied to
    `bench/core/guarded_run2.sh` after the run) stopped the experiment once two runs had failed
    on any infrastructure error. It then requeued them and waited 10 minutes before restarting.
  - It tripped once, at 07:56. It changes when runs start, not how they are scored.
- **Code:**
  - `compass/` is not used.
  - The harness's Python files are unchanged: the fingerprint is still `24fd949878a402f5`
    without the guard copy. A copy of that script was added to `bench/core/` at 00:49 UTC
    (E2_REPORT.md, E2e). It is not imported by anything, but it changes the fingerprint over that
    folder to `1d748267aac67376`.

| | standard | unmet | all |
|---|---|---|---|
| **`compass`** (§8, one run) | **31/60** | **44/60** | **75/120 = 62.5%** |
| `codex` seed 1 (§8) | 27 | 35 | 62 |
| `codex` single runs, seeds 2–10: mean (range) | 26.6 (20–31) | 32.8 (30–38) | 59.3 (52–65) |
| `codex` vote of 3 | 27 | 32 | 59 |
| `codex` vote of 5 | 28 | 33 | 61 |
| `codex` vote of 9 | 28 | 29 | 57 |
| `codex` vote of 10 | 28 | 29 | 57/120 = 47.5% |
| `codex` any of ten correct (an oracle) | 46 | 55 | 101 |

**Planned comparison:** COMPASS against the Codex vote of ten.
- COMPASS wins / losses: 28 / 10.
- Δ +15.0 points (95% CI +5.0 to +24.2).
- McNemar p = 0.005.

**Significant.**

- **At equal budget, COMPASS's lead grows.**
  - The lead goes from +10.8 against one Codex run (§8, p = 0.053) to +15.0 against the vote of
    ten.
  - **Cost:** the ten runs used 96.7M input tokens, 1.03× COMPASS's 94.0M. The median per item
    is 737K against 639K.
  - **Other votes:** against the vote of 3, 27 / 11 (p = 0.014); of 5, 25 / 11 (p = 0.029); of 9,
    28 / 10 (p = 0.005).
  - **By setting:** standard 9 / 6 (p = 0.61), unmet 19 / 4 (p = 0.003). The lead is on unmet
    items, as in §8.
- **Voting does not help Codex on CompLit, and on unmet items it hurts.**
  - **Standard:** the vote of ten gets 28, against a mean of 26.6 for single runs (all ten seeds).
  - **Unmet:** the vote of ten gets 29, against a mean of 33.0 for single runs. Votes of 9 and
    10 do worse than votes of 3 and 5 (32, 33, 29, 29).
  - **The reason is that abstaining is Codex's minority answer.**
    - Across the 600 unmet runs, Codex abstained in 177 (29.5%).
    - 41 of the 60 items had at least one abstaining run, but only 13 had a majority of them.
    - So the vote mostly names a paper. It did so in 42 unmet items, and 31 of those are wrong:
      the winning run named a paper without noting that it misses the constraint.
    - COMPASS's one run abstained in 39 of 60.
  - The plan expected this effect, since Codex's main error is systematic. It came out stronger
    than expected: the vote falls below the single-run mean.
- **Single Codex runs vary.**
  - Seeds 2–10 solved 52 to 65 of 120 (sd 3.9).
  - COMPASS beats every single run, from 20 / 10 (seed 4, p = 0.099) to 31 / 8 (seed 7,
    p < 0.001). Six of the ten are below 0.05, uncorrected.
- **Drift check:**
  - Seed 1 (2026-11-16) solved 62. That is inside the range of seeds 2–10 (2026-11-18) and above
    their mean of 59.3, so there is no sign of drift.
  - If anything, §8's Codex run was a slightly good draw, so §8's +10.8 does not owe anything to
    a weak baseline.
- **Oracle:** at least one Codex run was right on 101 items.
  - COMPASS was wrong on 30 items where some Codex run was right, and right on 4 where none was.
  - So the right answer often appears among Codex's runs, but a single run or a vote does not
    pick it out.
- **Compared with OfficeQA's E5** (OFFICEQA_SETUP.md §7):
  - On OfficeQA, a majority of three Codex runs narrowed COMPASS's lead from +8.2 to +5.5
    (p = 0.29).
  - On CompLit, voting widened the lead. Codex's main error there is systematic, so the majority
    repeats it.

## 10. E4: ablations of v4.1 (pre-registered)

*Plan recorded 2026-11-27 01:13 UTC, before the run started at 01:13:40. Results are added below it.*

- **Why:**
  - CompLit is where COMPASS leads most: +10.8 over `codex` on the test run (§8) and +15.0 over
    Codex at equal budget (§9). It is the only main benchmark besides DataSpace with no ablation.
  - ATTRIBUTION_REPORT.md splits the lead by an approximation: about 7 of the 13 items come from
    the stop gate's re-checks, and the rest were already in the first answers. It cannot say
    whether that rest comes from the design call or from the base layer.
  - OfficeQA's E4 and LOCA's E2e removed one component at a time; neither found a significant
    effect, and neither had an arm with both components off.
- **Data:** the same 120 test items as §8 and §9 (60 standard, 60 unmet).
- **Methods** (`configs/experiments/complit_e4.toml`): one run each, 480 runs, interleaved per item.
  Same settings as §8: concurrency 2 (one shared arXiv throttle), 60-minute wall clock, same prompt
  and tool server. The seed label is 2.
  - **`compass`:** v4.1 again, the same-day reference. It also repeats §8's run.
  - **`compass-nostopgate`:** the stop gate logs every stop but never blocks, so there are no
    verify, commit, settle or withhold blocks. The design call, the cells and the notices are kept.
  - **`compass-noautodesign`:** no design call, so no requirements or coverage tables, and no
    record that the task allows abstaining. The gate still runs, but its verify, commit and settle
    checks have nothing to check, so only the withhold check can fire. The task prompt still
    allows abstaining. This is the same ablation as OfficeQA's E4.
  - **`compass-base`:** both components off (`--mode base`, the same as full with the epistemic
    state and the budget part ablated). What is left is the base layer: context management, the
    compaction prompt, the plain 80% / 95% time notices and the answer view at timeout.
- **Code:**
  - compass/ is v4.1 as in commit 50b9260 (fingerprint `4f589d1862b8e8d0`), with no change since
    (`git diff 50b9260 -- compass/` is empty). It is not changed while the run is in progress.
  - Harness as in commit c549cb3. The CompLit adapter, scorer and tool server are unchanged since
    §8. The rest of the harness differs only by options that are inactive here.
- **Planned comparisons** (all 120 items paired, exact McNemar, Holm over the three; Δ with a
  bootstrap over items):
  1. `compass` vs `compass-nostopgate`: what the gate adds, given the design;
  2. `compass` vs `compass-noautodesign`: what the design call adds, with the gate checks that read
     it;
  3. `compass` vs `compass-base`: what the two components add together.
- **Secondary:**
  - per setting, abstention rates, precision when answered;
  - today's `compass` against §8's (a retest);
  - each arm against §8's `codex` and `codex+anytime` (different day, uncorrected), in particular
    whether `compass-base` alone leads `codex`;
  - gate blocks, and the first-answer-versus-final count of §8 for today's `compass`, set against
    the measured effect of removing the gate;
  - cost.
- **Expectation:**
  - **`compass-nostopgate`:** about 6 points below `compass`, from §8's estimate that the
    re-checks are worth about 7 items, nearly all on unmet.
  - **`compass-noautodesign`:** a larger drop, toward `codex`'s level, since it also loses the
    gate checks that read the design.
  - **`compass-base`:** near `codex`'s level (62 of 120).
  - With one run per arm, a 6-point difference may not reach significance at 120 items. On
    OfficeQA two runs of full COMPASS differed by 3 items.
- **Analysis:** `python3 -m bench.analysis.paired_report results/complit_e4 --planned
  compass:compass-nostopgate,compass:compass-noautodesign,compass:compass-base --strata setting`
  and `python3 -m bench.adapters.complit report results/complit_e4`.
- **Infrastructure rule** (as §8): a run in which every `arxiv_search` call failed is re-run
  without using an attempt. Such re-runs and all transport errors are reported per method.

### E4 results (2026-11-27)

- **Run:** 01:13–10:23 UTC. compass/ unchanged from commit 50b9260. All four arms ran the same
  code (run-record source fingerprint `98d88bc1c4f77d61`).
- **Completion:** all 480 jobs were scored; none was given up, and none needed a second attempt.
  - 3 arXiv outages, where every search in the run failed, were re-run without using an attempt:
    `compass-nostopgate` 2, `compass-base` 1. Their folders are kept.
  - The design call ran in all 240 runs that have it and set the abstention flag in all 240.
- **Analysis:** the two commands above, plus `python3 -m bench.analysis.complit_e4_report` for the
  secondary analyses. Summaries: `results/complit_e4_summary.json` and
  `results/complit_e4_secondary.json`.

| Arm (one run each) | design call | stop gate | standard | unmet | accuracy (95% CI) | median input | median wall |
|---|---|---|---|---|---|---|---|
| **`compass`** | yes | all checks | **35/60** | **41/60** | **63.3% (54–72)** | 565K | 220 s |
| `compass-nostopgate` | yes | none | 31/60 | 31/60 | 51.7% (42–61) | 162K | 67 s |
| `compass-noautodesign` | no | withhold only | 24/60 | 32/60 | 46.7% (38–56) | 80K | 43 s |
| `compass-base` | no | none | 26/60 | 30/60 | 46.7% (38–56) | 72K | 36 s |
| §8's `codex` (2026-11-16) | — | — | 27/60 | 35/60 | 51.7% (42–61) | 66K | 41 s |

The CI is Clopper–Pearson over the 120 items. Median input includes the design call.

**Planned comparisons** (all 120 items, Holm over the three):

| `compass` vs | wins / losses | Δ (95% CI, bootstrap over items) | McNemar p | Holm p |
|---|---|---|---|---|
| `compass-nostopgate` | 24 / 10 | +11.7 (+2.5 to +20.8) | 0.024 | **0.024** |
| `compass-noautodesign` | 34 / 14 | +16.7 (+5.8 to +27.5) | 0.006 | **0.011** |
| `compass-base` | 32 / 12 | +16.7 (+6.7 to +26.7) | 0.004 | **0.011** |

- **All three planned comparisons are significant.** This is the first ablation of v4.1, on any
  benchmark, in which removing a component makes a significant difference.
- **The stop gate is worth about 12 points**, twice the expected 6.
  - The gain is in both settings: 10 / 6 on standard (p = 0.45) and 14 / 4 on unmet (p = 0.031).
    Neither is a planned test.
- **Without the design call, COMPASS's lead is gone.**
  - `compass-noautodesign` and `compass-base` both solved 56, with 15 / 15 discordant items.
  - Without a design, the gate can run only its withhold check. It blocked 7 times in 6 runs.
- **The design call without the gate adds little:** `compass-nostopgate` vs `compass-base` is
  +5.0 (18 / 12, p = 0.36; secondary).
  - So the gain needs both parts: the design call, and the gate that checks the answer against it.
  - This is OfficeQA E4's pattern (§7 of OFFICEQA_SETUP.md), now with significant differences.
- **The base layer alone does not lead `codex`.** `compass-base` vs §8's `codex`: 56 vs 62, −5.0
  (16 / 22, p = 0.42; different day, uncorrected).
- **Retest:** today's `compass` solved 76 against §8's 75 (15 / 14, p = 1.00). Standard was 35 vs
  31, unmet 41 vs 44. Against §8's `codex`: +11.7 (27 / 13, p = 0.038); against §8's
  `codex+anytime`: +14.2 (28 / 11, p = 0.009). Both are uncorrected, from a different day.
- **Against the expectation:**
  - `compass-nostopgate` was expected about 6 points below. It came out 11.7 below.
  - `compass-noautodesign` was expected to fall toward `codex`. It fell to 56, below `codex`'s 62,
    though not significantly.
  - `compass-base` was expected near `codex`. It came out 6 items below, within the noise.

**What the gate changes** (`bench.adapters.complit report`):

| Arm | standard: answered | precision when answered | read the gold paper | unmet: abstained | read the near-miss |
|---|---|---|---|---|---|
| `compass` | 70.0% | 83.3% | 71.7% | 61.7% | 86.7% |
| `compass-nostopgate` | 78.3% | 66.0% | 51.7% | 38.3% | 75.0% |
| `compass-noautodesign` | 80.0% | 50.0% | 41.7% | 30.0% | 63.3% |
| `compass-base` | 71.7% | 60.5% | 43.3% | 28.3% | 68.3% |

- **Blocks in `compass`:** verify 91, commit 75, settle 48, withhold 2. All 120 runs had at least
  one block, and the median run tried to stop 3 times. §8 had 91, 79, 41 and 4, with 119 runs
  blocked.
- **On standard, the gate's verify check makes the agent read before it commits.**
  - With the gate, the agent read the gold paper in 72% of items; without it, in 52%.
  - It answered a little less often (70% vs 78%), and its answers were more often right (83% vs
    66%).
- **On unmet, the commit check makes the agent search before it abstains,** and the verify
  check makes it check a candidate before naming it. It read the near-miss paper in 87% of items
  (75% without the gate) and abstained in 62% (38%).

**First answer against final answer** (`compass`: the first answer each run tried to stop with,
scored by the CompLit scorer):
- Today: standard 10 wrong → right, 3 right → wrong; unmet 11 and 4. Net +14.
- §8, re-scored by the same script: standard 3 and 4; unmet 12 and 4. Net +7, as §8 reported.
- **As a stand-in for the run without the gate, the first answer is right in total but not per
  item.**
  - Today's first answers would have scored 62, exactly `compass-nostopgate`'s 62.
  - But they differ on 30 of 120 items (15 each way). Two runs of full COMPASS, today and §8,
    differ on 29.
- So §8's estimate, that the re-checks are worth about 7 items, was half what the ablation
  measures today. The difference is on standard (net −1 in §8, +7 today), and one run per day
  cannot tell whether that is a change between days or chance.
- `compass-nostopgate` stopped exactly once in each of its 120 runs, and its logged stop scores as
  its final answer in all 120. So the logged message is the answer that gets scored.

**Cost:**

| Arm | median input | total input | uncached input | output | tool calls | median wall |
|---|---|---|---|---|---|---|
| `compass` | 565K | 84.6M | 15.2M | 0.67M | 2,274 | 220 s |
| `compass-nostopgate` | 162K | 24.0M | 4.7M | 0.15M | 794 | 67 s |
| `compass-noautodesign` | 80K | 16.2M | 3.7M | 0.09M | 730 | 43 s |
| `compass-base` | 72K | 10.6M | 2.7M | 0.06M | 566 | 36 s |
| §8's `codex` | 66K | 9.7M | 2.6M | 0.06M | 550 | 41 s |

- **Most of COMPASS's cost on CompLit is the gate's re-checks:** 3.5× the input of the arm without
  the gate, and 2.9× its tool calls.
- **The design call and the work it prompts** cost about 2.3× the input of the base layer.
- §9 already tested full COMPASS against Codex given the same budget (+15.0 points).

**arXiv transport errors in scored runs** (partial failures, below the outage rule), all on unmet:
- `compass`: 32 errors in 2,274 calls (1.4%), in 6 runs.
- `compass-nostopgate`: 12 in 794 (1.5%), in 3 runs.
- `compass-noautodesign`: 18 in 730 (2.5%), in 5 runs.
- `compass-base`: 4 in 566 (0.7%), in 2 runs.
- The runs with an error were right in 14 of 16.

**Caveats:**
- One run per arm, on one day. The gate's interval is wide (+2.5 to +20.8 points).
- Removing the design call also removes the gate's verify, commit and settle checks, which read
  the design. So the design call's own effect, without the gate, is measured only through
  `compass-nostopgate` vs `compass-base`, a secondary comparison.
- The comparisons with §8's `codex` are across days, and are uncorrected.
