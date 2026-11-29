# COMPASS

Emery Yu and Jason Yan · Stanford CS224V, Fall 2026

COMPASS (Coverage-Mapped Planning with Answer-Sufficiency Stopping) adds context management to
the unmodified Codex CLI. It saves full tool results, records what the agent found and where it
looked, and checks that record when the agent tries to stop. In long sessions, it can archive
earlier requests while keeping the instructions that still apply.

[![COMPASS project poster with the method, benchmarks, and a 13-turn example](figures/compass-poster.png)](figures/compass-poster.png)

## Multi-turn request management

Jason Yan developed the request-management extension and evaluated it on EvoCode-Bench and SLUMP.
In `data13`, the agent builds a Go event-ingestion CLI over 13 requests. The first request also
tells it to work in the task container. When that message drops out of context, the agent can
lose the instruction and edit files in the wrong workspace.

COMPASS archives completed requests and adds a short index to each model call. It quotes the
rules that still apply and checks them against the original request. Enable this with
`--enable evict,block`. Add `--mode passthrough` to run request management on its own.

| EvoCode-Bench task | COMPASS + request management, 48K | ADAPT, 48K | Codex, 48K | Codex, 272K |
|---|---:|---:|---:|---:|
| `data13` | 92.1% | 62.7% | 44.6% | 94.8% |
| `data9` | 92.9% | 74.1% | 63.5% | 92.9% |
| `auto7` (held out) | 68.3% | — | 10.5% | 44.7% |

These are the three screened tasks with more than 20K tokens of user requests. We pooled test
cases across turns in each run, then averaged three runs per configuration. ADAPT ran once on
`data13` and twice on `data9`. See the [run counts and scoring rules](bench/evocode/README.md#poster-results).

On SLUMP's 60-request `scalablepolicybased` task, COMPASS with request management completed 51
requests within the six-hour budget. Codex at 48K completed 38 and 49 in two runs. Standalone
request management completed all 60 in one run. The judge scores were too noisy to establish a
difference in final code quality. [SLUMP pilot details](bench/evocode/README.md#slump-pilot)

## Main benchmark results

The four main test splits used frozen COMPASS v4.1 (`2db5a60`, fingerprint `4f589d1862b8e8d0`).
The runs used `gpt-6-luna` at medium reasoning effort, a 48K working context, a 10K tool-output
cap, and a 60-minute limit.

| Benchmark | COMPASS | Codex | Codex + anytime | ADAPT | Codex + CLM | Codex + Scroll |
|---|---:|---:|---:|---:|---:|---:|
| [LOCA-Bench](E2_REPORT.md) | **87/130** | 68/130 | 72/130 | 71/130 | 44/130 | 62/130 |
| [OfficeQA Pro](OFFICEQA_SETUP.md) | **41/110** | 32/110 | 26/110 | 34/110 | 35/110 | 16/110 |
| [CompLit](COMPLIT_SETUP.md) | **75/120** | 62/120 | 59/120 | 64/120 | 56/120 | 63/120 |
| [DataSpace](DATASPACE_SETUP.md) | **33/90** | 24/90 | 29/90 | 27/90 | 29/90 | 25/90 |

DataSpace has 45 tasks with two runs each. The preregistered comparison with Codex + anytime
favored COMPASS on LOCA, OfficeQA Pro, and CompLit. With Codex given a similar input-token
budget, the difference was significant only on CompLit. In the separate CompLit ablation,
full COMPASS solved 76/120, compared with 62 without the stop gate and 56 without the design
call. The [attribution report](ATTRIBUTION_REPORT.md), [baseline report](BASELINES_REPORT.md),
and [figures](figures/README.md) cover the ablations, comparisons, and costs.

## Run it

Use Python 3.12 on Apple silicon macOS with `npm`, `curl`, and a ChatGPT plan that includes
Codex. From the repository root, install the pinned CLI and sign in.

```sh
sh vendor/install_codex.sh
vendor/codex-0.159.0/aarch64-apple-darwin/bin/codex login
```

```sh
python3 -m compass run --model gpt-6-luna --context-window 48000 \
  --prompt "Summarize the files in this workspace." --seed my_task/ \
  --wall-clock-s 3600 --runs-root runs
```

Use `--follow-up TEXT` for each additional request. The [Codex baseline guide](bench/codexrun/README.md)
covers `python3 -m bench.codexrun run` and model setup. See the [EvoCode guide](bench/evocode/README.md)
for the multi-turn harness, [the ADAPT setup](OURS_README.md) for `ours`, and the benchmark
reports above for datasets and experiment commands.

## Tests

The request-management tests use a mock model and local fixtures.

```sh
python3 -m unittest discover -s tests -p 'test_evict.py'
```

The full suite uses `third_party/`. Follow the [baseline setup](BASELINES_REPORT.md#setup) for
CLM and Scroll and the [CompLit setup](COMPLIT_SETUP.md#1-sources-and-versions) for its dataset,
upstream source, and Python environment. Some CompLit tests start a local HTTP server on `127.0.0.1`.

```sh
python3 -m unittest discover -s tests
```

## Repository layout

| Path | Contents |
|---|---|
| [`compass/`](compass/) | Context layer, request management, store, and hooks |
| [`bench/`](bench/) | Runners, benchmark adapters, and analysis scripts |
| [`configs/experiments/`](configs/experiments/) | Benchmark and ablation settings |
| [`figures/`](figures/) | Poster, plots, and cost tables |

The [original plan](COMPASS_PLAN.md) records the design and decisions from each phase. Keep
local run folders, datasets, and Codex credentials out of Git.
