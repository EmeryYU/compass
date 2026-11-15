"""C4: budget-aware anytime finalization (COMPASS_PLAN.md §3.6).

Inputs: wall clock (budget.json), model usage (the proxy's requests/index.jsonl) and, with C1,
weighted coverage of required cells sampled after every tool call (coverage.jsonl).

  yield      gain in weighted coverage per minute over the last `window_s` (default 10 min)
  finalize   all required cells terminal; or >= `hard` of the wall clock used; or, after at least
             `min_observe_s` with coverage tracked, yield * (remaining - finalize_cost) < min_gain
             (continuing to the deadline is expected to add less than `min_gain` coverage). The
             yield rule needs a full window of samples and, conservatively until calibrated, at
             least `min_fraction_for_yield_stop` of the wall clock used: one hard cell can take
             ten minutes without any coverage gain.
  converge   >= `soft` of the wall clock used
  continue   otherwise

The thresholds are defaults, to be calibrated on dev splits only and frozen before test runs
(plan §4.6). They are read from <state>/config.json ("policy") when present.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

DEFAULTS = {"soft": 0.80, "hard": 0.95, "window_s": 600, "min_observe_s": 600, "finalize_cost_s": 300,
            "min_gain": 0.01, "min_fraction_for_yield_stop": 0.5}


def params(state_dir: Path) -> dict:
    p = Path(state_dir) / "config.json"
    cfg = json.loads(p.read_text()) if p.exists() else {}
    return {**DEFAULTS, **(cfg.get("policy") or {})}


def clock(state_dir: Path, now: float | None = None) -> dict | None:
    p = Path(state_dir) / "budget.json"
    if not p.exists():
        return None
    b = json.loads(p.read_text())
    now = now or time.time()
    total = max(1.0, b["deadline"] - b["started"])
    return {"elapsed_s": now - b["started"], "remaining_s": max(0.0, b["deadline"] - now),
            "fraction_used": min(1.0, (now - b["started"]) / total), "total_s": total}


def tokens(state_dir: Path) -> dict:
    """Model usage so far, from the proxy log next to the state dir (every agent request)."""
    p = Path(state_dir).parent / "requests" / "index.jsonl"
    t = {"requests": 0, "input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}
    for line in p.read_text().splitlines() if p.exists() else []:
        try:
            u = json.loads(line).get("usage") or {}
        except ValueError:
            continue
        if not u:
            continue
        t["requests"] += 1
        t["input_tokens"] += u.get("input_tokens", 0)
        t["cached_input_tokens"] += (u.get("input_tokens_details") or {}).get("cached_tokens", 0)
        t["output_tokens"] += u.get("output_tokens", 0)
    return t


def record_coverage(state_dir: Path, coverage: float | None, now: float | None = None) -> None:
    if coverage is None:
        return
    p = Path(state_dir) / "coverage.jsonl"
    now = now or time.time()
    last = None
    if p.exists():
        lines = p.read_text().splitlines()
        last = json.loads(lines[-1]) if lines else None
    if last and last["coverage"] == coverage and now - last["t"] < 60:
        return
    with open(p, "a") as f:
        f.write(json.dumps({"t": now, "coverage": coverage}) + "\n")


def samples(state_dir: Path) -> list[dict]:
    p = Path(state_dir) / "coverage.jsonl"
    out = []
    for line in p.read_text().splitlines() if p.exists() else []:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def yield_per_min(pts: list[dict], now: float, window_s: float) -> float | None:
    if not pts:
        return None
    cur = pts[-1]["coverage"]
    before = [s for s in pts if s["t"] <= now - window_s]
    if not before:  # not a full window yet
        return None
    base = before[-1]
    minutes = (now - base["t"]) / 60
    if minutes < 1:
        return None
    return (cur - base["coverage"]) / minutes


def recommend(state_dir: Path, ev: dict | None, now: float | None = None) -> dict:
    """ev: cells.evaluate(...) output, or None when C1 is off."""
    now = now or time.time()
    P, c = params(state_dir), clock(state_dir, now)
    out: dict = {"recommendation": "continue", "reason": "budget remains"}
    if c is None:
        return out
    pts = samples(state_dir)
    y = yield_per_min(pts, now, P["window_s"])
    out.update(yield_per_min=None if y is None else round(y, 5))
    tracked_s = now - pts[0]["t"] if pts else 0
    if ev and ev.get("complete"):
        out.update(recommendation="finalize", reason="every required cell is terminal")
    elif c["fraction_used"] >= P["hard"]:
        out.update(recommendation="finalize", reason=f"{int(c['fraction_used'] * 100)}% of the time is used")
    elif (ev and ev.get("coverage") is not None and y is not None and tracked_s >= P["min_observe_s"]
          and c["fraction_used"] >= P["min_fraction_for_yield_stop"]
          and y * max(0.0, c["remaining_s"] - P["finalize_cost_s"]) / 60 < P["min_gain"]):
        out.update(recommendation="finalize",
                   reason=f"diminishing returns: coverage rose {y * 10:.3f} in the last 10 min; the time left is "
                          f"expected to add less than {P['min_gain']}")
    elif c["fraction_used"] >= P["soft"]:
        out.update(recommendation="converge", reason=f"{int(c['fraction_used'] * 100)}% of the time is used")
    return out
