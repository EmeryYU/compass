"""CompLit at equal budget (COMPLIT_SETUP.md §9): COMPASS's one run per item against a majority
vote over k Codex runs of the same item.

  python3 -m bench.analysis.complit_vote --compass results/complit_test \
      --codex results/complit_test results/complit_e5 --k 10 [--secondary-k 3,5,9] [--json out.json]

Vote rule (fixed before the runs):
  * a run's vote is its verdict with the paper it names: `found:<arXiv id>` (`found:title:<title>`
    when it named a paper without an id), `no_match` or `refusal`. A run with no parsable answer
    (`no_answer`) does not vote;
  * the largest group wins. A tie goes to the group whose lowest seed is lowest, and the group's
    answer is its lowest-seed member's, scored as that run was scored. With no vote the item is
    wrong;
  * the k runs are seeds 1..k.

Reported: accuracy per setting; the planned comparison (COMPASS vs the Codex vote at --k, exact
McNemar over items, bootstrap CI of the difference); each --secondary-k vote and single Codex runs;
how many items have k scored runs; input tokens (the k Codex runs against COMPASS's one).
"""
from __future__ import annotations

import argparse
import json
import random
import sqlite3
import statistics
from collections import defaultdict
from math import comb
from pathlib import Path


def mcnemar(b: int, c: int) -> float:
    return 1.0 if b + c == 0 else min(1.0, 2 * sum(comb(b + c, i) for i in range(min(b, c) + 1)) / 2 ** (b + c))


def boot_ci(pairs: list[tuple[int, int]], n: int = 10000, seed: int = 0) -> tuple[float, float]:
    rng = random.Random(seed)
    ds = sorted(sum(y - x for x, y in (rng.choice(pairs) for _ in pairs)) / len(pairs) for _ in range(n))
    return ds[int(0.025 * n)], ds[int(0.975 * n) - 1]


def vote_key(score: dict) -> str | None:
    v = score.get("verdict")
    if v == "found":
        pid = score.get("pred_arxiv") or ""
        return f"found:{pid}" if pid else "found:title:" + " ".join(str(score.get("answer_title") or "").casefold().split())
    if v in ("no_match", "refusal"):
        return v
    return None


def vote(runs: list[tuple[int, dict]]) -> dict | None:
    """runs: (seed, score). Returns the winning run's score, or None when no run voted."""
    groups: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    for seed, sc in sorted(runs, key=lambda r: r[0]):
        k = vote_key(sc)
        if k is not None:
            groups[k].append((seed, sc))
    if not groups:
        return None
    best = max(groups.values(), key=lambda g: (len(g), -g[0][0]))
    return best[0][1]


def load(exp: Path, method: str) -> dict[str, dict[int, dict]]:
    out: dict[str, dict[int, dict]] = defaultdict(dict)
    for t, s, rd, sc in sqlite3.connect(exp / "jobs.sqlite").execute(
            "select task_id, seed, run_dir, score from jobs where method=? and status='done'", (method,)):
        run = json.loads((Path(rd) / "run.json").read_text())
        out[t][int(s)] = {**json.loads(sc), "_input": (run.get("usage") or {}).get("input_tokens") or 0}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--compass", type=Path, required=True)
    ap.add_argument("--compass-method", default="compass")
    ap.add_argument("--codex", type=Path, nargs="+", required=True)
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--secondary-k", default="3,5,9")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    C = {t: v[1] for t, v in load(a.compass, a.compass_method).items() if 1 in v}
    X: dict[str, dict[int, dict]] = defaultdict(dict)
    for e in a.codex:
        for t, v in load(e, "codex").items():
            for s, sc in v.items():
                if s in X[t]:
                    raise SystemExit(f"{t} codex seed {s} appears in more than one experiment")
                X[t][s] = sc
    items = sorted(C)
    ks = [a.k] + [int(x) for x in a.secondary_k.split(",") if x.strip()]
    J: dict = {"items": len(items), "k": a.k, "votes": {}, "planned": {}, "coverage": {}}

    def voted(t: str, k: int) -> int:
        w = vote([(s, sc) for s, sc in X[t].items() if s <= k])
        return int(bool(w and w.get("correct")))

    def acc_row(name: str, f) -> dict:
        by = defaultdict(list)
        for t in items:
            by[C[t]["setting"]].append(f(t))
        r = {st: sum(v) for st, v in sorted(by.items())}
        r["all"] = sum(sum(v) for v in by.values())
        print(f"| {name} | " + " | ".join(f"{r[st]}/{len(by[st])}" for st in sorted(by)) + f" | {r['all']}/{len(items)} |")
        return r

    print(f"{len(items)} items. Codex runs per item: " +
          ", ".join(f"{n} runs: {c} items" for n, c in sorted(
              {n: sum(1 for t in items if len([s for s in X[t] if s <= a.k]) == n) for n in range(a.k + 1)}.items()) if c))
    print("\n| method | " + " | ".join(sorted({C[t]['setting'] for t in items})) + " | all |")
    print("|---|" + "---|" * (len({C[t]['setting'] for t in items}) + 1))
    J["compass"] = acc_row("`compass` (1 run)", lambda t: int(bool(C[t].get("correct"))))
    J["codex_single"] = {s: acc_row(f"`codex` seed {s}", lambda t, s=s: int(bool(X[t].get(s, {}).get("correct"))))
                         for s in (1,)}
    for k in sorted(set(ks)):
        J["votes"][k] = acc_row(f"`codex` vote of {k}", lambda t, k=k: voted(t, k))
    J["votes"]["any_of_k"] = acc_row(f"`codex` any of {a.k} correct (oracle)",
                                     lambda t: int(any(sc.get("correct") for s, sc in X[t].items() if s <= a.k)))

    def compare(k: int) -> dict:
        ps = [(voted(t, k), int(bool(C[t].get("correct")))) for t in items]
        b = sum(1 for x, y in ps if y and not x)
        c = sum(1 for x, y in ps if x and not y)
        lo, hi = boot_ci(ps)
        d = sum(y - x for x, y in ps) / len(ps)
        print(f"\n`compass` vs `codex` vote of {k}: compass wins / losses {b} / {c}, "
              f"diff {100 * d:+.1f} pts (95% CI {100 * lo:+.1f} to {100 * hi:+.1f}), McNemar p = {mcnemar(b, c):.3f}")
        return {"wins": b, "losses": c, "diff": d, "ci": [lo, hi], "p": mcnemar(b, c)}

    J["planned"] = compare(a.k)
    J["secondary"] = {k: compare(k) for k in sorted(set(ks) - {a.k})}
    ci = sum(C[t]["_input"] for t in items)
    xi = sum(sc["_input"] for t in items for s, sc in X[t].items() if s <= a.k)
    x1 = sum(X[t][1]["_input"] for t in items if 1 in X[t])
    print(f"\ninput tokens: compass {ci / 1e6:.1f}M; codex seed 1 {x1 / 1e6:.1f}M ({ci / max(1, x1):.1f}x less than compass); "
          f"codex seeds 1..{a.k} {xi / 1e6:.1f}M ({xi / max(1, ci):.2f}x compass)")
    print(f"median input per item: compass {statistics.median(C[t]['_input'] for t in items) / 1e3:.0f}K; "
          f"codex {a.k} runs {statistics.median(sum(sc['_input'] for s, sc in X[t].items() if s <= a.k) for t in items) / 1e3:.0f}K")
    J["tokens"] = {"compass": ci, "codex_seed1": x1, "codex_k": xi}
    if a.json:
        Path(a.json).write_text(json.dumps(J, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
