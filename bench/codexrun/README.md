# codexrun: the production-Codex baseline

`codexrun` runs one task on **production Codex**: the official, unpatched Codex CLI 0.159.0
(`@openai/codex@0.159.0`, darwin-arm64), set up from scratch. It shares nothing with `ours`
(the ADAPT runner). Its flags and run-folder layout follow `ours run`, so the benchmark harness
can treat the two runners the same way.

## One-time setup

```sh
vendor/install_codex.sh                     # official binary → vendor/codex-0.159.0/aarch64-apple-darwin
codex login                                  # ChatGPT plan; codexrun uses ~/.codex/auth.json
ours fetch-model gpt-6-luna --out model_info/gpt-6-luna.json   # codexrun's default model info
```

`install_codex.sh` fetches the arm64 platform package directly, because an x64 Node (under
Rosetta) would make `npm install` pick the x86_64 build. It also fetches Codex 0.159's bundled
model list into `vendor/codex-0.159.0/models.json`; this is an alternative to `--model-info`,
not the default.

**Model info.** By default `codexrun` uses `model_info/<model>.json` (backend-served, from
`ours fetch-model`) and pins it exactly as `ours` does (`config.pin_model_info`). Stock ADAPT,
run without `--model-info-dir`, uses the same backend-served entry, so the catalogs match.
`run.json` records `model_catalog_sha256` (canonical JSON) so drift between ADAPT's run-time
entry and the frozen file is detectable. `--model-info FILE` overrides the default.

## Run a task

```sh
python3 -m bench.codexrun run --model gpt-6-luna --context-window 48000 \
  --prompt "$(cat prompt.txt)" --seed my_task/ --mcp-servers tools.json \
  --wall-clock-s 3600 --task my-task --runs-root runs
```

Other options: `--reasoning-effort` (default medium), `--follow-up TEXT` (repeatable),
`--no-continue`, `--enable-multi-agent` (the `codex+multiagent` control), `--no-code-only`
(Codex without code-only mode: `tool_mode` null and the search tool off, so every task tool is a
direct function; the base of `codex+clm` and `codex+scroll`, see `bench/baselines/`), `--no-relay`.

## What it does

- **Config** (`config.py`): Codex defaults plus the shared experiment controls only: model,
  reasoning effort, `model_context_window`, `workspace-write` sandbox, built-in web search off,
  and optional features unrelated to context management off (the same list `ours` disables).
  There is **no** model-provider override, proxy, compaction prompt, developer instructions or
  hooks, so compaction stays **remote**, as shipped.
- **Driver** (`driver.py`): `codex exec --json`; one wall-clock deadline across all
  invocations (SIGTERM, then SIGKILL); `codex exec resume <thread> "continue"` (at most 3 times)
  when a turn ends with a question; then any `--follow-up` messages; a workspace snapshot into
  `workspace.git` every 30 s.
- **Relay** (`mcp_log_relay.py`): forwards MCP stdio byte for byte and logs each full tool
  result to `harness/mcp_log/<server>/calls.jsonl`. The agent sees exactly the same tools and
  results.
- **Record** (`record.py`): Codex's rollout → `trace/` in `ours`'s schema (user/step/call
  folders, code-mode nested calls linked by `details.program`), plus `compaction_<id>/`
  entries. `run.json` holds the same keys as `ours` where they apply, plus `invocations`,
  `compactions` (remote flag and tokens before/after) and per-request usage
  (`harness/per_request_usage.json`).

## Run folder

| Path | Contents |
|---|---|
| `result/answer.txt` | the final agent message |
| `run.json` | `exit_reason` ∈ completed / failed / usage_limit / timeout / sandbox_unavailable / error; settings; binary and model-info sha256; usage |
| `trace/` | every step and call, with full results as Codex recorded them |
| `workspace/`, `workspace.git/` | the agent's files and their history |
| `harness/` | `codex_home/` (config, rollout), `exec.jsonl`, `exec.err`, `mcp_log/`, `per_request_usage.json` |
