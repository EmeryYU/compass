# COMPASS — Implementation and Experiment Plan

**COMPASS** stands for *COverage-Mapped Planning with Anytime Sufficiency and Sharding*. Like
ADAPT, it keeps **Codex CLI 0.159 as the host harness, unchanged**, and replaces only the
**context-management layer** underneath it. ADAPT answers "how should what I already know be
organized?" COMPASS answers "what do I know, what am I still missing, and is it worth
continuing to look?" It keeps those answers in the same task data structure that holds the
values.

*Name update (2026-11-23): the final version keeps the name COMPASS, now expanded as
**COverage-Mapped Planning with Answer-Sufficiency Stopping**. "Coverage-Mapped Planning" is the
epistemic state (C1); "Answer-Sufficiency Stopping" is the stop-time check (C4). Sharding (C5, C6)
was never built, and C4's time-based "anytime" finalization never fired in a test run, because no
run came near its time limit. The code package, the method IDs and the v4.1 fingerprint keep the
name `compass`.*

This document was written as the plan, before any code. The plan text below is kept as
written. Status notes in italics were added to the experiment table (§4.5) and the phase table
(§6) as the work finished, and §8 now records how each decision turned out. Items marked
**[verify P0]** were assumptions; Phase 0 checked them (PHASE0_REPORT.md).

**Status on 2026-11-19: the experiments are finished.**

- **Final version: v4.1**, which is the base, C1 and C4 (`compass/` fingerprint
  `4f589d1862b8e8d0`, available at commit `2db5a60`). [README.md](README.md) summarizes its results.
- **Not adopted:** variants built on v4.1 after its test runs gave no significant gain over it,
  so they are not on `main`:
  - C2 and C3: three dev rounds on OfficeQA (OFFICEQA_SETUP.md §8.3), and a pre-registered test
    on DataSpace (DATASPACE_SETUP.md §8).
  - A reconciliation of two v4.1 runs: a pre-registered test on OfficeQA (OFFICEQA_SETUP.md §9).
- **Not built:** C5, C6 and C7. So E6, which needs C7, was not run. The name's "Sharding" no
  longer described the system, so the name was expanded anew on 2026-11-23 (note above).
- **Benchmarks:**
  - **Run:** LOCA, OfficeQA Pro (standing in for FQ, as §8 item 5 planned), CompLit, and DataSpace,
    which was added on 2026-11-17.
  - **Not run, for lack of data or keys (§8, items 4 and 5):** FQ, WC, WANDR, WebChoreArena and
    DeepSearchQA.
  - WideSearch was dropped on 2026-11-13.
- **Baselines added afterwards (2026-11-20):** CLM and Scroll, the ADAPT paper's academic
  baselines, on all four test splits ([BASELINES_REPORT.md](BASELINES_REPORT.md); not
  pre-registered). v4.1 leads both on every benchmark.
- **Gaps filled (2026-11-25):**
  - ADAPT on LOCA's 130 environments (E2f, 71/130; v4.1 leads by +12.3 points, p = 0.009) and on
    DataSpace (27/90), and `codex+anytime` on DataSpace (29/90). Not pre-registered
    (E2_REPORT.md E2f, DATASPACE_SETUP.md §10).
  - Equal budget on DataSpace (pre-registered E5, a Codex majority of 3 at 1.04× v4.1's tokens):
    v4.1 33 against 28 of 90, sign test p = 0.18 (DATASPACE_SETUP.md §11).
  - Equal budget on LOCA (pre-registered E2g, Codex re-checking its work in the same session up to
    0.97× v4.1's tokens): v4.1 87 against 81 of 130, p = 0.35 (E2_REPORT.md). What is left of the
    lead is at 256K.
  - So when Codex gets about v4.1's token budget, v4.1 still leads on all four benchmarks, but
    significantly only on CompLit.
- **CompLit ablation (2026-11-27, pre-registered E4, COMPLIT_SETUP.md §10):** v4.1 solved
  76/120, without the stop gate 62, without the design call 56, and with both off (the base layer
  only) 56. All three differences are significant (Holm p = 0.024, 0.011, 0.011). The gain needs
  both the design call and the gate that checks against it. The base layer alone does not lead
  `codex` (56 against 62, different day).
- **What did not get tested:** no run came near the wall clock, so C4's time-based
  finalization was never exercised (ATTRIBUTION_REPORT.md).

---

## 0. Summary

| | |
|---|---|
| Host harness | Codex CLI 0.159.0 (commit `687a119f`). Production Codex and COMPASS use the **official, unpatched** `@openai/codex@0.159.0` that we install ourselves; ADAPT uses the copy bundled in `ours` |
| Backbone | `gpt-6-luna`, medium reasoning effort, for every method and every internal LLM call made on the agent's behalf |
| Working-context budget | 48K tokens (compaction trigger); tool-output cap 10K tokens; 1 h timeout (3 h for WANDR) |
| Baselines (required) | **Production Codex**, set up from scratch by our own runner (`bench/codexrun`, §4.1.1), and **ADAPT** (`ours run`; `ours` is the ADAPT runner) |
| Baselines (optional) | Codex without code-only mode; Scroll; CLM, if time permits (the ADAPT paper's set) |
| Core claims to test | (1) Stopping and committing driven by epistemic state beats heuristic stopping and committing. (2) The gains come from the epistemic state itself, not from parallelism or the fallback answer. (3) COMPASS does not regress on small or easy tasks. |
| Deliverables | the `compass` package and runner, the `bench/` harness with adapters and scorers, experiment configs, result tables and plots, and a paper-style write-up |

---

## 1. What already exists locally (verified)

| Fact | Evidence |
|---|---|
| `ours` is installed at version `2026.11.09-166c433f` and auto-updates at most once a day | `~/.ours/current`, `ours versions` |
| `ours` is the ADAPT runner: `ours run --model … --context-window 48000 --lane subscription --prompt … --seed … --runs-root runs` runs one task with ADAPT. It is **not** used for the production-Codex baseline, which we build ourselves (§4.1.1) | `OURS_README.md`, `ours run --help` |
| The bundled Codex is 0.159.0, built from `rust-v0.159.0`, with one patch: `CODEX_CODE_MODE_STORE_LOAD=0` removes the code-mode `store()`/`load()` functions | `~/.ours/current/LICENSES/codex/CHANGES` |
| The runner is a compiled Python 3.12 binary (Nuitka) with modules `agent_context_manager` and `task_agents`. **No ADAPT source is available** | `~/.ours/current/lib/` |
| The installed ADAPT differs from the paper's CDI (`ls`/`ref`/`save`/`declare_objective`). It keeps data structures as `data_structures/<name>.jsonl` plus Frictionless descriptors (`ctx:kind` ∈ list/table/map/tree/graph, `ctx:ref` references). It validates them after every tool call, optionally runs pytest checks (Linux only), and keeps full tool results under `trace/` | `lib/agent_context_manager/instruction.md`, `~/.ours/current/README.md` |
| Run layout: `result/answer.txt`, `workspace/`, `trace/`, `requests/`, `workspace.git/`, `run.json` (status ∈ completed/failed/usage_limit/timeout/sandbox_unavailable/error) | `~/.ours/current/README.md` |
| `gpt-6-luna` ships in Codex 0.159's bundled model list: 272K context window, `tool_mode: code_mode_only`, 10K-token truncation | `lib/task_agents/codex/.../models.json`, `~/.codex/models_cache.json` |
| Codex 0.159 has the extension points COMPASS needs: config keys `model_context_window`, `model_auto_compact_token_limit`, `tool_output_token_limit`, `compact_prompt` / `experimental_compact_prompt_file`, `developer_instructions`; hook events `pre_tool_use`, `post_tool_use`, `pre_compact`, `post_compact`, `session_start`, `session_end`, `user_prompt_submit`, `subagent_start`, `subagent_stop`, `stop` (with `decision`, `additionalContext`, `stop_hook_active`); `codex exec --json`, `codex exec resume`, `codex exec fork`, `--output-schema`; MCP servers | strings in the 0.159 binary, `codex exec --help`, `codex features list` **[verify P0 semantics against the source at 687a119f]** |
| The only builds are for **macOS on Apple silicon**, so the ADAPT baseline must run on a Mac. To keep wall-clock limits comparable, all methods run on the same machine class | `OURS_README.md` |

**Consequence:** COMPASS cannot be a patch on ADAPT's code. Unless the ADAPT authors grant source
access (see §8), COMPASS re-implements an **ADAPT-equivalent base** (lossless store, typed
classes, addressing, file-based data structures in ADAPT's own on-disk convention) and adds the
COMPASS components on top. Using the same on-disk convention keeps the representation
comparable and makes the ablation "COMPASS without epistemic state ≈ ADAPT-style" meaningful.

---

## 2. Design recap: ADAPT's weak spots → COMPASS components

| ADAPT weak spot (paper) | Diagnosis | COMPASS component |
|---|---|---|
| FQ: 20.0 vs Codex 24.3; 13 of 25 runs withhold an answer; 926K vs 239K input tokens | An empty cell is ambiguous (not looked at / looked at but absent / conflicting), so "done" cannot be computed. Profiling is structural only (`text: str`), so navigating 36M tokens degrades to sequential reading. Values in different units or periods pile up unreconciled. | **C1** epistemic-state cells; **C2** corpus-side views + coverage ledger; **C3** normalization and reconciliation |
| WANDR ≥1K: lead shrinks to 7.2 vs 6.6; 27% of runs are cut off by the 3 h limit | Per-record marginal cost is high (LLM naming, per-record file operations, compaction churn). The structure is a passive store, not a scheduler. No answer exists at any time before the end. | **C4** budget-aware anytime finalization; **C5** structure-driven sharding; **C6** amortized per-record cost |
| LOCA 8K (85.7 vs 92.9) and 128K (both ablations beat the full system) | Indirection overhead on small data; always-on components interfere with each other | **C7** adaptive gating |

The innovation claims are C1, the structure acting as the control plane (C1 drives C4 and C5),
and two-sided design (C2: views over the corpus plus a coverage ledger linked to deliverable
cells). C3, C5, C6 and C7 are engineering support and are presented that way.

---

## 3. System design

### 3.1 How COMPASS plugs into Codex (the host harness is untouched)

> **Updated after Phase 0 ([PHASE0_REPORT.md](PHASE0_REPORT.md)).** COMPASS uses ADAPT's own
> seam: `developer_instructions` + a **localhost Responses-API model provider (the COMPASS
> proxy)** + an **MCP relay** around each task server, with hooks on top. The proxy is
> required, not a fallback: with the built-in OpenAI provider, a ChatGPT login compacts
> remotely and ignores `compact_prompt`. Post-compaction injection uses a
> `SessionStart:compact` hook or the proxy, not `PostCompact`. All methods run on one
> **frozen** copy of the `gpt-6-luna` model info (§4.1.1).
>
> COMPASS is built on the **same runner core as the production-Codex baseline**
> (`bench/codexrun`) and the same official binary. So "production Codex" and "COMPASS" differ
> only in the context-management layer that COMPASS adds: proxy provider, MCP relay, hooks,
> developer instructions and the CDI+ server.

As with ADAPT, the harness records completed rounds and delegates "what the next working
context looks like" to the context manager. COMPASS reaches the context only through Codex's
public extension points. Codex itself is not modified.

| Codex extension point | COMPASS use |
|---|---|
| Per-run `CODEX_HOME/config.toml` | **exactly `codexrun`'s production config** (§4.1.1), plus the COMPASS additions: `model_provider` (the proxy), `developer_instructions`, `compact_prompt`, `[hooks]` (with `--dangerously-bypass-hook-trust`), and the CDI+ server and relay in place of the raw task servers. Compaction threshold stays at 0.9 × 48K = 43.2K, the same as the other methods |
| `developer_instructions` | COMPASS instructions (CDI+ usage, the meaning of each epistemic state, the commit policy) |
| `compact_prompt` | COMPASS compaction instructions: keep objectives, structure handles, open gaps and budget state. This mirrors ADAPT's "default compaction procedure with modified compaction instructions." |
| MCP server `compass` (stdio) | the CDI+ operations (§3.4). In code-only mode they are async functions in the agent's JS programs, so only printed output enters the context |
| MCP proxy `compass-tools` that wraps every task tool server | stores each **full** tool result before Codex truncates it, assigns a deterministic address, profiles it, segments it into the corpus views (C2), and adds a one-line address header to the returned result |
| Hook `post_tool_use` | ADAPT-style validator after every call (descriptor and epistemic invariants), the budget banner, and `request_finalization` messages at 80% and 95% (via `additionalContext`) |
| Hook `pre_compact` / `post_compact` | persistence callback ("record outstanding findings now"); after compaction, inject a **state digest** (coverage %, top-k gaps, budget, structure handles) |
| Hook `stop` | finalization gate: block a premature stop when required cells remain non-terminal and the yield is still positive; block a withheld answer and ask for a best-effort answer annotated from the epistemic state. Capped at 3 blocks per run to avoid loops |
| Runner (outside Codex) | wall-clock and token budget clock; on timeout, renders the **answer view** to `result/answer.txt`; spawns shard workers (each a separate `codex exec` session with its own 48K context); resumes with `continue` when a turn ends with a question (as in the paper) |
| Code-mode `store()`/`load()` | the official binary keeps them, as shipped, for both production Codex and COMPASS, so the host binary is identical. COMPASS's instructions route persistence through CDI+. (ADAPT removes them with its patched binary, `CODEX_CODE_MODE_STORE_LOAD=0`; a COMPASS variant on that binary is optional) |

**[verify P0]**: (a) the exact hook I/O protocol and whether `post_tool_use` sees the untruncated
tool response; (b) whether exec/shell output can be captured in full (hook payload or
`exec --json` events), or whether only MCP task-tool results can; (c) the largest MCP result
that reaches a code-mode program without truncation; (d) whether a `stop`-hook block continues
the same turn in `codex exec`; (e) the token counts reported in `exec --json`.

### 3.2 Proposed package layout

This tree records the layout proposed before implementation. See the [README](README.md#repository-layout)
for the current repository layout.

```
Project/
  compass/                         # COMPASS context manager (CCM) + runner, Python 3.12
    cli.py                         # `compass run …`: same flags as `codexrun run` (+ --workers, --ablate, --gate)
    runner/                        # thin layer on bench/codexrun: adds proxy provider, relay, hooks, instructions
      layer_config.py              # COMPASS additions to codexrun's config.toml (model_provider, hooks, MCP)
      proxy.py                     # localhost Responses-API provider: compaction prompt, state digest, per-step usage
      budget_clock.py              # wall-clock + token accounting (agent, CCM, workers)
      finalize.py                  # timeout → render answer view → result/answer.txt
    store/                         # ADAPT-equivalent base
      blobstore.py                 # content-addressed full tool results (sha256) under trace/
      catalog.py                   # SQLite: objects, classes (monotone type widening), addresses, provenance
      profiler.py                  # fields/types, cardinalities, token estimates (tiktoken), categorical counts
      naming.py                    # deterministic IDs at write; lazy, batched LLM semantic names (C6)
    corpus/                        # C2
      segmenters/                  # sec_filing.py, pdf_pages.py, html.py, markdown.py, generic.py
      annotate.py                  # entities, periods, units/scales, line items (regex + batched LLM)
      views.py                     # input-side views in DuckDB; query(view, predicate); FTS5/BM25 over segments
      coverage.py                  # coverage ledger: (segment × target cell) inspected, with result hit/miss
    structures/                    # C1
      descriptor.py                # Frictionless descriptor + ADAPT's ctx:kind/ctx:ref + COMPASS ctx:epistemic
      cells.py                     # epistemic state machine and invariants
      design.py                    # declare_objective → design/adapt structures, mark required cells + weights
      validator.py                 # per-call checks (schema + epistemic invariants + scope ⊆ ledger)
      answer_view.py               # renders the deliverable at any time; per-benchmark formatters
    reconcile/                     # C3
      normalize.py                 # shadow fields: unit, currency, scale, fiscal period, restated flag
      rules.py                     # resolution rules (latest restatement > original; audited > narrative; primary > secondary)
    control/                       # C4
      budget.py                    # budget(): remaining time/tokens, weighted coverage, marginal yield (EWMA)
      stopping.py                  # completion predicate, stop rules, stop-hook gate
    shards/                        # C5
      frontier.py                  # priority = expected contribution / expected cost; BFS over upper levels first
      coordinator.py               # spawns N worker Codex sessions; claim_shard / merge
      entity_resolution.py         # canonical key → fuzzy (rapidfuzz) → batched LLM adjudication
    amortize/                      # C6
      wrapper_induction.py         # induce an extraction program from a few LLM-labeled pages; sample-validate; fall back
    gating/gate.py                 # C7: chooses passthrough / lite / full and whether shards are on
    mcp/cdi_server.py              # MCP server exposing CDI+
    mcp/tool_proxy.py              # MCP proxy wrapping the task tool servers
    hooks/                         # post_tool_use.py, pre_compact.py, post_compact.py, stop.py
    llm.py                         # internal LLM client (API lane or `codex exec --ephemeral --output-schema`), token-metered
    prompts/                       # instruction.md, compact.md, design.md, naming.md, er.md, induce.md, finalize_{80,95}.md
  vendor/codex-0.159.0/            # official @openai/codex@0.159.0 (npm), unpatched
  bench/                           # shared evaluation harness (all methods)
    codexrun/                      # production-Codex baseline runner, built from scratch (§4.1.1)
      cli.py                       # `codexrun run --model … --context-window … --prompt … --seed … --mcp-servers …`
      config.py                    # per-run CODEX_HOME + production config.toml + frozen model catalog
      driver.py                    # `codex exec --json`, watchdog, resume "continue", fork for anytime probes
      mcp_log_relay.py             # transparent stdio relay: forwards unchanged, logs full results
      record.py                    # rollout + exec.jsonl → run.json / trace/ in ours's schema
    core/  task.py  methods.py  launcher.py  scheduler.py  webcache.py
    tools/ web_mcp/  corpus_mcp/   # one shared search/fetch server; one shared local-corpus server
    adapters/ loca/ sliders/ officeqa/ complit/ webchore/ wandr/ widesearch/ deepsearchqa/
    metrics/ analysis/
  configs/experiments/*.yaml       # one file per experiment (methods × benchmark × seeds × budgets)
  tests/                           # unit + integration (mock MCP tools, offline)
```

Planned dependencies: `mcp` (Python SDK), `duckdb`, `rapidfuzz`, `tiktoken`, `pydantic`,
`selectolax`/`trafilatura` (HTML), `pdfplumber` (PDF tables), `httpx`, `pytest`.

### 3.3 Run lifecycle (`compass run`)

1. **Prepare** the run folder in `ours`'s layout, plus `compass/` (store.sqlite, views.duckdb, ledger).
2. **Gate (C7), pre-flight.** Look at the task prompt, the seed volume, and any stated record
   target to pick `passthrough`, `lite` or `full`, and whether shards are on. The CDI+ server is
   always registered, but in passthrough mode the instructions do not advertise it.
3. **Configure Codex** (§3.1) and launch `codex exec --json` in `workspace/`.
4. **During the run**:
   - the tool proxy stores every full result, profiles it and segments it into views;
   - `post_tool_use` validates, updates the budget, and may **escalate** the gate one way
     (passthrough → lite → full) by injecting instructions, for example once observed
     environment volume exceeds 0.5 × the working budget;
   - CDI+ calls update the structures, cells and ledger; the answer view is re-rendered after every write.
5. **Shards (C5)**, when enabled: once the top levels of the hierarchy are seeded, the
   coordinator (the main agent) calls `plan_shards()`. The runner then spawns N workers
   (default 4) that loop `claim_shard → research → merge`. The main agent sees only coverage
   statistics.
6. **Finalization (C4)**: soft request at 80% of wall-clock, hard request at 95%; the `stop`
   gate; at the hard deadline the runner kills Codex and writes the rendered answer view.
   `run.json` records `status=timeout` and `answer_source=answer_view`.
7. **Record** tokens split by agent / CCM / workers, the wall-clock breakdown, and the git
   history of the workspace.

### 3.4 CDI+ (the interface the agent sees)

ADAPT-equivalent base (kept for comparability): `ls(address)`, `ref(address)` (fields, indexed
entries, text ranges), `save(key, value, metadata)`, `declare_objective(objective)`, and the
callback `request_persistence`.

COMPASS additions:

| Operation | Direction | Contract |
|---|---|---|
| `query(view, predicate, limit=50)` | agent → CCM | Content-based retrieval over a corpus view. `predicate` is a small filter dict or a DuckDB WHERE fragment, and `text_match` does BM25 over segments. Returns rows, the total count, and an address for the full result set. **Logs coverage** for the matched segments. |
| `mark(address, status, scope=None, candidates=None, sources=None)` | agent → CCM | Sets the epistemic state of a cell, row or node. The same effect is available through file edits to the `_state` sidecar; the validator enforces the invariants either way. |
| `budget()` | agent → CCM | Remaining time and tokens, weighted coverage of required cells, marginal yield over the last 10 min, the top-k gaps ranked by value/cost, and the current recommendation (continue / converge / finalize). |
| `gaps(k=20)` | agent → CCM | Required non-terminal cells ranked by priority, with their scopes so far. |
| `plan_shards(strategy)` / `claim_shard()` / `merge(rows)` | coordinator/worker → CCM | Splits the frontier into shards, leases them (with a time-to-live), and writes back transactionally through entity resolution. A conflicting value becomes `CONFLICTING`, never an overwrite. |
| `request_finalization(answer_view, gaps)` | CCM → agent | Fired by the budget at 80% and 95%, and by the stop gate. |

### 3.5 Data model

- **Objects** (ADAPT base): `objects(id, address, class_id, blob_sha, call_id, tool, args, ts,
  tokens, profile, semantic_name, name_status)`; `classes(id, name, widened_schema)`.
- **Segments** (C2): `segments(id, object_id, kind{section,table,page,paragraph}, path,
  char_range, tokens, annotations{entities, periods, units, scale, line_items})`, with an FTS5 index.
- **Views** (C2): DuckDB tables designed per task, for example
  `fin_facts(doc, company, period, line_item, value, unit, scale, restated, segment_id)` and
  `sections(doc, company, item, period, tokens, segment_id)`.
- **Structures** (C1): `data_structures/<name>.jsonl` + `<name>.resource.json`, as in ADAPT,
  extended with `"ctx:epistemic": true` and per-field `"ctx:required"` and `"ctx:weight"`. The
  state of each cell lives in a reserved `_state` object per row:

  ```json
  {"company":"ACME","fy":2023,"rd_expense":1.18e9,
   "_state":{"rd_expense":{"status":"RESOLVED","rule":"latest_restatement",
     "candidates":[{"v":1.20e9,"unit":"USD","src":"ref:seg/10K_FY23#Item8","kind":"original"},
                   {"v":1.18e9,"unit":"USD","src":"ref:seg/10K_FY24#Item8","kind":"restated"}],
     "scope":{"10K_FY23":["Item7","Item8"],"10K_FY24":["Item8"]}}}}
  ```
- **Epistemic states and invariants:** `UNEXPLORED → SEARCHED(scope) → {FOUND, ABSENT(scope),
  CONFLICTING(candidates)}`; `FOUND →(second independent source) CORROBORATED`;
  `CONFLICTING →(rule or adjudication) RESOLVED(rule)`. The validator enforces: every non-UNEXPLORED
  state has a scope; the scope of an `ABSENT` cell must be a subset of the ledger entries for
  that cell (you cannot claim "not there" for segments never inspected); `FOUND` and
  `CORROBORATED` need source references (`ref:` to a segment or trace call); `CORROBORATED`
  needs two distinct source documents.
- **Terminal** = `CORROBORATED ∪ RESOLVED ∪ ABSENT(scope ≠ ∅) ∪ FOUND` (when the objective does
  not require corroboration).
- **Coverage ledger:** `coverage(segment_id, target, call_id, result{hit,miss}, ts)`, filled by
  `query`, `ref` (with ranges), and reads through the tool proxy.
- **Frontier:** `frontier(item, structure, key, level, priority, est_cost, status{open, leased, done}, shard, worker, lease_expiry)`.

### 3.6 Components: what gets built, defaults, and ablation switches

Every component has a `--ablate` switch, so ablations run as configurations rather than as code forks.

**C1 Epistemic-state cells** (`--ablate epistemic`: no `_state`, no `mark`, and completion falls back to the agent's own judgment)
- `declare_objective` asks the LLM, through `design.md`, for a structure design and returns
  (a) the descriptors, (b) which cells are required and their weights, and (c) whether
  corroboration is required. Example: WANDR's target n × m × k comes from the task's key hierarchy.
- Completion predicate: every required cell is terminal. Weighted coverage
  `Σ w·1[terminal] / Σ w` feeds `budget()`.
- Answers are annotated per item: `CORROBORATED`/`RESOLVED` = high, `FOUND` = medium, and
  `ABSENT(scope)` is stated explicitly ("not disclosed in FY22–24 10-K Items 7/8"). The formatter
  strips or keeps annotations depending on what each scorer accepts.

**C2 Corpus-side views + coverage ledger** (`--ablate views`)
- Segmenters: SEC 10-Q/10-K filings (FQ uses the latest 10-Q of each company: Part/Item
  headings, financial statements, HTML/Markdown tables with "in millions/thousands" scale
  detection, current vs prior-period columns); Treasury Bulletin TXT (OfficeQA: bulletin
  issue, page, table codes, period columns); web pages (heading tree, tables, lists).
- Annotation: regex first (periods, currencies, scales); a batched LLM pass only for table
  headers and line-item canonicalization.
- **Fairness rule:** views over a fixed corpus may be precomputed only if they are
  task-agnostic (built without seeing any questions). Their one-time cost is reported, and a
  variant that builds views lazily inside each run's budget is also evaluated.

**C3 Normalization and reconciliation** (`--ablate reconcile`)
- Raw values are never modified. Shadow fields `_norm.{value, unit, currency, scale, period, restated}`.
- Rule order: latest restatement > original; audited statements > MD&A narrative > press release;
  primary source > aggregator; for the web, the more recent dated source wins when the field is
  time-varying. A conflict no rule resolves becomes an explicit gap that `gaps()` reports.
- **Status (2026-11-17):** C2 and C3 as specified above were built for OfficeQA (branch `c2c3`) and gave no gain on dev (OFFICEQA_SETUP.md §8.3), so no frozen version includes them. Reconciliation is realized instead at the level of whole derivations: when two independent runs disagree, a reconciliation run checks the points where their C1 records diverge (`compass@v4.1+adj`, `bench/core/corroborate.py`, §8.4). It applies only to tasks with one comparable final answer. **Final (2026-11-18):** neither is in the final version. A second C2/C3, built for DataSpace workspaces, gave no gain on test (DATASPACE_SETUP.md §8). Main keeps v4.1. The DataSpace C2/C3 and corroboration code is on branch `c2c3-dataspace`.

**C4 Budget-aware anytime finalization** (`--ablate budget`: no `budget()`, no 80%/95% requests,
no stop gate; the timeout fallback is kept unless `--ablate anytime`)
- Marginal yield is an EWMA of the change in weighted coverage per minute over 10 min.
- Stop when any of these holds: all required cells are terminal; `yield × remaining < finalize_cost`
  (the estimate of finalize_cost is calibrated on the dev split); 95% of time used.
- Default policy is "never withhold": always answer, with confidence derived from the epistemic
  state. The **exception is benchmarks that reward abstention** (CompLit, TREK), where
  `ABSENT(scope)` over a scope that covers the constraints maps to a principled abstention.
  The threshold is calibrated per benchmark on the dev split.

**C5 Structure-driven sharding** (`--ablate shards`, or `--workers 1`)
- The frontier is the set of UNEXPLORED entities and cells, ranked by expected contribution to
  the metric divided by expected cost. Upper hierarchy levels are filled breadth-first, so one
  subtree cannot use up the budget.
- Shards are cut by hierarchy node, category or region; workers lease them with a TTL. `merge`
  runs entity resolution: canonical key (casefold, legal-suffix strip, URL canonicalization) →
  rapidfuzz `token_set_ratio ≥ 92` within the same parent → batched LLM adjudication for the
  80–92 band.
- **Fairness:** compare at equal total tokens and wall-clock (§4.2), and include a baseline
  variant with Codex's own multi-agent delegation turned on.

**C6 Amortized per-record cost** (`--ablate amortize`)
- Deterministic IDs at write time (`$.<Class>.<slug(arg)>_<hash6>`); semantic names only lazily,
  batched per `ls` page and cached.
- Wrapper induction: once 5 or more objects from the same template map to the same structure,
  the LLM labels 3 of them, writes an extractor (CSS/regex/Python), and the extractor must hit
  at least 90% on the labeled set. It then runs on the rest; a 10% random sample is checked by
  the LLM; above 15% mismatch it falls back.
- Batched `merge` and batched structure writes instead of per-record file operations.

**C7 Adaptive gating** (`--gate {auto, passthrough, lite, full}`; the ablation is `--gate full`)
- Signals: environment volume V (observed tool-result tokens and seed tokens) relative to the
  budget B = 48K; the horizon H (a stated record target, or an LLM estimate from the prompt).
- `passthrough` (V < 2B and H small): silent storage and the stop gate's "never withhold" only.
  `lite`: + `ls/ref/query/budget` and anytime. `full`: everything, with shards when the target
  is ≥ 200 records and the wall-clock ≥ 1 h.
- Thresholds are tuned on the dev split only (LOCA dev tasks at 8K/16K/128K) and frozen before test.

### 3.7 Internal LLM calls and accounting

The design, naming, annotation, ER adjudication and wrapper-induction calls all go through
`compass/llm.py`. They use `gpt-6-luna` (reasoning effort low for naming/ER/annotation, medium
for design), through the API lane if a key is available, and otherwise through
`codex exec --ephemeral --output-schema` on the subscription. **Every token counts toward the
method's totals** in `run.json` (`usage.agent`, `usage.ccm`, `usage.workers`), and the time
spent counts toward the wall-clock breakdown. ADAPT's ACM makes LLM calls too; whether its
reported usage includes them is **[verify P0 from run.json]**.

---

## 4. Experimental setup (modelled on ADAPT §3 and Appendix C)

### 4.1 Methods

| ID | Method | How it runs |
|---|---|---|
| `codex` | Production Codex (customer-facing default; code-only mode on, as `gpt-6-luna` ships) | `codexrun run` (§4.1.1) |
| `adapt` | ADAPT, stock `ours` build `2026.11.09-166c433f` (pinned), no `--model-info-dir` (it then uses the backend-served `gpt-6-luna` entry, identical to `model_info/gpt-6-luna.json`) | `ours run --model gpt-6-luna --reasoning-effort medium --context-window 48000 --lane subscription …` |
| `compass` | COMPASS, `--gate auto --workers 4` | `compass run` (= `codexrun` + the COMPASS layer) |
| `codex-nocode` *(optional)* | Codex with code-only mode off | `codexrun run` with the frozen model info edited to `tool_mode` ≠ `code_mode_only` |
| `codex+anytime`, `adapt+anytime` | **Control 1**: baseline + forced answer + timeout answer (the "anytime shell") | the same prompt suffix ("always give a best-effort answer") for both. At the deadline: `codexrun` forks the session (`codex exec fork` → "answer now"); for ADAPT, a follow-up in the same session if `ours` allows it, otherwise an answer rendered from its `data_structures/`. All methods get the same 5 min grace window **[verify P1 what `ours` exposes]** |
| `codex+multiagent` | fairness control for C5 | `codexrun run --enable-multi-agent` |
| `compass−epistemic` | **Control 2**: sharding + anytime kept, epistemic state removed | `--ablate epistemic` |
| `compass−{views, reconcile, budget, shards, amortize}`, `compass gate=full` | per-component ablations | `--ablate …` |

Pin every batch: `ours use 2026.11.09-166c433f` (it otherwise auto-updates daily), record the
`code` commit from each `run.json`, and record the official Codex binary's sha256 in each
`codexrun` run.

#### 4.1.1 Production Codex baseline, set up from scratch (`bench/codexrun`)

`codexrun` is our own minimal runner around the **official** Codex CLI. It reproduces what a
customer gets from `codex exec` on a ChatGPT plan, plus only the experiment controls that the
ADAPT paper fixes for every method. It shares nothing with `ours`.

1. **Install.** `npm install --prefix vendor/codex-0.159.0 @openai/codex@0.159.0` (available on
   npm). The runner refuses to start unless `codex --version` is `codex-cli 0.159.0`, and it
   records the binary's sha256. No patches.
2. **Auth.** Run `codex login` once (ChatGPT plan, `~/.codex/auth.json`). Each run gets a fresh
   `CODEX_HOME` under its run folder, with `auth.json` symlinked (so token refreshes are
   shared) and `cli_auth_credentials_store = "file"`.
3. **Per-run `config.toml`.** Codex defaults, except for these experiment controls:

   ```toml
   model = "gpt-6-luna"
   model_reasoning_effort = "medium"
   model_context_window = 48000          # 48K working budget → auto-compaction at 0.9× = 43.2K
   model_catalog_json = "<run>/codex_home/model_catalog.json"   # frozen model info (step 4)
   sandbox_mode = "workspace-write"
   approval_policy = "never"
   web_search = "disabled"               # task tools come from the shared MCP servers instead
   check_for_update_on_startup = false
   project_doc_max_bytes = 0             # no AGENTS.md pickup from outside the task
   [features]                            # optional features unrelated to context management, off (ADAPT C.2)
   multi_agent = false
   plugins = false
   apps = false
   memories = false
   hooks = false
   goals = false
   image_generation = false
   browser_use = false
   computer_use = false
   [agents]
   enabled = false
   [analytics]
   enabled = false
   [mcp_servers.<task tool>]             # the shared task tool servers, unchanged
   ```

   **No `model_provider` override, no proxy, no `compact_prompt`, no `developer_instructions`.**
   Codex therefore talks to the built-in OpenAI provider and compacts *remotely*, exactly as
   shipped. A recording proxy would switch Codex to local compaction and silently change the
   baseline, so requests are recorded from Codex's own rollout file instead.
4. **Model info (verified in Phase 0).** Every method uses the **backend-served
   `gpt-6-luna` entry**, with identical pinning: context and max window = 48000, experimental
   tools cleared, client-gating fields dropped.
   - ADAPT: stock `ours` with no `--model-info-dir` uses this entry itself.
   - `codexrun` and COMPASS: they pass `model_info/gpt-6-luna.json` (from `ours fetch-model`) as
     `model_catalog_json`, pinned by `config.pin_model_info`.

   The canonical catalog hashes match. ADAPT's entry is fetched at run time, so the scheduler
   compares each run's catalog hash against `codexrun`'s `model_catalog_sha256` before pooling
   results.
5. **Driver.** `codex exec --json --skip-git-repo-check -C <run>/workspace -o <run>/result/answer.txt "<prompt>"`.
   A wall-clock watchdog sends SIGTERM and then SIGKILL, giving status `timeout`. When the
   final message ends in a question to the user, the runner resumes with
   `codex exec resume <thread_id> "continue"`, as in the ADAPT paper. Exit mapping:
   completed / failed / usage_limit / timeout / sandbox_unavailable / error, the same
   vocabulary as `ours`.
6. **Recording (passive only).**
   - `exec.jsonl` (events and cumulative usage)
   - the rollout file in `CODEX_HOME/sessions/`: every model-visible item, compaction items and per-turn token counts
   - a **transparent MCP logging relay** that forwards bytes unchanged and logs each full tool result. It is needed for the "available but omitted" metric, and the agent cannot see it
   - `git` snapshots of the workspace after each turn
7. **Run record.** `run.json` and `trace/` are written in `ours`'s schema
   (`trace/<step>/<call>/{action.json, meta.json, observation*}`, with code-mode nested calls
   flattened), so one analysis stack reads all three methods.
8. **Validation (P1):** (a) only the code-mode `exec`/`wait` tools are exposed (code-only
   mode active); (b) on a context-heavy task, compaction fires near 43.2K and is remote (a
   compaction item in the rollout); (c) on the smoke task and 3 LOCA tasks, `codexrun`'s
   config, behavior and token usage look like the paper's Codex row. As a cross-check
   only, compare with `ours run --harness codex-shipped`.

### 4.2 Shared protocol

- Same backbone (`gpt-6-luna`, medium), same task instructions, same task tool servers, same
  sandbox, same machine class (Apple-silicon Mac).
- 48K working-context budget; 10K-token tool-output cap (Codex's 4-characters-per-token
  approximation for any adapter limits); timeout 1 h, 3 h for WANDR.
- Codex's built-in web search off. One shared web MCP server: `search` returns snippets and
  `fetch` reads a page (as in ADAPT C.2), behind a **record/replay cache** keyed on
  (URL, day), so every method sees the same pages within a run window. Methods are interleaved
  in time so live-web drift does not favor one of them.
- When a turn ends with a question to the user, resume with `continue`. `codexrun` and COMPASS
  do this in their runners. For ADAPT, check whether `ours` does it, and use `--follow-up`
  otherwise **[verify P1]**.
- Compaction differs by design: production Codex compacts remotely (as shipped), while ADAPT
  and COMPASS compact locally through their proxies with their own instructions. That is what
  "replacing the context-management layer" means, and the write-up states it.
- Multi-agent, plugins and hooks are off in the baselines (as in the paper), except in the
  fairness variants. COMPASS's hooks are part of its context-management layer and are disclosed as such.
- **Equal-budget comparisons:** report results at the nominal wall-clock and also at matched
  total tokens (agent + CCM + workers). For sharded COMPASS, we also report
  `--workers 1` at the same wall-clock.
- Runs that end in `usage_limit` (ChatGPT quota) or `sandbox_unavailable` are infrastructure
  failures. They are re-queued and never scored as zero.

### 4.3 Benchmarks

Two axes from the ADAPT paper (**data volume**, **execution horizon**) plus a third that
COMPASS targets: **sufficiency and commitment** (the corpus cannot be read exhaustively, or
the correct answer may be "absent").

Facts below come from the benchmarks' repos, papers and dataset cards, checked on 2026-11-13.
Items marked (U) were not confirmed.

**How abstention is scored decides C4's commit policy per benchmark.** OfficeQA,
DeepSearchQA and WANDR score an abstention or empty answer as 0, so the default
there is never withhold. Only **CompLit-Unmet** and **TREK-infeasible** reward a correct
abstention (TREK only with the correct typed cause), and those are where `ABSENT(scope)` is
tested as an answer. For SLIDERS FQ, how the judge treats withholding is not documented (U);
check it in the evaluator or with the authors before E1.

#### Closed-environment group: attribution and ablations

| Benchmark | What it tests for COMPASS | Environment → adapter | Size we use | Scoring | Access / caveats |
|---|---|---|---|---|---|
| **SLIDERS FinQ100 (FQ)**, primary target | C1 + C4 (ADAPT withholds 13/25), C2, C3 | latest 10-Q filings of 100 SEC companies (~36M tokens), local files → shared `corpus_mcp` (list/read/grep) for every method | 25 questions × 3 seeds | LLM judge (GPT-4.1, partial numeric credit), judge std ≈ 0.38 | **Data not public**: request it from the SLIDERS authors (stanford-oval). The repo is MIT and has only placeholder paths. Gold labels were seeded from SLIDERS extractions |
| SLIDERS WikiCeleb100 (WC), continuity | regression where ADAPT leads (+10) | 100 Wikipedia articles (~3.9M tokens) → `corpus_mcp` | 22 × 3 | same GPT-4.1 judge | same data request |
| **OfficeQA Pro** | C2 + C3 on a huge fixed corpus with exact numbers (closest stand-in for FQ) | 697 Treasury Bulletins (89K pages; TXT ~460 MB recommended) → `corpus_mcp`. **Primary setting corpus-only**; secondary setting with web search, with dataset/repo domains blocked to prevent answer-key leakage | 133 (27 dev / 106 test) | deterministic `reward.py`: last `<FINAL_ANSWER>` tag, 0% relative error headline (0.1/1/5% secondary), same count of numbers, a single line under 250 characters; abstention = 0 | HF gate "auto" (accept terms; `HF_TOKEN`). A third-party source says ~22% of questions need external data (U), which caps the corpus-only score equally for all methods. Parser choice matters, so use the same TXT for all |
| **LOCA-bench**, non-regression + volume scaling | C7 at small scales; base store at 256K/512K | rule-based mock services that are **already MCP servers** (`mcp_convert/mcps`) → mount them directly in Codex | 13 of the 15 tasks (ExcelMarketResearch and SetConfCrDdl excluded for every method; ADAPT used 14) × 3 seeds per scale. Shipped scales 8K–256K; **512K must be generated** (ADAPT extended it) | rule-based, binary per task (`eval.json`); no judge | MIT, not gated; needs Python 3.10 (uv) + Node 24 + npm MCP servers. Which task ADAPT dropped is unknown (U): ask or document our choice |
| **WebChoreArena** | throughput and reuse with no live-web noise (C5, C6) | self-hosted WebArena sites (Shopping, Admin, Reddit, GitLab; kiwix for cross-site) → a shared **Playwright MCP** browser server for every method | official 102-task small set first; up to 120 stratified by site | mostly deterministic (string_match 423, program_html 99, url_match 10); `fuzzy_match` (24 tasks) uses a GPT-4o judge | images are probably **amd64-only** (U) → host on an x86 Linux VM or the WebArena AMI. Sites must be **reset between runs**, which limits concurrency to one run per site replica. Full run costs "several hundred dollars" |
| TREK *(optional, cheap)* | `ABSENT` / infeasibility with a typed cause | local Flask REST sandbox → MCP wrapper | 200 (balanced feasible/infeasible) | deterministic; D4 = 1 only for a refusal with the correct cause; a false refusal on a feasible task zeroes the task | all data in git; the bundled agent is Bedrock-only, so we write the adapter. Short horizon (15 billable calls), so it tests commitment, not context pressure |

#### Open-web group: external validity

| Benchmark | What it tests | Adapter | Size we use | Scoring | Access / caveats |
|---|---|---|---|---|---|
| **WANDR** | wide collection, sharding, anytime (C4, C5, C6) | Harbor task package → `instruction.md` as the prompt; the agent writes the required JSONL files into the workspace; then the WANDR verifier runs on them. Shared web MCP | **ADAPT's exact 100-task list** (ADAPT App. C.1, Table 6, repo commit `ccb0baeb`); the ≥1K tier (22) at course scale | per-record verdicts → soft/hard P/R/F1, unweighted mean over tasks; shortfalls and empty submissions = 0 | needs `OPENAI_API_KEY` (judges) and `PERPLEXITY_API_KEY` (verifier fetch). **Pin the judge config**: the repo's current default judge is `gpt-6-luna`, the paper's was GPT-5.4. Grade each batch right after it finishes (live-web drift); verifier timeout 8 h |
| **CompLit** | commit vs abstain (C1 + C4) | wrap the repo's `arxiv_search` + `read_paper` (Inspect tools) as an MCP server shared by every method; web search optional (Serper) | the **standard** (350) and **unmet** (300) splits, sampled into a balanced 120–200; skip cumulative (it needs an OpenRouter-simulated user) | deterministic: arXiv ID match on standard; on unmet, an empty or "none" title (or a regex-detected admitted constraint miss) is correct. Final JSON `{title, arxiv_id, rationale, confidence}` | HF dataset CC BY 4.0, not gated. arXiv returns HTTP 429, so cache and throttle. Its optional forced-answer step inflates scores, so it is not used. Codex scored 87.1 standard / 52.7 unmet in the paper |
| DeepSearchQA *(optional)* | complete entity sets | shared web MCP | 150 stratified by answer type (the answer type is never shown to the model) | F1 + fully correct / fully incorrect; the grader **must be gemini-2.5-flash** with the starter prompt | Apache-2.0; needs a Gemini key; a claim that no answer exists counts as fully incorrect |

**Minimal viable suite** (one benchmark per claim): FQ (commit policy), OfficeQA Pro (corpus
views), CompLit (confirmed absence), WebChoreArena (throughput), WANDR ≥1K (wide collection),
LOCA (no regression). If SLIDERS data does not arrive in time, OfficeQA Pro becomes the
primary FQ stand-in and E1 runs on OfficeQA Pro + WANDR ≥1K instead.

**Shared tool servers (identical for all methods):** `web_mcp` (search + fetch, 10K cap,
replay cache, domain blocklist), `corpus_mcp` (FQ/WC/OfficeQA), `browser_mcp` (Playwright,
WebChoreArena), and the benchmark-native MCP servers (LOCA, CompLit, TREK).

### 4.4 Metrics

Primary (per benchmark): the benchmark's own metric (LOCA accuracy,
WANDR soft/hard F1, SLIDERS judge score, OfficeQA exact match, CompLit answer and abstention
accuracy, WebChoreArena accuracy, DeepSearchQA set F1).

Diagnostics (all methods, computed from `trace/` and `run.json`, so every method needs the
same trace format):

| Metric | Definition | Targets claim |
|---|---|---|
| Answer rate / withhold rate | share of runs with a non-empty, non-withholding final answer | C1, C4 |
| Precision when answered | the score restricted to answered runs (reported together with the answer rate) | C1, C4 |
| Abstention accuracy | on benchmarks with unanswerable items: abstain iff no valid answer exists | C1 |
| Timeout rate / early-stop rate | as in ADAPT Table 4 | C4 |
| Anytime curve + AUC | score at 15/30/60/180 min via `codex exec fork` "answer now" probes (the same for every method). COMPASS also reports its native answer view | C4 |
| Records/hour | valid records in the answer over time (WANDR) | C5, C6 |
| Wall-clock breakdown | agent LLM / CCM LLM / tool I/O / hooks | C6 |
| Gold-answer coverage partition | in final answer / available but omitted / never available (ADAPT Table 4) | C1, C4 |
| Repetitive work | repeated tool+args+result, or computations whose outputs repeat (ADAPT §4.2) | base |
| ABSENT precision | human check of 50 sampled `ABSENT(scope)` labels | C1 risk |
| Duplicate rate after ER | 200 sampled record pairs, judged | C5 risk |
| Token consumption | mean input tokens (incl. cached), split agent / CCM / workers (ADAPT Tables 7 and 8) | cost |

### 4.5 Experiments, in the order to run them

| # | Experiment | Benchmarks | Question / pass criterion |
|---|---|---|---|
| **E0** | Harness sanity check | LOCA (13 tasks × {8K, 256K} × 1 seed) | Do our `codex` and `adapt` numbers land within the CI of ADAPT Table 2? If not, fix the harness before going on. |
| **E1** *(done on LOCA as an interim, see E1_REPORT.md; FQ/WANDR pending data and keys)* | **Cheapest control first**: `adapt+anytime` and `codex+anytime` vs `adapt`, `codex` | FQ (25 × 3 seeds), WANDR ≥1K (22) | How much of the FQ/WANDR gap is just "dare to answer"? This decides the paper's framing: if E1 recovers most of the gap, C1's value has to be shown through precision, abstention accuracy and the coverage partition. |
| **E2** *(done on LOCA, see E2_REPORT.md: `compass` 62.8% vs `codex` 48.7%, equal to `codex+anytime`; E2b: v2 with C1's design call 73.1%, +10.3 vs `codex+anytime` (p = 0.057, all at 256K), ~3× tokens; FQ/WANDR pending data and keys)* | Main results | all core benchmarks (§4.3) | COMPASS vs `codex`, `adapt` (plus `+anytime` and `+multiagent` where relevant) |
| **E3** *(on LOCA from E2's runs: Control 1 not met, +5.1 pts vs `adapt+anytime`, p = 0.48; Control 2 untestable, C1 never used. CompLit test: not met literally, COMPLIT_SETUP.md §8. OfficeQA test: met, answer rate 110 vs 101/110, p = 0.004, OFFICEQA_SETUP.md. LOCA E2e (v4.1, 130 envs): Control 2 not met, `compass` 85 vs `compass−epistemic` 83/130, 15 / 13, Holm p = 1.00, E2_REPORT.md)* | Key controls | closed-environment group | Control 1 (`adapt+anytime` vs `compass`): COMPASS must win on **both** answer rate and precision. Control 2 (`compass−epistemic` vs `compass`): the gain must come from the epistemic state. |
| **E4** *(OfficeQA test, v4.1: without the stop gate −4.5 pts, without the design call −5.5, neither significant, OFFICEQA_SETUP.md §7. LOCA E2e (v4.1, 130 envs): without C1 −1.5 pts, without C4 −1.5, Holm p = 1.00 for both; without C1 a run uses about half the tokens; E2_REPORT.md. CompLit test (v4.1, 120 items, COMPLIT_SETUP.md §10): without the stop gate −11.7 pts, without the design call −16.7, with both off −16.7, Holm p = 0.024, 0.011, 0.011; the base layer alone 56 vs `codex` 62/120 (different day). Across the four benchmarks: on OfficeQA and CompLit the gains come from C1's state, through the design call and the stop gate's checks against it; on LOCA neither component adds a measurable gain given the other; 355 of 368 gate blocks read C1's state, and C4's time-based finalization never fired; ATTRIBUTION_REPORT.md)* | Component ablations | FQ, OfficeQA (subset), LOCA {256K, 512K} | contribution of C2, C3, C4, C5, C6, C7 |
| **E5** *(OfficeQA test: COMPASS 41 vs Codex majority of 3 35/110, with Codex given 1.2× COMPASS's tokens, +5.5, p = 0.29, OFFICEQA_SETUP.md §7; v4.1 + reconciliation 43 vs Codex majority of 5 39/110 at equal median tokens, +3.6, p = 0.45, §9. CompLit test: COMPASS 75 vs Codex vote of 10 57/120, with Codex given 1.03× COMPASS's tokens, +15.0, p = 0.005; voting lowers Codex on unmet items, since it abstains only in a minority of runs; COMPLIT_SETUP.md §9. DataSpace test: COMPASS 33 vs Codex majority of 3 28/90, with Codex given 1.04× COMPASS's tokens, +5.6, sign test p = 0.18, DATASPACE_SETUP.md §11. LOCA E2g (130 envs): COMPASS 87 vs `codex+recheck` 81/130, Codex re-checking its work in the same session up to 0.97× COMPASS's tokens, +4.6, p = 0.35; the rest of the lead is at 256K, 22 vs 15/39; E2_REPORT.md)* | Equal-budget and scaling | WANDR (≥1K and 100–299), FQ | matched total tokens; workers ∈ {1, 2, 4, 8}; anytime curves |
| **E6** | Non-regression | LOCA (all scales) | with C7, COMPASS matches `codex` at 8K/16K and is not worse than `adapt` at 128K |

### 4.6 Statistics

- Seeds: 3 per task on LOCA (as in the paper), FQ, WC and OfficeQA subsets; 1 on WANDR and
  cost grounds, with 2 on the WANDR ≥1K tier if the budget allows.
- Paired, task-level bootstrap (10,000 resamples) 95% CIs; paired permutation tests for the
  E1/E3 comparisons; per-question tables for FQ.
- Always report the answer rate and precision together, because forced answering can raise
  the share of wrong answers.
- Before any run, confirm how each judge scores an abstention versus a wrong answer (§4.3),
  and calibrate the commit threshold on a dev split only.
- A dev/test split for every benchmark that is tuned on: 20% dev. Gate thresholds, the commit
  threshold and finalize_cost are frozen before test runs.

### 4.7 Run budget (estimate, to be refined after E0 measures real cost)

Two sizes. Run E0 and E1 first, measure the real minutes and tokens per run, then pick the size
that the quota allows. Main = `codex`, `adapt`, `compass`.

| Block | Course scale (runs) | Paper scale (runs) |
|---|---|---|
| E0 sanity | LOCA 13×{8K,256K}×1 ×2 methods = 52 | same |
| E1 / E3 controls (`codex+anytime`, `adapt+anytime`, `compass−epistemic`) | FQ 25×1 + WANDR≥1K 22×1, ×3 = 141 | FQ 25×3 + WANDR≥1K 22×1, ×3 = 291; + `codex+multiagent` 22 |
| FQ (main) | 25 × 2 seeds × 3 = 150 | 25 × 3 × 3 = 225 (+ WC 22×3×3 = 198) |
| OfficeQA Pro, corpus-only | 60 × 1 × 3 = 180 | ~106 test × 1 × 3 = 318 |
| CompLit (balanced answerable/unanswerable) | 120 × 1 × 3 = 360 | 200 × 1 × 3 = 600 |
| WebChoreArena (stratified by site) | 60 × 1 × 3 = 180 | 120 × 1 × 3 = 360 |
| WANDR (3 h runs) | ≥1K tier 22 × 1 × 3 = 66 | ADAPT's 100-task sample × 1 × 3 = 300 |
| LOCA (regression) | {8K, 128K, 512K} × 13 × 2 × 3 = 234 | 8 scales × 13 × 3 × 3 = 936 |
| E4 ablations (5–6 configs) | 5 × (FQ 25 + LOCA-512K 14) = 195 | 6 × (FQ 25 + OfficeQA 40 + LOCA {256K,512K} 28) = 558 |
| Optional continuity | — | DeepSearchQA 150 × 3 = 450 |
| **Total** | **≈ 1,600 runs** (≈ 130 of them 3 h WANDR runs) | **≈ 4,000–5,000 runs** |

A rough cost, using the ADAPT paper's token tables (0.3–1.1M input tokens per 1 h run, mostly
cached; 1–12M per WANDR run): course scale is about 1–1.5B input tokens and roughly 1,000
agent-hours. At 8 concurrent runs that is about 5–6 days of wall-clock. The ChatGPT
subscription quota is the most likely bottleneck (§8, decision 2).

---

## 5. Evaluation harness (`bench/`)

- **Task adapter interface:** `Task(id, prompt, seed_dir, mcp_servers, wall_clock_s, answer_format, scorer, split, strata)`.
  Each adapter turns benchmark items into `Task`s and provides `score(run_dir) → dict`.
- **Method registry (`methods.py`):** maps a method ID to a command template over `ours run` or
  `compass run`, with identical shared flags, so every method gets the same prompt, seed,
  tools and limits.
- **Scheduler:** a SQLite job queue, resumable; concurrency per resource (model quota, Docker
  sites, web API); exponential back-off and re-queue on `usage_limit`; method order interleaved
  per task; tags every result with the version pin and git commit.
- **Shared tools:** `web_mcp` (search + fetch, with the replay cache, the 10K cap and logs) and
  `corpus_mcp` (list/read/grep over a local corpus, shared by FQ, WC and OfficeQA corpus-only
  mode for every method).
- **Analysis:** one notebook/script per table, regenerating LaTeX tables and plots (main
  tables, ablations, anytime curves, token tables, coverage partition) from `runs/` alone.

---

## 6. Milestones

Durations assume one person working full time and are relative to the start; adjust to the
course deadline (§8).

| Phase | Duration | Work | Exit criterion |
|---|---|---|---|
| **P0 Verify & smoke** *(done, see PHASE0_REPORT.md)* | 2–3 days | Pin `ours`; fetch `gpt-6-luna` model info; run one toy task under ADAPT (and `ours`'s internal Codex mode as a reference only); read `run.json`/`trace/` formats; check the Codex 0.159 source at 687a119f for the hook protocol, compaction config and MCP result limits (§3.1 **[verify P0]** list); set up a minimal web MCP server | Both baselines run end to end through our scheduler with identical flags; trace parser works on both |
| **P0b Production Codex from scratch** *(done, see PHASE0_REPORT.md)* | 2–3 days | install the official `@openai/codex@0.159.0`; build `bench/codexrun` (§4.1.1 steps 1–8); smoke task; validate code-only mode, remote compaction and the trace format | `codexrun` passes the smoke task; checks (a)–(c) of §4.1.1 step 8 pass |
| **P1 Harness + E0** *(done, see PHASE1_REPORT.md)* | 4–5 days | `bench/core`, scheduler, web cache, LOCA adapter and scorer; run E0 | Baseline numbers within the paper's CIs, or the differences are understood |
| **P2 COMPASS base** *(done, see PHASE2_REPORT.md; E1 run on LOCA, E1_REPORT.md)* | 4–5 days | runner, config builder, tool proxy, store/catalog/profiler, CDI base, validator, hooks, answer view, timeout finalize. Also `bench/core/anytime_shell.py` → **run E1** | COMPASS in `passthrough` mode matches `codex` on LOCA 8K; E1 results in |
| **P3 C1 + C4** *(built and checked on the LOCA dev split, see PHASE3_REPORT.md; C1's automatic design added in dev rounds 4–6: requirements + coverage tables (v2: 75.0% vs 63.5% for the E2 version on dev; 73.1% on test in E2b) + a size check against the source (v3: 82.7% on dev, two repeats; not run on test)* | 4–5 days | epistemic cells, design, `mark`/`gaps`/`budget`, stop gate, 80%/95% finalization | Unit tests on the state machine and invariants; FQ dev split: withhold rate ≈ 0 with no loss in precision when answered. Until FQ is available: LOCA dev split (16K and 128K, never used for testing) |
| **P4 C2 + C3** *(DataSpace, 2026-11-18: a workspace index plus a submission-time provenance check (coverage, siblings, data-dictionary identifier fields); flags no correct answer offline, but reaches only about 3 of 60 dev runs and showed no measurable effect on dev, DATASPACE_SETUP.md §7. Pre-registered test (§8, 45 tasks × 2 runs): 32/90 vs 33/90 for v4.1 with the check off (tasks 6/7, sign test p = 1.00); the check blocked 12 of 90 runs, every finding a false alarm (coverage cannot tell a requested selection from rows lost in a join), and no table changed. Not adopted; code on branch `c2c3-dataspace`. Earlier, built for OfficeQA on branch `c2c3`: segmenter, task-agnostic table index, `query` views, segment ledger, normalization and cross-issue `series`. Three dev rounds on the 92-question `dev_ext` split: no gain (six runs average 44.5 vs 47.0 for v4.1, at 1.2–1.45× tokens; C3 no separate effect). Not adopted; negative result in OFFICEQA_SETUP.md §8.3. Instead, **corroboration** (`bench/core/corroborate.py`, now on branch `c2c3-dataspace`, not on main): two independent v4.1 runs within the wall clock, and on a disagreement a reconciliation run over both attempts' C1 records (`compass@v4.1+adj`): 56/92 vs 47.0 for one v4.1 run and 45.0 for a token-matched Codex majority of 5, gain on the easy questions; frozen 2026-11-17, §8.4–8.5. Pre-registered test (§9): 43/110 vs 38 for its own first run (8/3) and 39 for Codex's majority of 5 (10/6, p = 0.45); not significant, about half the dev effect, because on Pro questions most disagreements have no right answer to reconcile)* | 4–5 days | segmenters, annotation, views, `query`, coverage ledger, normalization and rules; FQ/WC/OfficeQA adapters | FQ dev: better precision when answered and higher coverage/hour than P3 |
| **P5 C5 + C6 + C7** | 5–6 days | frontier, coordinator, workers, ER, wrapper induction, gating; WANDR, CompLit, WebChoreArena, DeepSearchQA adapters | WANDR dev (5 tasks): more records/hour; LOCA 8K matches `codex` |
| **P6 Full runs** *(E2, E2b, E2c and E2d (v4.1) on LOCA done, E2_REPORT.md; CompLit and OfficeQA Pro test runs done, COMPLIT_SETUP.md §8, OFFICEQA_SETUP.md; OfficeQA E4 and E5 done, OFFICEQA_SETUP.md §7; CompLit E4 done on 2026-11-27, COMPLIT_SETUP.md §10; on 2026-11-25, ADAPT on LOCA (E2f), ADAPT and `codex+anytime` on DataSpace, and the equal-budget tests on DataSpace and LOCA (E5, E2g) done, DATASPACE_SETUP.md §10–11, E2_REPORT.md)* | 7–10 days (mostly waiting on runs) | E2–E6 at test scale | All tables filled, CIs computed |
| **P7 Analysis & write-up** | 3–4 days | tables, plots, error analysis, ABSENT/ER human checks | Paper draft |

The total is about 5–6 weeks. If the deadline is closer, cut to the **minimal viable suite**
(§4.3) and E0–E3 first.

---

## 7. Risks and mitigations

| Risk | Mitigation |
|---|---|
| No ADAPT source, so COMPASS's base may behave differently from ADAPT's | Use ADAPT's on-disk conventions; the `compass−epistemic −views −budget −shards` configuration is an "ADAPT-like" reference whose gap to `adapt` gets reported; ask the authors for source access (§8) |
| A Codex extension point behaves differently than assumed (hooks, full-output capture, MCP size limits) | Phase 0 checks against the source. Fallbacks: capture full results in the tool proxy only (task tools are where the volume is); inject the digest through `post_tool_use` instead of `post_compact`; use a model-request proxy as a last resort |
| The ChatGPT subscription quota cannot sustain this many runs | Scheduler back-off and re-queue; API lane through an OpenAI-compatible gateway; minimal suite first; the E0 cost measurement sets the final run counts |
| Epistemic state depends on LLM judgment, and a wrong `ABSENT` yields a confident wrong "not disclosed" | `ABSENT` needs a scope ⊆ ledger; sampled human checks; for abstention benchmarks, the commit threshold is calibrated on dev |
| Overhead comes back (state maintenance costs tokens, as with ADAPT) | Programmatic state updates (`query`/`merge` set states automatically); batched writes; C7 gating; tokens and time reported per component |
| Wrapper induction only pays off on templated sources | Treat it as optional; measure the share of records it extracts; fall back to LLM extraction |
| Parallel write-back hurts precision at ≥1K records | Transactional merge, ER thresholds tuned on dev, the duplicate-rate metric |
| "Never withhold" gains depend on how each judge scores | Confirm the scoring rules per benchmark before E1 (§4.3); report answer rate and precision separately |
| Live-web drift and judge re-fetching (WANDR) | Replay cache, interleaved scheduling, a judge pass soon after each batch |
| ADAPT's pytest checks run only on Linux, and are "not run" on macOS | Disclose it; it applies equally to every run of `adapt` |
| WebChoreArena Docker images may be x86-only on an Apple-silicon Mac | Host the sites on a Linux VM and point the tool server at it (the agent still runs on the Mac); site resets between runs limit concurrency, so schedule per site replica |
| SLIDERS FQ/WC data is not public | Request it now. Fallback: OfficeQA Pro becomes the primary FQ-like benchmark (§4.3) |
| WANDR's current repo default judge is `gpt-6-luna`, the same model as the backbone (possible self-preference) | Pin the judge configuration to the commit ADAPT used (`ccb0baeb`); apply it identically to every method; report it |
| OfficeQA questions were filtered against older models, so `gpt-6-luna` may answer some from memory | Applies equally to every method. In addition, report each method's score on the items a no-tools probe gets wrong |

---

## 8. Open decisions (need your input before Phase 1)

*Each decision now ends with an outcome line, added 2026-11-19.*

1. **ADAPT source access:** can we get the `agent_context_manager` source from the ADAPT
   authors? If yes, COMPASS could extend it directly. The plan above assumes no.
   *Outcome: no source was obtained. COMPASS re-implements an ADAPT-equivalent base in ADAPT's
   on-disk convention (§1, PHASE2_REPORT.md).*
2. **Model access lane:** ChatGPT subscription only, or is there an API key / LiteLLM gateway
   for `gpt-6-luna`? This determines the throughput and how COMPASS's internal LLM calls are made.
   *Outcome: ChatGPT subscription only, with no API key or gateway. COMPASS's one internal call,
   the design call, goes through the run's own model proxy, and its tokens count toward
   COMPASS's totals (`compass/llm.py`).*
3. **Benchmark scope:** the minimal viable suite (FQ, OfficeQA Pro, CompLit, WebChoreArena,
   WANDR ≥1K, LOCA) or the full set, and whether to keep WC for continuity with the ADAPT paper. (WideSearch was dropped on 2026-11-13: no search API or judge key.)
   *Outcome: LOCA, OfficeQA Pro and CompLit from this list were run, and DataSpace was added
   (DATASPACE_SETUP.md). FQ, WC, WebChoreArena and WANDR were not run (items 4 and 5).*
4. **External keys and services.** Judges and tools need, by benchmark:
   - a search API for the shared web server (Serper, Exa or Brave): WANDR, CompLit (optional), DeepSearchQA
   - `OPENAI_API_KEY`: WANDR judges, the GPT-4.1 judge of SLIDERS, the GPT-4o fuzzy judge of WebChoreArena
   - `PERPLEXITY_API_KEY`: the WANDR verifier's page fetching
   - a Gemini key: the DeepSearchQA grader
   - `HF_TOKEN`: OfficeQA
   - an x86 Linux VM: WebChoreArena sites

   Which of these do you have, and what judging budget is acceptable?

   *Outcome: only `HF_TOKEN` became available, for OfficeQA Pro. CompLit's tools use arXiv's
   public API, which needs no key. Without the others, WANDR, WebChoreArena and DeepSearchQA
   were not run.*
5. **SLIDERS FQ/WC data:** request it from the SLIDERS authors (stanford-oval). Until it
   arrives, OfficeQA Pro stands in.
   *Outcome: the data was not available, so OfficeQA Pro stood in for FQ throughout, and WC was
   not run.*
6. **Deadline**, to size the phases and the run budget (course scale vs paper scale, §4.7).
   *Outcome: still open.*
7. **Optional baselines** (Codex without code-only mode, Scroll, CLM, TREK, DeepSearchQA): include or skip.
   *Outcome: Scroll and CLM were added on 2026-11-20, after the main results, as `codex+scroll` and
   `codex+clm` on Codex without code-only mode, on all four test splits (BASELINES_REPORT.md; not
   pre-registered). TREK and DeepSearchQA were skipped. Codex without code-only mode was added on
   2026-11-26 as `codex-nocode`, pre-registered, on the same four splits (BASELINES_REPORT.md). On
   LOCA the mode alone is worth 20.8 points to Codex, all of it at 128K and 256K. Elsewhere it is
   worth −2 to +5 points, none significant. CLM is level with this base everywhere, and Scroll leads
   it only on LOCA.*
