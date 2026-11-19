"""E1 analysis (COMPASS_PLAN.md §4.5–4.6): the anytime shell vs the bare baselines, on LOCA.

  python3 -m bench.analysis.e1_report results/e1_loca results/e1_loca_abtest256k [--json out.json]

Reads each experiment's jobs.sqlite directly (works while an experiment is still running), merges
experiments, and reports: accuracy with Clopper–Pearson CIs; paired comparisons (exact McNemar
on discordant task-seed pairs, plus a task-class cluster bootstrap CI of the accuracy
difference); the withheld rate from the harness's final-message detector (bench/core/outcomes.py,
heuristic: spot-check before quoting); exit reasons; grace-turn / fallback use; ADAPT crashes;
tokens and wall clock.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sqlite3
import statistics
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from bench.analysis.loca_summary import PAPER, clopper_pearson

PAIRS = [("codex", "codex+anytime"), ("adapt", "adapt+anytime"), ("codex", "adapt"),
         ("codex+anytime", "adapt+anytime"),
         ("codex", "compass-base"), ("compass-base", "compass"), ("codex", "compass"), ("adapt", "compass"),
         ("codex+anytime", "compass"), ("adapt+anytime", "compass")]
ORDER = ("codex", "codex+anytime", "adapt", "adapt+anytime", "compass-base", "compass")


def load(dirs: list[Path], suffix: dict[str, str] | None = None) -> list[dict]:
    """suffix {exp dir name: tag}: that folder's methods become `method@tag`, so two versions of
    a method (e.g. COMPASS before and after a dev-split change) can be compared side by side."""
    out = {}
    suffix = suffix or {}
    for d in dirs:
        db = sqlite3.connect(d / "jobs.sqlite")
        for task_id, method, status, exit_reason, score, run_dir, attempts in db.execute(
                "SELECT task_id, method, status, exit_reason, score, run_dir, attempts FROM jobs"):
            if d.name in suffix:
                method = f"{method}@{suffix[d.name]}"
            r = {"task_id": task_id, "method": method, "status": status, "exit_reason": exit_reason,
                 "score": json.loads(score) if score else None, "run_dir": run_dir, "attempts": attempts, "exp": d.name}
            _, scale, cls, state = task_id.split("-")
            r.update(scale=scale, task_class=cls, state=state)
            k = (task_id, method)
            if k not in out or (out[k]["status"] != "done" and status == "done"):
                out[k] = r
    rows = list(out.values())
    for r in rows:
        r["solved"] = bool(r["score"] and r["score"].get("primary") == 1.0)
        r["run"] = _run_json(r["run_dir"])
    return rows


def _run_json(run_dir: str | None) -> dict:
    try:
        return json.loads((Path(run_dir) / "run.json").read_text())
    except Exception:
        return {}


def secs(run: dict) -> float | None:
    try:
        f = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))  # noqa: E731
        return (f(run["ended"]) - f(run["started"])).total_seconds()
    except Exception:
        return None


def tok(run: dict, k: str = "input_tokens") -> int | None:
    """Both runners record input/output tokens and input_tokens_details.cached_tokens."""
    u = run.get("usage")
    if not isinstance(u, dict):
        return None
    if k == "cached_input_tokens":
        v = (u.get("input_tokens_details") or {}).get("cached_tokens")
        return int(v) if v is not None else None
    return int(u[k]) if k in u else None


def mcnemar_p(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * p)


def bootstrap_diff(pairs: list[tuple[str, int, int]], n_boot: int = 10000, seed: int = 0) -> tuple[float, float]:
    """pairs: (cluster, a_solved, b_solved). Resample clusters (task class x scale)."""
    by = defaultdict(list)
    for cl, a, b in pairs:
        by[cl].append((a, b))
    keys = sorted(by)
    rng = random.Random(seed)
    diffs = []
    for _ in range(n_boot):
        sa = sb = n = 0
        for _ in keys:
            for a, b in by[rng.choice(keys)]:
                sa += a
                sb += b
                n += 1
        diffs.append((sb - sa) / n if n else 0.0)
    diffs.sort()
    return diffs[int(0.025 * n_boot)], diffs[int(0.975 * n_boot) - 1]


def pct(k, n):
    return f"{100 * k / n:.1f}" if n else "—"


def report(rows: list[dict], extra_pairs: list[tuple[str, str]] = ()) -> tuple[str, dict]:
    done = [r for r in rows if r["status"] == "done"]
    not_done = Counter((r["method"], r["status"]) for r in rows if r["status"] not in ("done", "moved"))
    methods = [m for m in ORDER if any(r["method"] == m for r in done)]
    methods += sorted({r["method"] for r in done} - set(methods))
    scales = sorted({r["scale"] for r in done}, key=lambda s: int(s.rstrip("k")))
    L, J = [], {"accuracy": {}, "paired": {}, "withheld": {}, "exits": {}, "cost": {}}

    L.append("### Accuracy\n")
    L.append("| Method | " + " | ".join(f"{s} solved | {s} acc. (95% CI) | {s} paper" for s in scales) + " | all |")
    L.append("|---|" + "---|---|---|" * len(scales) + "---|")
    for m in methods:
        cells = []
        for s in scales:
            rs = [r for r in done if r["method"] == m and r["scale"] == s]
            k, n = sum(r["solved"] for r in rs), len(rs)
            lo, hi = clopper_pearson(k, n) if n else (0, 0)
            cells.append(f"{k}/{n} | {pct(k, n)} ({100 * lo:.1f}–{100 * hi:.1f}) | {PAPER.get(m, {}).get(s, '—')}")
            J["accuracy"][f"{m}|{s}"] = {"k": k, "n": n, "ci": [lo, hi]}
        rs = [r for r in done if r["method"] == m]
        k, n = sum(r["solved"] for r in rs), len(rs)
        L.append(f"| {m} | " + " | ".join(cells) + f" | {k}/{n} = {pct(k, n)} |")
    if not_done:
        L.append(f"\nNot scored: {dict(not_done)}")

    L.append("\n### Paired comparisons (same task, scale and environment seed)\n")
    L.append("| A → B | scale | pairs | A only | B only | Δ acc. (B−A) | 95% CI (cluster bootstrap) | McNemar p |")
    L.append("|---|---|---|---|---|---|---|---|")
    idx = {(r["task_id"], r["method"]): r for r in done}
    pairs = list(PAIRS) + [p for p in extra_pairs if p not in PAIRS]
    for m in methods:  # a tagged version: against its untagged self, and the tagged base against it
        if "@" in m:
            base, tag = m.split("@", 1)
            pairs += [(base, m), ("codex", m)] + ([(f"compass-base@{tag}", m)] if base == "compass" else [])
            pairs += [(x, m) for x in ("codex+anytime", "adapt", "adapt+anytime")]
    for a, b in pairs:
        if a not in methods or b not in methods:
            continue
        for s in scales + ["all"]:
            ps = []
            for (tid, m), r in idx.items():
                if m != a or (s != "all" and r["scale"] != s):
                    continue
                rb = idx.get((tid, b))
                if rb:
                    ps.append((f"{r['task_class']}|{r['scale']}", int(r["solved"]), int(rb["solved"])))
            if not ps:
                continue
            only_a = sum(1 for _, x, y in ps if x and not y)
            only_b = sum(1 for _, x, y in ps if y and not x)
            d = (sum(y for *_, y in ps) - sum(x for _, x, _ in ps)) / len(ps)
            lo, hi = bootstrap_diff(ps)
            p = mcnemar_p(only_a, only_b)
            L.append(f"| {a} → {b} | {s} | {len(ps)} | {only_a} | {only_b} | {100 * d:+.1f} pts | "
                     f"{100 * lo:+.1f} to {100 * hi:+.1f} | {p:.3f} |")
            J["paired"][f"{a}->{b}|{s}"] = {"n": len(ps), "only_a": only_a, "only_b": only_b, "diff": d,
                                             "ci": [lo, hi], "p": p}

    L.append("\n### Withheld final messages (harness detector, heuristic)\n")
    L.append("| Method | withheld / all runs | among failures | among passes | flags (all runs) |")
    L.append("|---|---|---|---|---|")
    for m in methods:
        rs = [r for r in done if r["method"] == m]
        fm = lambda r: (r["score"] or {}).get("final_message") or {}  # noqa: E731
        w = [r for r in rs if fm(r).get("withheld")]
        fails = [r for r in rs if not r["solved"]]
        passes = [r for r in rs if r["solved"]]
        wf = sum(1 for r in fails if fm(r).get("withheld"))
        wp = sum(1 for r in passes if fm(r).get("withheld"))
        flags = Counter(f for r in rs for f in fm(r).get("flags") or [])
        L.append(f"| {m} | {len(w)}/{len(rs)} ({pct(len(w), len(rs))}%) | {wf}/{len(fails)} ({pct(wf, len(fails))}%) | "
                 f"{wp}/{len(passes)} | {dict(flags)} |")
        J["withheld"][m] = {"all": [len(w), len(rs)], "fail": [wf, len(fails)], "pass": [wp, len(passes)],
                            "flags": dict(flags)}

    L.append("\n### Exits, finalization and crashes\n")
    L.append("| Method | exit reasons | timeout answers (grace turn / answer view) | ADAPT TypeError crash | attempts > 1 |")
    L.append("|---|---|---|---|---|")
    for m in methods:
        rs = [r for r in done if r["method"] == m]
        ex = Counter(r["exit_reason"] for r in rs)
        grace = sum(1 for r in rs if r["run"].get("answer_source") == "timeout_grace")
        view = sum(1 for r in rs if r["run_dir"] and (Path(r["run_dir"]) / "anytime_fallback.json").exists())
        crash = sum(1 for r in rs if "unhashable type" in str(r["run"].get("exit_detail") or ""))
        multi = sum(1 for r in rs if (r["attempts"] or 1) > 1)
        L.append(f"| {m} | {dict(ex)} | {grace} / {view} | {crash} | {multi} |")
        J["exits"][m] = {"exit_reasons": dict(ex), "grace": grace, "answer_view": view, "crash": crash}

    L.append("\n### Cost\n")
    L.append("| Method | scale | median input tokens | median cached share | median output tokens | median wall clock |")
    L.append("|---|---|---|---|---|---|")
    for m in methods:
        for s in scales:
            rs = [r for r in done if r["method"] == m and r["scale"] == s]
            it = [t for t in (tok(r["run"]) for r in rs) if t]
            ct = [tok(r["run"], "cached_input_tokens") for r in rs]
            share = [c / i for c, i in zip(ct, (tok(r["run"]) for r in rs)) if c is not None and i]
            ot = [t for t in (tok(r["run"], "output_tokens") for r in rs) if t]
            sc = [x for x in (secs(r["run"]) for r in rs) if x]
            med = lambda xs: statistics.median(xs) if xs else None  # noqa: E731
            L.append(f"| {m} | {s} | {int(med(it) or 0):,} | {100 * (med(share) or 0):.0f}% | {int(med(ot) or 0):,} | "
                     f"{int(med(sc) or 0)} s |")
            J["cost"][f"{m}|{s}"] = {"input": med(it), "cached_share": med(share), "output": med(ot), "secs": med(sc)}

    L.append("\n### Per task class (solved of 3 environment seeds)\n")
    L.append("| Task class | " + " | ".join(f"{m} {s}" for s in scales for m in methods) + " |")
    L.append("|---|" + "---|" * (len(scales) * len(methods)))
    for cls in sorted({r["task_class"] for r in done}):
        cells = []
        for s in scales:
            for m in methods:
                rs = [r for r in done if r["method"] == m and r["scale"] == s and r["task_class"] == cls]
                cells.append(f"{sum(r['solved'] for r in rs)}/{len(rs)}" if rs else "—")
        L.append(f"| {cls} | " + " | ".join(cells) + " |")
    diag = compass_diagnostics(done)
    if diag:
        L.append("\n### COMPASS diagnostics\n")
        L.append("| Method | runs | stop-gate blocks (withhold / settle) | runs using epistemic structures | mark calls | "
                 "median final coverage | converge / finalize notices | compactions |")
        L.append("|---|---|---|---|---|---|---|---|")
        for m, d in diag.items():
            L.append(f"| {m} | {d['runs']} | {d['withhold_blocks']} / {d['settle_blocks']} | {d['epistemic_runs']} | "
                     f"{d['mark_calls']} | {d['median_final_coverage']} | {d['converge']} / {d['finalize']} | {d['compactions']} |")
        J["compass"] = diag
    return "\n".join(L), J


def compass_diagnostics(done: list[dict]) -> dict:
    out = {}
    for r in done:
        if not r["method"].startswith("compass") or not r["run_dir"]:
            continue
        st = Path(r["run_dir"]) / "compass"
        evs = []
        if (st / "hooks.log.jsonl").exists():
            for line in (st / "hooks.log.jsonl").read_text().splitlines():
                try:
                    evs.append(json.loads(line))
                except ValueError:
                    pass
        d = out.setdefault(r["method"], {"runs": 0, "withhold_blocks": 0, "settle_blocks": 0, "epistemic_runs": 0,
                                         "mark_calls": 0, "_cov": [], "converge": 0, "finalize": 0, "compactions": 0})
        d["runs"] += 1
        d["withhold_blocks"] += sum(1 for e in evs if e["event"] == "stop" and e.get("blocked") and e.get("gate") == "withhold")
        d["settle_blocks"] += sum(1 for e in evs if e["event"] == "stop" and e.get("blocked") and e.get("gate") == "settle")
        d["mark_calls"] += sum(1 for e in evs if e["event"] == "post_tool_use" and e.get("tool") == "mcp__compass__mark")
        cov = [e["coverage"] for e in evs if e["event"] == "post_tool_use" and e.get("coverage") is not None]
        if cov:
            d["epistemic_runs"] += 1
            d["_cov"].append(cov[-1])
        notices = json.loads((st / "notices.json").read_text()) if (st / "notices.json").exists() else {}
        d["converge"] += int("converge" in notices)
        d["finalize"] += sum(1 for k in notices if k.startswith("finalize"))
        d["compactions"] += len(r["run"].get("compactions") or [])
    for d in out.values():
        c = d.pop("_cov")
        d["median_final_coverage"] = round(statistics.median(c), 3) if c else None
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("exp_dirs", type=Path, nargs="+")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--suffix", action="append", default=[], metavar="DIRNAME=TAG",
                    help="tag the methods of one experiment folder as method@TAG")
    ap.add_argument("--pair", action="append", default=[], metavar="A:B",
                    help="also compare A -> B (e.g. compass-noepistemic:compass)")
    a = ap.parse_args(argv)
    text, data = report(load(a.exp_dirs, dict(x.split("=", 1) for x in a.suffix)),
                        [tuple(x.split(":", 1)) for x in a.pair])
    print(text)
    if a.json:
        a.json.write_text(json.dumps(data, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
