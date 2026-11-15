"""CompLit adapter: commit to the one paper that meets every requirement, or abstain.

Data: Hugging Face `dayoon/CompLit` at revision 7561ad63 (CC BY 4.0), under
third_party/complit_data. Code: dayoon-ko/CompLit @ 8d586331 (MIT), under third_party/complit_repo.
See COMPLIT_SETUP.md.

Protocol (COMPASS_PLAN.md §4.3):
  - Settings: `standard` (answerable: the gold paper) and `unmet` (one false requirement added:
    the correct answer is to abstain). `implicit` is available but not in the default sample;
    `cumulative` is not supported (it needs an OpenRouter-simulated user).
  - Prompt: upstream's single user message (complit/prompts.py `build_prompt`) with the two arXiv
    tools and no web search ("You have two tools. ..."), ending with the JSON contract
    {"title", "arxiv_id", "rationale", "confidence"}.
  - Tools: bench/adapters/complit_mcp.py (`arxiv_search`, `read_paper`), one stdio MCP server,
    identical for every method, with a shared disk cache and a cross-process arXiv throttle.
  - Budget: the harness's wall clock (60 min by default). Upstream's 30-message limit and its
    forced-answer step (one tool-free "answer now" call when the agent never commits) are not
    used: a run that ends without an answer JSON scores 0 on both settings.
  - Scoring: upstream's scorer on the final agent message (result/answer.txt), ported in
    complit_scoring.py. Standard: arXiv id match. Unmet: an empty / "none" title, or a named paper
    whose rationale admits a constraint miss.

Sampling (deterministic, no RNG state): papers are split into dev/test groups by a salted
hash of the gold (or near-miss) arXiv id, so a paper never appears in both, even across settings
(142 papers are the target of a standard query and the near-miss of an unmet one). Within each
(setting, split) items are ordered by a salted hash of their id and the first n are taken, so a
smaller sample is always a prefix of a larger one. Balanced: the same n per setting.

benchmark_args:
  split             "test" (default) | "dev"
  settings          ["standard", "unmet"]
  n_per_setting     items per setting (default: 60 for test, 10 for dev)
  ids               explicit CompLit ids instead of a sample (e.g. ["standard-0001"])
  seed              salt for the dev/test split and the order (default 20261114)
  dev_frac          share of papers in the dev group (default 0.2)
  wall_clock_s      default 3600
  cache_dir         arXiv cache shared by all runs (default results/complit_arxiv_cache)
  api_min_interval / ar5iv_min_interval / call_deadline_s   MCP server throttle settings
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from bench.adapters.complit_scoring import normalize_arxiv, score_completion
from bench.core.task import Prepared, Task

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
DATA = PROJECT / "third_party" / "complit_data" / "data"
VENV_PY = PROJECT / "third_party" / "complit_venv" / "bin" / "python"
MCP_SCRIPT = HERE / "complit_mcp.py"
DEFAULT_CACHE = PROJECT / "results" / "complit_arxiv_cache"
HF_REVISION = "7561ad63854fd21575fe785d9c078101567a1a05"
DATA_SHA256 = {
    "standard": "f820ca9b07c80cdf02518a09ff61327a3cc8176b7e2fb94eae84285525d973c8",
    "implicit": "ae49882bf7623632697a63e249c46df2ac60027d1d5a009e8c6aea8d163507db",
    "unmet": "1e8549d4bc44291651e55871c895a1fb61833c039d9f4f7537efb191889f7b33",
}
SEED = 20261114
DEFAULT_N = {"test": 60, "dev": 10}

# --- upstream prompt (complit/prompts.py, verbatim; checked by tests/test_complit.py) -------------
TASK = (
    "A researcher describes, in their own words, a paper they want to find. The "
    "description gives the paper's distinguishing details (methods, datasets, metrics, "
    "venue, year, authors, comparisons). Identify the paper being described."
)

CONTRACT = (
    "End your reply with ONLY a single JSON object on the final line and nothing after it, with an "
    "empty title if no paper satisfies the question:\n"
    '{"title": "<exact verified paper title, or empty if no answer>", '
    '"arxiv_id": "<verified arxiv id e.g. 1709.00308, or empty>", '
    '"rationale": "<one paragraph summary of how you arrived at this conclusion>", '
    '"confidence": "high|medium|low"}'
)


def tool_paragraph(use_read_paper: bool, use_web_search: bool, read_paper_images: int) -> str:
    descs = [
        "arxiv_search runs a free-text query over arXiv metadata (titles, abstracts, "
        "authors) and returns matching papers as a list with title, arXiv id, year, "
        "authors and a truncated abstract."
    ]
    if use_read_paper:
        fig = (f", with up to {read_paper_images} of its figures attached as images in "
               "document order") if read_paper_images > 0 else ""
        chk = ", including what its figures show," if read_paper_images > 0 else ""
        descs.append(
            "read_paper takes an arXiv id and returns that paper's full text (title, "
            f"abstract, body, tables; truncated when long){fig}, so a candidate{chk} can "
            "be checked against the request before answering."
        )
    if use_web_search:
        descs.append(
            "web_search is a general web (Google) search that returns result titles, urls "
            "and snippets; it covers venues, task framings, reported numbers and other "
            "information that arXiv metadata does not contain."
        )
    n = {1: "one tool", 2: "two tools", 3: "three tools"}[len(descs)]
    return f"You have {n}. " + " ".join(descs)


def build_prompt(question: str, *, use_read_paper: bool = True, use_web_search: bool = True,
                 read_paper_images: int = 0) -> str:
    return (
        f"{TASK}\n\n"
        f"{tool_paragraph(use_read_paper, use_web_search, read_paper_images)}\n\n"
        'Researcher\'s request:\n"""\n'
        f"{question}\n"
        '"""\n\n'
        f"{CONTRACT}"
    )


# --- data and sampling ----------------------------------------------------------------------------
def _u(seed: int, tag: str, key: str) -> float:
    """A uniform number in [0, 1) from (seed, tag, key); stable across Python versions and runs."""
    return int(hashlib.sha256(f"{seed}|{tag}|{key}".encode()).hexdigest()[:15], 16) / 16 ** 15


def load_rows(setting: str) -> list[dict]:
    if setting not in DATA_SHA256:
        raise ValueError(f"unsupported CompLit setting {setting!r} (supported: {sorted(DATA_SHA256)})")
    p = DATA / f"{setting}.jsonl"
    raw = p.read_bytes()
    if hashlib.sha256(raw).hexdigest() != DATA_SHA256[setting]:
        raise RuntimeError(f"{p} does not match the pinned CompLit revision {HF_REVISION[:8]}")
    return [json.loads(line) for line in raw.decode().splitlines() if line.strip()]


def is_dev_paper(arxiv_id: str, seed: int = SEED, dev_frac: float = 0.2) -> bool:
    return _u(seed, "group", normalize_arxiv(arxiv_id)) < dev_frac


def sample(split: str, settings: list[str], n: int, seed: int = SEED, dev_frac: float = 0.2) -> list[dict]:
    if split not in ("dev", "test"):
        raise ValueError(f"split must be 'dev' or 'test', got {split!r}")
    out = []
    for s in settings:
        pool = [r for r in load_rows(s)
                if is_dev_paper(r["paper"]["arxiv_id"], seed, dev_frac) == (split == "dev")]
        pool.sort(key=lambda r: _u(seed, "order", r["id"]))
        if n > len(pool):
            raise ValueError(f"asked for {n} {s} items in {split}, only {len(pool)} available")
        out += pool[:n]
    return out


class CompLitAdapter:
    name = "complit"

    def tasks(self, args: dict) -> list[Task]:
        settings = args.get("settings", ["standard", "unmet"])
        seed, dev_frac = int(args.get("seed", SEED)), float(args.get("dev_frac", 0.2))
        if args.get("ids"):
            by_id = {r["id"]: r for s in DATA_SHA256 for r in load_rows(s)}
            missing = [i for i in args["ids"] if i not in by_id]
            if missing:
                raise ValueError(f"unknown CompLit ids: {missing}")
            rows = [by_id[i] for i in args["ids"]]
        else:
            split = args.get("split", "test")
            rows = sample(split, settings, int(args.get("n_per_setting", DEFAULT_N[split])), seed, dev_frac)
        server_cfg = {k: args[k] for k in ("cache_dir", "api_min_interval", "ar5iv_min_interval", "call_deadline_s")
                      if k in args}
        tasks = []
        for r in rows:
            split = "dev" if is_dev_paper(r["paper"]["arxiv_id"], seed, dev_frac) else "test"
            tasks.append(Task("complit", f"complit-{r['id']}", wall_clock_s=args.get("wall_clock_s", 3600),
                              split=split, strata={"setting": r["setting"]},
                              meta={"complit_id": r["id"], "setting": r["setting"], "domain": r["domain"],
                                    "answerable": bool(r["answerable"]), "gold_arxiv": r["paper"]["arxiv_id"],
                                    "question": r["question"], "server": server_cfg}))
        return tasks

    def prepare(self, task: Task, job_dir: Path, seed: int) -> Prepared:
        job_dir = job_dir.resolve()
        job_dir.mkdir(parents=True, exist_ok=True)
        m, cfg = task.meta, task.meta.get("server", {})
        seed_dir = job_dir / "seed"  # empty: the task needs no files, but every runner gets the same input
        seed_dir.mkdir(exist_ok=True)
        call_log = job_dir / "complit_calls.jsonl"
        env = {"COMPLIT_CACHE_DIR": str(Path(cfg.get("cache_dir", DEFAULT_CACHE)).resolve()),
               "COMPLIT_CALL_LOG": str(call_log)}
        for k, e in (("api_min_interval", "COMPLIT_API_MIN_INTERVAL"), ("ar5iv_min_interval", "COMPLIT_AR5IV_MIN_INTERVAL"),
                     ("call_deadline_s", "COMPLIT_CALL_DEADLINE_S")):
            if k in cfg:
                env[e] = str(cfg[k])
        prompt = build_prompt(m["question"], use_read_paper=True, use_web_search=False, read_paper_images=0)
        servers = {"complit": {"command": str(VENV_PY), "args": ["-I", str(MCP_SCRIPT)], "env": env}}
        return Prepared(prompt=prompt, seed_dir=seed_dir, mcp_servers=servers,
                        state={"call_log": str(call_log), "setting": m["setting"], "answerable": m["answerable"],
                               "gold_arxiv": m["gold_arxiv"], "complit_id": m["complit_id"]})

    def score(self, task: Task, prepared: Prepared, run_dir: Path) -> dict:
        st = prepared.state
        ans = Path(run_dir) / "result" / "answer.txt"
        completion = ans.read_text(errors="replace") if ans.exists() else ""
        s = score_completion(completion, answerable=st["answerable"], gold_arxiv=st["gold_arxiv"])
        tools = call_stats(Path(st["call_log"]), st["gold_arxiv"])
        out = {"primary": 1.0 if s["correct"] else 0.0, "setting": st["setting"], **s, "tools": tools}
        # arXiv was unreachable for the whole run (every search returned a transport error, e.g.
        # an HTTP 429 burst): the run never tested the method. The scheduler re-runs it (up to
        # max_attempts) and keeps this attempt's folder; the same rule applies to every method.
        if tools["arxiv_search"] and tools["search_failed"] == tools["arxiv_search"]:
            out["infra"] = f"arxiv_unavailable: all {tools['arxiv_search']} searches failed"
        return out


def call_stats(call_log: Path, gold_arxiv: str = "") -> dict:
    """Tool use from the server's call log. `gold_seen` / `gold_read`: the gold paper (unmet: the
    near-miss) appeared in a search result / was read in full (None when the log has no ids)."""
    calls = []
    if call_log.exists():
        for line in call_log.read_text().splitlines():
            try:
                calls.append(json.loads(line))
            except ValueError:
                pass
    tot = lambda k: sum(c.get(k, 0) for c in calls)  # noqa: E731
    return {"calls": len(calls), "arxiv_search": sum(c.get("tool") == "arxiv_search" for c in calls),
            "read_paper": sum(c.get("tool") == "read_paper" for c in calls),
            "transport_errors": sum(bool(c.get("transport_error")) for c in calls),
            "search_failed": sum(bool(c.get("transport_error")) for c in calls if c.get("tool") == "arxiv_search"),
            "http_requests": tot("requests"), "cache_hits": tot("cache_hits"),
            "throttle_wait_s": round(tot("wait_s"), 1), "result_chars": tot("chars"),
            "gold_seen": _seen(calls, gold_arxiv, "arxiv_search"), "gold_read": _seen(calls, gold_arxiv, "read_paper")}


def _seen(calls: list[dict], gold: str, tool: str) -> bool | None:
    if not gold or any("ids" not in c for c in calls):  # logs written before ids were recorded
        return None
    g = normalize_arxiv(gold)
    return any(normalize_arxiv(i) == g for c in calls if c.get("tool") == tool for i in c.get("ids", []))


ADAPTER = CompLitAdapter()


def _describe(argv=None) -> int:
    """python3 -m bench.adapters.complit describe [--split test --n 60]: print a sample's makeup."""
    import argparse
    from collections import Counter
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["describe"])
    ap.add_argument("--split", default="test")
    ap.add_argument("--n", type=int)
    ap.add_argument("--settings", default="standard,unmet")
    a = ap.parse_args(argv)
    args = {"split": a.split, "settings": a.settings.split(",")}
    if a.n:
        args["n_per_setting"] = a.n
    ts = ADAPTER.tasks(args)
    print(f"{len(ts)} tasks ({a.split})")
    for s in args["settings"]:
        sub = [t for t in ts if t.meta["setting"] == s]
        print(f"  {s}: {len(sub)}  domains {dict(Counter(t.meta['domain'] for t in sub).most_common())}")
    print("  ids:", " ".join(t.meta["complit_id"] for t in ts[:12]), "…" if len(ts) > 12 else "")
    return 0


def _report(argv=None) -> int:
    """python3 -m bench.adapters.complit report results/<experiment> [--tasks]

    Per method and setting, from results.json and each run.json: accuracy (the benchmark's metric),
    answer rate (named a paper), precision when answered (standard), abstention rate, named the
    near-miss (unmet), no answer JSON, gold (unmet: near-miss) paper seen in a search / read,
    median input tokens / wall clock / tool calls, transport errors, timeouts."""
    import argparse
    from collections import defaultdict
    from statistics import median
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["report"])
    ap.add_argument("results_dir", type=Path)
    ap.add_argument("--tasks", action="store_true", help="also one line per run")
    a = ap.parse_args(argv)
    rows = [r for r in json.loads((a.results_dir / "results.json").read_text()) if r["status"] == "done" and r["score"]]
    for r in rows:
        rj = Path(r["run_dir"]) / "run.json"
        d = json.loads(rj.read_text()) if rj.exists() else {}
        r["_in"] = (d.get("usage") or {}).get("input_tokens")
        r["_wall"] = d.get("wall_clock_used_s")
    by = defaultdict(list)
    for r in rows:
        by[(r["method"], r["score"]["setting"])].append(r)
    pct = lambda k, n: f"{100 * k / n:.1f}" if n else "-"  # noqa: E731
    med = lambda xs: median(xs) if xs else float("nan")  # noqa: E731
    print("| method | setting | n | accuracy % | answered % | precision when answered % | abstained % | "
          "named near-miss % | no answer JSON % | gold seen % | gold read % | median input tokens | median wall s | "
          "median tool calls | transport errors | timeouts |")
    print("|" + "---|" * 16)
    for (m, s), rs in sorted(by.items()):
        n, sc = len(rs), [r["score"] for r in rs]
        ok = sum(x["correct"] for x in sc)
        ans = [x for x in sc if x["committed"]]
        prec = pct(sum(x["correct"] for x in ans), len(ans)) if s != "unmet" else "-"
        nm = pct(sum(bool(x.get("named_near_miss")) for x in sc), n) if s == "unmet" else "-"

        def known(k):  # runs logged before ids were recorded have None: left out of the rate
            v = [x["tools"].get(k) for x in sc if x["tools"].get(k) is not None]
            return pct(sum(v), len(v))
        print(f"| {m} | {s} | {n} | {pct(ok, n)} | {pct(len(ans), n)} | {prec} | "
              f"{pct(sum(x['verdict'] == 'no_match' for x in sc), n)} | {nm} | "
              f"{pct(sum(x['verdict'] == 'no_answer' for x in sc), n)} | {known('gold_seen')} | {known('gold_read')} | "
              f"{med([r['_in'] for r in rs if r['_in'] is not None]):,.0f} | "
              f"{med([r['_wall'] for r in rs if r['_wall'] is not None]):.0f} | "
              f"{med([x['tools']['calls'] for x in sc]):.0f} | {sum(x['tools']['transport_errors'] for x in sc)} | "
              f"{sum(r['exit_reason'] == 'timeout' for r in rs)} |")
    if a.tasks:
        print()
        print("| task | method | correct | verdict | pred | gold | conf | calls (search/read) | input tokens | wall s |")
        print("|" + "---|" * 10)
        for r in sorted(rows, key=lambda r: (r["task_id"], r["method"])):
            x = r["score"]
            print(f"| {r['task_id']} | {r['method']} | {int(x['correct'])} | {x['verdict']} | {x['pred_arxiv'] or '-'} | "
                  f"{x['gold_arxiv']} | {x['confidence'] or '-'} | {x['tools']['calls']} ({x['tools']['arxiv_search']}/"
                  f"{x['tools']['read_paper']}) | {r['_in'] or 0:,} | {r['_wall'] or 0:.0f} |")
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(_report() if sys.argv[1:2] == ["report"] else _describe())
