"""CompLit E4 (ablations of v4.1, COMPLIT_SETUP.md §10): the secondary analyses. The planned tests
are `bench.analysis.paired_report results/complit_e4 --planned ...`; this script adds:

  - first answer against final answer: the first message each run tried to stop with (the stop
    hook logs it in compass/hooks.log.jsonl, first 2,000 characters) scored by the CompLit scorer
    and compared with the run's score, for `compass` here and in §8 (complit_test);
  - today's `compass` against §8's (a retest), and each arm against §8's `codex` and
    `codex+anytime` (different day, uncorrected);
  - stops and gate blocks per run, and cost.

  python3 -m bench.analysis.complit_e4_report [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
from pathlib import Path

from bench.adapters.complit_scoring import score_completion
from bench.analysis.paired_report import boot_ci, mcnemar

E4, TEST = Path("results/complit_e4"), Path("results/complit_test")
ARMS = ["compass", "compass-nostopgate", "compass-noautodesign", "compass-base"]
REFS = ["compass", "codex", "codex+anytime"]  # §8's runs


def load(exp: Path, methods: list[str]) -> dict:
    import sqlite3
    out = {}
    for t, m, st, sc, rd in sqlite3.connect(exp / "jobs.sqlite").execute(
            "select task_id, method, status, score, run_dir from jobs"):
        if m not in methods or st != "done":
            continue
        s, rd = json.loads(sc) if sc else {}, Path(rd)
        run, stops = {}, []
        try:
            run = json.loads((rd / "run.json").read_text())
        except (OSError, ValueError):
            pass
        h = rd / "compass" / "hooks.log.jsonl"
        if h.exists():
            stops = [e for e in map(json.loads, filter(str.strip, h.read_text().splitlines()))
                     if e.get("event") == "stop"]
        u = run.get("usage") or {}
        d = ((run.get("layer") or {}).get("design") or {})
        out[(t, m)] = dict(solved=s.get("primary") == 1.0, setting=s.get("setting"), score=s, stops=stops,
                           inp=(u.get("input_tokens") or 0) + (d.get("input_tokens") or 0),
                           uncached=(u.get("input_tokens") or 0) - (u.get("cached_input_tokens") or 0)
                           + (d.get("input_tokens") or 0) - (d.get("cached_input_tokens") or 0),
                           out=(u.get("output_tokens") or 0) + (d.get("output_tokens") or 0),
                           calls=(s.get("tools") or {}).get("calls") or 0, wall=run.get("wall_clock_used_s") or 0,
                           errors=(s.get("tools") or {}).get("transport_errors") or 0)
    return out


def first_vs_final(R: dict, method: str) -> dict:
    """Per setting: first stop's answer wrong -> final right, and right -> wrong."""
    out = {}
    for (t, m), r in R.items():
        if m != method or not r["stops"]:
            continue
        sc = r["score"]
        first = score_completion(r["stops"][0].get("last_message") or "", answerable=r["setting"] == "standard",
                                 gold_arxiv=sc.get("gold_arxiv") or "")["correct"]
        c = out.setdefault(r["setting"], Counter())
        c["runs"] += 1
        c["first_right"] += first
        c["final_right"] += r["solved"]
        c["wrong_to_right"] += (not first) and r["solved"]
        c["right_to_wrong"] += first and not r["solved"]
        r["first_right"] = first
    return {k: dict(v) for k, v in sorted(out.items())}


def pair(A: dict, a: str, B: dict, b: str) -> dict:
    items = sorted({t for t, m in A if m == a} & {t for t, m in B if m == b})
    p = [(int(B[(t, b)]["solved"]), int(A[(t, a)]["solved"])) for t in items]
    w = sum(1 for x, y in p if y and not x)
    lo = sum(1 for x, y in p if x and not y)
    lo_ci, hi_ci = boot_ci(p)
    return dict(n=len(items), a=sum(y for _, y in p), b=sum(x for x, _ in p), wins=w, losses=lo,
                diff=(w - lo) / max(len(items), 1), ci=(lo_ci, hi_ci), p=mcnemar(w, lo))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    R, T = load(E4, ARMS), load(TEST, REFS)
    J: dict = {"first_vs_final": {"complit_e4 compass": first_vs_final(R, "compass"),
                                  "complit_test compass": first_vs_final(T, "compass")}}
    print("## First answer against final answer (first logged stop, scored)\n")
    for k, v in J["first_vs_final"].items():
        for s, c in v.items():
            print(f"- {k} {s}: {c['runs']} runs, first right {c['first_right']}, final right {c['final_right']}; "
                  f"wrong→right {c['wrong_to_right']}, right→wrong {c['right_to_wrong']}")
    # Without the gate a run stops once; its logged stop should be the scored answer.
    ng = [r for (t, m), r in R.items() if m == "compass-nostopgate"]
    agree = sum(1 for r in ng if r["stops"] and score_completion(
        r["stops"][-1].get("last_message") or "", answerable=r["setting"] == "standard",
        gold_arxiv=r["score"].get("gold_arxiv") or "")["correct"] == r["solved"])
    J["nostopgate_check"] = dict(runs=len(ng), stops=Counter(len(r["stops"]) for r in ng), last_stop_agrees=agree)
    # Item level: is today's `compass` first answer a good stand-in for the run without the gate?
    both = [t for (t, m) in R if m == "compass" and (t, "compass-nostopgate") in R and "first_right" in R[(t, m)]]
    tab = Counter((int(R[(t, "compass")]["first_right"]), int(R[(t, "compass-nostopgate")]["solved"])) for t in both)
    J["first_vs_nostopgate"] = {f"first {a} / nostopgate {b}": n for (a, b), n in sorted(tab.items())}
    print(f"- compass first answer vs compass-nostopgate, per item (1 = right): {J['first_vs_nostopgate']}")
    print(f"\n- compass-nostopgate: stops per run {dict(J['nostopgate_check']['stops'])}; last logged stop "
          f"scores as the final answer in {agree} of {len(ng)} runs")

    print("\n## Against §8 (complit_test, 2026-11-16; uncorrected)\n")
    J["vs_test"] = {}
    for arm in ARMS:
        for ref in REFS:
            r = pair(R, arm, T, ref)
            J["vs_test"][f"{arm} vs §8 {ref}"] = r
            print(f"- {arm} vs §8 {ref}: {r['a']} vs {r['b']} of {r['n']}, {r['wins']} / {r['losses']}, "
                  f"Δ {100 * r['diff']:+.1f} ({100 * r['ci'][0]:+.1f} to {100 * r['ci'][1]:+.1f}), p = {r['p']:.3f}")

    print("\n## Stops, blocks and cost per arm\n")
    print("| Method | runs | runs blocked ≥1 | blocks | median stops | median input | total input | uncached |"
          " output | tool calls | transport errors (runs) | median wall |\n|---|---|---|---|---|---|---|---|---|---|---|---|")
    J["cost"] = {}
    for m, D in [(m, R) for m in ARMS] + [(f"§8 {m}", T) for m in REFS]:
        rows = [r for (t, mm), r in D.items() if mm == m.removeprefix("§8 ")]
        blocks = Counter(e.get("gate") for r in rows for e in r["stops"] if e.get("blocked"))
        c = dict(runs=len(rows), runs_blocked=sum(1 for r in rows if any(e.get("blocked") for e in r["stops"])),
                 blocks=dict(blocks), median_stops=statistics.median(len(r["stops"]) for r in rows),
                 median_input=statistics.median(r["inp"] for r in rows), total_input=sum(r["inp"] for r in rows),
                 uncached=sum(r["uncached"] for r in rows), output=sum(r["out"] for r in rows),
                 calls=sum(r["calls"] for r in rows), errors=sum(r["errors"] for r in rows),
                 runs_with_errors=sum(1 for r in rows if r["errors"]), median_wall=statistics.median(r["wall"] for r in rows))
        J["cost"][m] = c
        print(f"| {m} | {c['runs']} | {c['runs_blocked']} | {dict(blocks) or '-'} | {c['median_stops']:g} | "
              f"{c['median_input'] / 1e3:.0f}K | {c['total_input'] / 1e6:.1f}M | {c['uncached'] / 1e6:.1f}M | "
              f"{c['output'] / 1e6:.2f}M | {c['calls']} | {c['errors']} ({c['runs_with_errors']}) | {c['median_wall']:.0f} s |")
    if a.json:
        Path(a.json).write_text(json.dumps(J, indent=1, default=list))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
