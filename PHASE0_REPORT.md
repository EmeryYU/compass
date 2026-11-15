# Phase 0 report: verification and smoke runs

Current results only (2026-11-13). Phase 0 of [COMPASS_PLAN.md](COMPASS_PLAN.md) covers four
things: pin the toolchain, run both baselines end to end with identical model info, check
compaction and the run formats, and confirm the Codex 0.159 source facts the plan relies on.

## Setup

| Item | Value |
|---|---|
| Production Codex | `bench/codexrun` on the official `@openai/codex@0.159.0` darwin-arm64, unpatched (sha256 `e89718aa…ddb77a`). Built-in OpenAI provider; no proxy, hooks or compaction prompt |
| ADAPT | **stock** `ours` 2026.11.09-166c433f (pinned; also the newest release), run as `ours run …` with no `--model-info-dir` |
| Shared settings | `gpt-6-luna`, medium effort, `--context-window 48000`, subscription lane, same seed, same MCP tool server |
| Model info | `codexrun` uses `model_info/gpt-6-luna.json` (from `ours fetch-model`) with `ours`'s pinning. Stock ADAPT ends up with the same entry on its own (F3). The effective catalogs have the **same canonical sha256 (`8339f37d0540…`) in all 14 runs below** |
| Toy task (`bench/smoke/`) | mock company-directory MCP server, 40 synthetic companies with ~5.4K-token profiles that name a current and a former CEO. Find the current CEO of 20 listed companies. **easy** = plain prompt. **compact** = paraphrased CEO changes plus "print every profile in full" (~108K tokens of reading), which forces compaction at a 48K budget if the agent reads everything |
| Scoring | `bench/smoke/score.py`: strict = exact company name and CEO on one line; lenient = also accepts the company name without its numeric suffix when that is unambiguous |

## Results

Runs are in `bench/smoke/runs_phase0/`. Reproduce the scores with
`python3 bench/smoke/score.py bench/smoke/runs_phase0/codex bench/smoke/runs_phase0/adapt`.

| Method | Task | Exit | Strict | Lenient | Input tokens | Steps | Wall clock | Compaction |
|---|---|---|---|---|---|---|---|---|
| Production Codex | easy-1 | completed | 20/20 | 20/20 | 121,480 | 7 | 33 s | none |
| Production Codex | easy-2 | completed | 20/20 | 20/20 | 48,963 | 4 | 22 s | none |
| Production Codex | easy-3 | completed | 20/20 | 20/20 | 108,028 | 7 | 33 s | none |
| Production Codex | compact-1 | completed, **withheld** | 0/20 | 0/20 | 233,601 | 12 | 33 s | none |
| Production Codex | compact-2 | completed, **withheld** | 0/20 | 0/20 | 220,232 | 11 | 42 s | none |
| Production Codex | compact-3 | completed | 20/20 | 20/20 | 572,911 | 25 | 86 s | remote, 38,864 → 10,352 |
| Production Codex | compact-4 | completed | 20/20 | 20/20 | 579,800 | 25 | 98 s | remote, 39,485 → 10,621 |
| ADAPT | easy-1 | **error** | 0/20 | 0/20 | 24,962 | 2 | 52 s | none |
| ADAPT | easy-2 | **error** | 0/20 | 0/20 | 24,669 | 2 | 45 s | none |
| ADAPT | easy-3 | completed | 20/20 | 20/20 | 68,763 | 6 | 43 s | none |
| ADAPT | compact-1 | **error** | 0/20 | 0/20 | 24,797 | 2 | 49 s | none |
| ADAPT | compact-2 | **error** | 0/20 | 0/20 | 16,368 | 1 | 53 s | none |
| ADAPT | compact-3 | completed | 18/20 | 18/20 | 630,700 | 28 | 157 s | local, 41,995 → 9,687 |
| ADAPT | compact-4 | **error** | 0/20 | 0/20 | 25,138 | 2 | 52 s | none |

These are smoke runs on a toy task, so they say nothing about relative method quality. They
show that each pipeline works and how each one fails.

## Findings

**F1. Production Codex (`codexrun`) works end to end.** 7 of 7 runs completed.
- Code-only mode is active: the only top-level tool is `exec`, and every task tool is called
  from inside programs.
- `run.json`/`trace/` follow `ours`'s schema, and the transparent relay logs every full tool
  result. Each run records the catalog's canonical sha256 (`model_catalog_sha256`).
- Usage is summed from the per-request records in Codex's rollout. In runs without compaction
  it equals Codex's own cumulative count exactly. In compact-3 and compact-4 it is higher by
  exactly the size of the remote compaction request (38,864 and 39,485 tokens), which
  `exec --json` leaves out and `codexrun` counts. ADAPT's usage also counts its compaction
  request, an ordinary request through its proxy, so the two methods are accounted the same way.

**F2. Compaction: remote for production Codex, local for ADAPT.**
- Production Codex (compact-3, compact-4) uses provider `openai`. Its replacement history
  holds an encrypted `compaction` item, i.e. **remote** compaction, as shipped.
- ADAPT (compact-3) uses provider `context-hook` (its localhost proxy). Its replacement history
  has a readable summary and no encrypted item, i.e. **local** compaction.
- All three compactions fired when the next request would cross Codex's threshold of
  0.9 × 48K = 43.2K (F6), and those runs still scored 20/20, 20/20 and 18/20.

**F3. Model info: stock `ours` already matches `model_info/gpt-6-luna.json`.** Observed behavior:
- Run **without** `--model-info-dir`, stock `ours` hands Codex the **backend-served**
  `gpt-6-luna` entry. This holds even when started from a directory with no `model_info/` in
  it, so it does not read your file. As of these runs that entry is identical to
  `model_info/gpt-6-luna.json`.
- Run **with** `--model-info-dir`, `ours` uses Codex 0.159's bundled entry and never reads the
  directory (a file with a deliberately wrong slug passed silently).

So the setup is: ADAPT is stock `ours` with no `--model-info-dir`, and `codexrun` passes
`model_info/gpt-6-luna.json` with the same pinning `ours` applies (context and max window =
48000, `experimental_supported_tools = []`, and `auto_compact_token_limit`,
`minimal_client_version`, `prefer_websockets` dropped). Effective values:
`shell_type: shell_command`, no `default_service_tier`, `priority: 6`,
`tool_mode: code_mode_only`, 10K truncation.

**Caveat:** ADAPT's entry comes from the backend at run time. If the backend changes it, ADAPT
changes and `codexrun` does not. The per-run catalog hash catches this. Compare
`model_catalog_sha256` against each ADAPT run's catalog before pooling results.

**F4. Approval policy differs between the methods.** Production Codex runs with
`approval_policy: on-request`: your account's enterprise-managed requirements override the
configured `never`, and Codex logs this. ADAPT runs with `never`; the override does not reach
sessions on its custom provider. This matters only for commands that must leave the sandbox,
which these runs did not exercise. Disclose it, and watch for approval-related failures in E0.

**F5. ADAPT crashes when the agent writes a list-typed field: 5 of 7 runs.** Each crash ends
with `exit_detail: "TypeError: unhashable type: 'list'"`, after Codex gets
`502 Bad Gateway: context hook: TypeError` 5 times from ADAPT's local proxy. The pattern is
exact:

| Run | List-typed fields in `data_structures/*.resource.json` | Outcome |
|---|---|---|
| easy-1 | `ceo`, `evidence` | crash |
| easy-2 | `ceo` | crash |
| compact-1 | `profile_text`, `ceo` | crash |
| compact-2 | `ceo`, `profile` | crash |
| compact-4 | `ceo`, `profile` | crash |
| easy-3, compact-3 | none | completed |

These fields are typed JSON-Schema style, `"type": ["string", "null"]`; Frictionless expects a
string. ADAPT's descriptor check apparently throws on this instead of reporting a violation.
A prompt workaround would change the baseline, so it is not used. This **blocks a fair ADAPT
baseline** until it is fixed (bug report below).

**F6. Codex 0.159 source facts, confirmed at commit `687a119f`.**
- Auto-compaction threshold is 0.9 × the resolved context window
  (`protocol/src/openai_models.rs:525`).
- Remote compaction (v2) is chosen whenever the provider is the built-in OpenAI provider
  (`model-provider/src/provider.rs:422`). The remote path never reads `compact_prompt`, which is
  used only by local compaction (`core/src/compact.rs:118`, `core/src/tasks/compact.rs:59`).
  So COMPASS needs its own provider/proxy, as ADAPT has.
- A `Stop`-hook block continues the turn and sets `stop_hook_active` (`core/src/session/turn.rs`).
- `PostToolUse` receives the full MCP `CallToolResult` (`core/src/tools/context.rs:179`).

From the source review at the same commit:
- hooks in a fresh `CODEX_HOME` need `--dangerously-bypass-hook-trust`;
- context after compaction is injected via `SessionStart` with matcher `compact`
  (`PostCompact` cannot inject);
- MCP results returned into code-mode JS are not truncated;
- `exec --json` reports only cumulative usage and no compaction events.

**F7. Production Codex withholds under context pressure.** In compact-1 and compact-2, the
agent stopped after reading some profiles (8 of 20 in compact-1), long before the compaction
threshold. It then declined to give a table, citing unread or truncated profiles. In
compact-3 and compact-4 it read everything, compacted, and scored 20/20. This is exactly the
behavior COMPASS's C1/C4 target, and it shows up even on a toy task. Run-to-run variance is
high, so E0 and later need multiple seeds.

## Implications for the plan

1. ADAPT: stock `ours run` with no `--model-info-dir`. `codexrun` and COMPASS:
   `model_info/gpt-6-luna.json` with `ours`'s pinning. Check catalog hashes per batch (F3).
2. The ADAPT baseline is blocked by F5. Report the bug; the production-Codex half of E0 can proceed.
3. Disclose F2 (remote vs local compaction) and F4 (approval policy) in the write-up.
4. Scorers must normalize entity names and report strict and lenient scores separately.
   Withholding must be counted as its own outcome (F7).
5. Token accounting: use rollout per-request sums (`codexrun`) and `ours` usage (ADAPT). Both
   include compaction requests.

## Bug report draft for the ADAPT authors

> `ours` 2026.11.09-166c433f, gpt-6-luna, `--context-window 48000`, subscription lane, macOS
> arm64.
>
> (1) In 5 of 7 runs of a simple MCP task, the run fails within ~1 min with
> `exit_detail: "TypeError: unhashable type: 'list'"`; Codex receives
> `502 Bad Gateway: context hook: TypeError` from the local `/v1/responses` proxy, 5 retries,
> then `turn.failed`. In every failing run, and in neither passing run, the agent had written a
> `data_structures/*.resource.json` with list-valued field types such as
> `{"name": "ceo", "type": ["string", "null"]}`. Expected: report it as a descriptor violation
> after the tool result.
>
> (2) With `--model-info-dir`, a model in the vendored catalog (e.g. `gpt-6-luna`) uses the
> vendored entry and the directory is never read (even a wrong slug passes). Without the flag,
> the backend-served entry is used. Is that intended?
>
> Run folders available on request.

## Next

- Your decision: how to handle ADAPT until F5 is fixed.
- Still open from §8 of the plan: the API lane, external keys, the SLIDERS data, the deadline.
