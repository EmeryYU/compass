# Phase 2 report: COMPASS base and the anytime shell

2026-11-13. Phase P2 of [COMPASS_PLAN.md](COMPASS_PLAN.md): the COMPASS runner on the same
official Codex binary as production Codex; the ADAPT-equivalent base (store, context tools,
structure checks, hooks, compaction prompt, answer view); and the anytime shell for the
baselines (Control 1).

**E1 is not run yet.** Its benchmarks need access we don't have: FQ needs the SLIDERS data,
OfficeQA Pro needs `HF_TOKEN`, and WANDR needs OpenAI and Perplexity keys (see "Next").

## What was built

| Component | Files | What it does |
|---|---|---|
| Runner extension points | `bench/codexrun/layer.py`, `cli.py` | `codexrun.run(args, layer)` with hooks: wrap servers, extend the config, environment, exec arguments, start/stop, fallback answer, `run.json["layer"]`. Production Codex uses the no-op `Layer()`, so the baseline is unchanged |
| Model proxy | `compass/runner/proxy.py` | Localhost Responses-API provider. It forwards each request to `chatgpt.com/backend-api/codex` with the ChatGPT login read fresh from `~/.codex/auth.json`, streams the SSE back unchanged, and logs usage, quota headers and gzipped bodies to `requests/`. It has one hook point for rewriting requests. Codex compacts **locally** through it, honoring `compact_prompt` |
| COMPASS layer and CLI | `compass/runner/layer.py`, `compass/cli.py` | `python3 -m compass run --mode {base,passthrough} [--ablate …]` plus every codexrun flag |
| Store | `compass/store/store.py` | SQLite plus content-addressed JSON blobs. Deterministic addresses `$.<server>.<tool>.<slug>_<h6>` and `$.saved.<key>`, with no LLM call per record. Profiles hold fields, types, counts and token estimates |
| Tool relay | `compass/mcp/tool_relay.py` | Wraps each task server. It stores every **full** result before Codex truncates it, and appends one content item naming the address, leaving the original items untouched |
| Context tools | `compass/mcp/cdi_server.py` (MCP server `compass`) | `ls`, `ref` (with field paths), `save`, `declare_objective`, `budget` |
| Structure checker | `compass/structures/validator.py` | ADAPT's on-disk convention (`data_structures/*.jsonl` + Frictionless descriptors). **Every problem is reported as a violation, never raised**, including the list-typed field that crashes ADAPT |
| Hooks | `compass/hooks/` (written to `CODEX_HOME/hooks.json`) | `PostToolUse`: structure check plus budget notices at 80% and 95%. `SessionStart` (matcher `compact`): a state digest after every compaction. `Stop`: logged only; the C4 stop gate builds on it |
| Prompts | `compass/prompts/instruction.md`, `compact.md` | developer instructions (context tools and the data-structure convention); the compaction handoff prompt |
| Answer view | `compass/structures/answer_view.py` | Renders `data_structures/` as Markdown tables; used as the answer when a run times out |
| Anytime shell (Control 1) | `bench/core/methods.py`, `codexrun --timeout-grace-s` | `codex+anytime` and `adapt+anytime`: the same never-withhold suffix on the prompt. At a timeout, production Codex gets one resumed "final answer now" turn of up to 300 s. ADAPT's session cannot be resumed, so its answer is rendered from its own `data_structures/` (an asymmetry to disclose) |
| Methods | `bench/core/methods.py` | adds `compass`, `compass-passthrough`, `codex+anytime`, `adapt+anytime` |

## Verification

| Check | Result |
|---|---|
| Proxy, passthrough mode, easy toy task | 20/20. Proxy usage equals the rollout's per-request sum exactly (119,529 input tokens) |
| Local compaction through the proxy (passthrough, compaction task) | 38,582 → 9,827, `remote: false`, 20/20 |
| Store, checker, answer view, context server (unit) | Deterministic addresses with dedup on repeated calls; `ls` namespaces and leaf profiles; `ref` with paths; a list-typed field and a duplicate key reported as violations; the MCP round trip works |
| COMPASS base, compaction toy task | 19/20. Local compaction 39,937 → 10,631. **The compaction request carried COMPASS's prompt.** The post-compaction digest reached the model as a developer message. 23 `PostToolUse` events; 20 full profiles stored (~108K tokens); the agent kept a `ceo_findings` structure |
| Grace turn (production Codex, forced 25 s timeout) | `exit_reason: timeout`, `answer_source: timeout_grace`: a best-effort table with unfinished rows marked "Missing" instead of withholding |
| COMPASS base on LOCA 8K (2 tasks) | **Both solved.** WooCommerce stock alert: 1 local compaction, 11 context-tool calls, 22 results stored. AcademicWarning: 3 context-tool calls; production Codex had withheld on this task in E0 (one run each, so anecdotal) |

## Quota (important for planning)

The proxy now reads the backend's quota headers on every request. The account is on
`edu_plus` and has two windows:
- a **5-hour window**, at 22% when last read;
- a **weekly window**, at **63%** after Phase 0, E0 and this phase. It was due to reset
  about 19.6 hours after the reading.

At E0's cost (roughly 0.2–0.5M input tokens per LOCA run), the weekly window holds a few
hundred runs at most, far fewer than the course-scale plan's ~1,600. Two follow-ups:
- the scheduler should pause on the quota headers before it hits the limit, instead of after;
- the experiment sizes in plan §4.7 need to shrink, or the work needs an API lane.

## What P2 does not include yet (P3 and later)

- **C1** epistemic-state cells, and LLM structure design behind `declare_objective` (today it
  only records objectives).
- **C4** budget-driven stopping and the stop gate that blocks withheld answers (today `Stop`
  only logs, and budget notices fire at 80% and 95%).
- **C2** corpus views and `query`; **C3** reconciliation; **C5** sharding; **C6** wrapper
  induction; **C7** gating.

## Next

1. **E1 needs a benchmark we can run.** Options:
   - (a) get the SLIDERS FQ data, an `HF_TOKEN` (OfficeQA Pro) or WANDR's keys;
   - (b) run an interim E1 on LOCA, which is key-free and where withholding already shows up:
     `codex`, `codex+anytime`, `adapt`, `adapt+anytime`, `compass` × 13 tasks × 8K/256K. That is
     ~130 runs, a big share of a week's quota.
2. **P3 (C1 + C4)** can start regardless: epistemic cells, `mark`/`gaps`/`budget`, the stop gate,
   80%/95% finalization.
