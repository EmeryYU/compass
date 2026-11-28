"""Figures and the cost table for the write-up, from the test runs in results/.

  python3 -m bench.analysis.figures [--out figures]

Needs matplotlib; the rest of bench/ uses only the standard library. It reads the same runs as the
reports' tables:
- single runs: each experiment's jobs.sqlite and run.json, as bench.analysis.baselines_report does;
- the equal-budget arms: the vote results in results/officeqa_e5_summary.json,
  results/complit_e5_summary.json and results/dataspace_e5_summary.json, with tokens summed over
  the runs each vote used, and LOCA's `codex+recheck` runs (E2_REPORT.md, E2g).

For each figure it writes a PDF (fonts embedded, for the paper) and a PNG (for the poster):
- fig_main: accuracy of every method on the four test splits, with 95% Clopper-Pearson intervals;
- fig_cost: accuracy against input tokens per item, with Codex's equal-budget arm;
- fig_ablation: what removing a component costs, on LOCA (E2e) and OfficeQA (E4);
- fig_loca_scale: LOCA accuracy by context scale for COMPASS, Codex, Codex re-checking (E2g) and
  Codex without code-only mode (`codex-nocode`, BASELINES_REPORT.md).
It also writes cost_table.md, cost_table.tex and figure_data.csv, which holds every plotted number.

Input tokens include cached input, as in every report. An item is a LOCA environment, an OfficeQA
question, a CompLit item or a DataSpace run (45 tasks x 2 seeds). A vote's cost per item is the sum
over the runs it votes on.
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import statistics
from datetime import datetime
from pathlib import Path

from bench.analysis.e1_report import bootstrap_diff
from bench.analysis.loca_summary import clopper_pearson
from bench.analysis.paired_report import boot_ci, mcnemar

PROJECT = Path(__file__).resolve().parents[2]
RES = PROJECT / "results"

# Chart tokens (light, print). Blue marks COMPASS, orange Codex at equal budget, gray every other
# method; text stays in the ink tokens.
BLUE, ORANGE, GRAY = "#2a78d6", "#eb6834", "#898781"
INK, INK2, MUTED, GRID, AXIS = "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"

MAIN_ORDER = ["COMPASS", "Codex", "Codex + anytime", "ADAPT", "Codex w/o code-only", "Codex + CLM",
              "Codex + Scroll"]


def _two(exp: str, method: str) -> list:
    """LOCA's 130 environments are two experiments: 78 test and 52 fresh."""
    return [(f"{exp}_loca_test", method, None), (f"{exp}_loca_fresh", method, None)]


BENCHES = [
    dict(name="LOCA", items=130, arms={
        "COMPASS": _two("e2d", "compass"),
        "Codex": _two("e2d", "codex"),
        "Codex + anytime": _two("e2d", "codex+anytime"),
        "ADAPT": _two("e2f", "adapt"),
        "Codex w/o code-only": _two("nocode", "codex-nocode"),
        "Codex + CLM": _two("baselines", "codex+clm"),
        "Codex + Scroll": _two("baselines", "codex+scroll"),
    }, budget=dict(label="Codex re-checking", per_item=1, runs=_two("e2g", "codex+recheck"))),
    dict(name="OfficeQA Pro", items=110, arms={
        "COMPASS": [("officeqa_test", "compass", None)],
        "Codex": [("officeqa_test", "codex", None)],
        "Codex + anytime": [("officeqa_test", "codex+anytime", None)],
        "ADAPT": [("officeqa_test", "adapt", None)],
        "Codex w/o code-only": [("nocode_officeqa_test", "codex-nocode", None)],
        "Codex + CLM": [("baselines_officeqa_test", "codex+clm", None)],
        "Codex + Scroll": [("baselines_officeqa_test", "codex+scroll", None)],
    }, budget=dict(label="Codex, majority of 3", per_item=3,
                   runs=[("officeqa_test", "codex", {1}), ("officeqa_e5", "codex", {2, 3})],
                   solved=lambda: json.loads((RES / "officeqa_e5_summary.json").read_text())["vote"]["0"])),
    dict(name="CompLit", items=120, arms={
        "COMPASS": [("complit_test", "compass", None)],
        "Codex": [("complit_test", "codex", None)],
        "Codex + anytime": [("complit_test", "codex+anytime", None)],
        "ADAPT": [("complit_test", "adapt", None)],
        "Codex w/o code-only": [("nocode_complit_test", "codex-nocode", None)],
        "Codex + CLM": [("baselines_complit_test", "codex+clm", None)],
        "Codex + Scroll": [("baselines_complit_test", "codex+scroll", None)],
    }, budget=dict(label="Codex, vote of 10", per_item=10,
                   runs=[("complit_test", "codex", {1}), ("complit_e5", "codex", set(range(2, 11)))],
                   solved=lambda: json.loads((RES / "complit_e5_summary.json").read_text())["votes"]["10"]["all"])),
    dict(name="DataSpace", items=90, arms={
        "COMPASS": [("dataspace_test", "compass-noviews", None)],
        "Codex": [("dataspace_test", "codex", None)],
        "Codex + anytime": [("dataspace_test2", "codex+anytime", None)],
        "ADAPT": [("dataspace_test2", "adapt", None)],
        "Codex w/o code-only": [("nocode_dataspace_test", "codex-nocode", None)],
        "Codex + CLM": [("baselines_dataspace_test", "codex+clm", None)],
        "Codex + Scroll": [("baselines_dataspace_test", "codex+scroll", None)],
    }, budget=dict(label="Codex, majority of 3", per_item=3,
                   runs=[("dataspace_test", "codex", {1, 2}), ("dataspace_e5", "codex", {3, 4, 5, 6})],
                   solved=lambda: json.loads((RES / "dataspace_e5_summary.json").read_text())["planned"]["solved"][1])),
]

ABLATIONS = [
    dict(bench="LOCA", items=130, ref=_two("e2e", "compass"), arms=[
        ("Epistemic state off", _two("e2e", "compass-noepistemic")),
        ("Stop-time check off", _two("e2e", "compass-nobudget")),
    ], cluster=True),
    dict(bench="OfficeQA Pro", items=110, ref=[("officeqa_e4", "compass", None)], arms=[
        ("Design call off", [("officeqa_e4", "compass-noautodesign", None)]),
        ("Stop gate off", [("officeqa_e4", "compass-nostopgate", None)]),
    ], cluster=False),
    dict(bench="CompLit", items=120, ref=[("complit_e4", "compass", None)], arms=[
        ("Design call off", [("complit_e4", "compass-noautodesign", None)]),
        ("Stop gate off", [("complit_e4", "compass-nostopgate", None)]),
        ("Base layer only", [("complit_e4", "compass-base", None)]),
    ], cluster=False),
]


def _wall(run: dict) -> float:
    if run.get("wall_clock_used_s"):
        return float(run["wall_clock_used_s"])
    try:  # ADAPT's run.json has only start and end times
        t = [datetime.fromisoformat(run[k].replace("Z", "+00:00")) for k in ("started", "ended")]
        return (t[1] - t[0]).total_seconds()
    except (KeyError, ValueError, AttributeError):
        return 0.0


def load_runs(sources: list) -> list[dict]:
    """Every scored run of the given (experiment, method, seeds) sources."""
    out = []
    for exp, method, seeds in sources:
        db = sqlite3.connect(RES / exp / "jobs.sqlite")
        for t, seed, st, sc, rd in db.execute(
                "select task_id, seed, status, score, run_dir from jobs where method=?", (method,)):
            if seeds is not None and seed not in seeds:
                continue
            if st != "done":
                raise SystemExit(f"{exp}: {t} seed {seed} {method} is {st}, not done")
            run = json.loads((Path(rd) / "run.json").read_text())
            out.append(dict(task=t, seed=seed, solved=(json.loads(sc) if sc else {}).get("primary") == 1.0,
                            inp=(run.get("usage") or {}).get("input_tokens") or 0, wall=_wall(run)))
    if not out:
        raise SystemExit(f"no runs for {sources}")
    return out


def arm_stats(runs: list[dict], items: int, per_item: int = 1, solved: int | None = None) -> dict:
    if len(runs) != items * per_item:
        raise SystemExit(f"expected {items * per_item} runs, found {len(runs)}")
    k = sum(r["solved"] for r in runs) if solved is None else int(solved)
    lo, hi = clopper_pearson(k, items)
    total = sum(r["inp"] for r in runs)
    return dict(k=k, n=items, acc=100 * k / items, lo=100 * lo, hi=100 * hi, total=total,
                per_item=total / items, median_run=statistics.median(r["inp"] for r in runs),
                median_wall=statistics.median(r["wall"] for r in runs), per=per_item)


def collect() -> dict:
    data = {}
    for b in BENCHES:
        arms = {name: arm_stats(load_runs(src), b["items"]) for name, src in b["arms"].items()}
        bu = b["budget"]
        solved = bu["solved"]() if "solved" in bu else None
        arms[bu["label"]] = arm_stats(load_runs(bu["runs"]), b["items"], bu["per_item"], solved)
        arms[bu["label"]]["budget"] = True
        for a in arms.values():
            a["ratio"] = a["total"] / arms["COMPASS"]["total"]
        data[b["name"]] = arms
    return data


def _scale(task: str) -> str:
    return task.split("-")[1]


def collect_ablations() -> list[dict]:
    rows = []
    for ab in ABLATIONS:
        ref = {(r["task"], r["seed"]): r["solved"] for r in load_runs(ab["ref"])}
        for label, src in ab["arms"]:
            arm = {(r["task"], r["seed"]): r["solved"] for r in load_runs(src)}
            keys = sorted(ref)
            if sorted(arm) != keys or len(keys) != ab["items"]:
                raise SystemExit(f"{ab['bench']} {label}: items do not pair")
            w = sum(arm[k] and not ref[k] for k in keys)
            l_ = sum(ref[k] and not arm[k] for k in keys)
            d = 100 * (sum(arm.values()) - sum(ref.values())) / len(keys)
            if ab["cluster"]:  # LOCA: task class x scale, as e1_report
                lo, hi = bootstrap_diff([(k[0].split("-", 2)[2].rsplit("-", 1)[0] + "|" + _scale(k[0]),
                                          int(ref[k]), int(arm[k])) for k in keys])
            else:
                lo, hi = boot_ci([(int(ref[k]), int(arm[k])) for k in keys])
            rows.append(dict(bench=ab["bench"], arm=label, ref_k=sum(ref.values()), k=sum(arm.values()),
                             n=len(keys), wins=w, losses=l_, delta=d, lo=100 * lo, hi=100 * hi,
                             p=mcnemar(w, l_)))
    return rows


def collect_loca_scale() -> dict:
    series = {"COMPASS": _two("e2d", "compass"), "Codex re-checking": _two("e2g", "codex+recheck"),
              "Codex": _two("e2d", "codex"), "Codex w/o code-only": _two("nocode", "codex-nocode")}
    out = {}
    for name, src in series.items():
        by: dict = {}
        for r in load_runs(src):
            s = by.setdefault(_scale(r["task"]), [0, 0])
            s[0] += r["solved"]
            s[1] += 1
        out[name] = by
    return out


# ---------------------------------------------------------------- plotting

def _style(plt) -> None:
    plt.rcParams.update({
        "font.family": "sans-serif", "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
        "font.size": 7.5, "axes.titlesize": 8, "axes.titleweight": "bold", "axes.titlecolor": INK,
        "axes.labelsize": 7.5, "axes.labelcolor": INK2, "xtick.labelsize": 7, "ytick.labelsize": 7.5,
        "xtick.color": AXIS, "ytick.color": AXIS, "xtick.labelcolor": INK2, "ytick.labelcolor": INK,
        "axes.edgecolor": AXIS, "axes.linewidth": 0.6, "axes.spines.top": False,
        "axes.spines.right": False, "axes.facecolor": "white", "figure.facecolor": "white",
        "xtick.major.width": 0.6, "ytick.major.width": 0.6, "xtick.major.size": 2.5,
        "legend.frameon": False, "legend.fontsize": 7,
        "pdf.fonttype": 42, "ps.fonttype": 42, "savefig.dpi": 300,
    })


def _grid(ax, axis: str = "x") -> None:
    ax.grid(True, axis=axis, color=GRID, linewidth=0.5, linestyle="-")
    ax.set_axisbelow(True)


def _save(fig, out: Path, name: str) -> None:
    for ext in ("pdf", "png"):
        fig.savefig(out / f"{name}.{ext}", bbox_inches="tight", pad_inches=0.03)


def _tok(x: float, _pos=None) -> str:
    return f"{x / 1000:g}M" if x >= 1000 else f"{x:g}K"


def fig_main(plt, data: dict, out: Path) -> None:
    fig, axes = plt.subplots(1, 4, figsize=(6.3, 2.1), sharey=True)
    for ax, (bench, arms) in zip(axes, data.items()):
        for i, name in enumerate(MAIN_ORDER):
            a = arms[name]
            c = BLUE if name == "COMPASS" else GRAY
            ax.plot([a["lo"], a["hi"]], [i, i], color=c, linewidth=1.2, solid_capstyle="round", zorder=2)
            ax.plot(a["acc"], i, "o", markersize=5.5, color=c, markeredgecolor="white",
                    markeredgewidth=1.0, zorder=3)
            if name == "COMPASS":
                ax.annotate(f"{a['acc']:.1f}", (a["hi"], i), xytext=(3, 0), textcoords="offset points",
                            va="center", ha="left", fontsize=7, color=INK)
        lo = min(a["lo"] for a in arms.values() if not a.get("budget"))
        hi = max(a["hi"] for a in arms.values() if not a.get("budget"))
        ax.set_xlim(max(0, 10 * int(lo // 10)), 10 * int(hi // 10 + 1) + 4)
        ax.set_title(f"{bench} ({arms['COMPASS']['n']})", loc="left", pad=4)
        _grid(ax)
        ax.spines["left"].set_visible(False)
        ax.tick_params(axis="y", length=0)
    axes[0].set_yticks(range(len(MAIN_ORDER)), MAIN_ORDER)
    axes[0].invert_yaxis()
    fig.supxlabel("Accuracy (%), one run per item, with 95% interval", fontsize=7.5, color=INK2, y=-0.04)
    fig.subplots_adjust(wspace=0.12)
    _save(fig, out, "fig_main")
    plt.close(fig)


# Label placement (offset in points, alignment) for fig_cost; the default is to the right of the point.
COST_LABEL = {
    ("LOCA", "Codex"): (-5, 0, "right"), ("LOCA", "Codex + anytime"): (4, 5, "left"),
    ("LOCA", "ADAPT"): (4, -5, "left"), ("LOCA", "Codex w/o code-only"): (-5, 0, "right"),
    ("OfficeQA Pro", "Codex"): (-5, 0, "right"), ("OfficeQA Pro", "ADAPT"): (4, 4, "left"),
    ("OfficeQA Pro", "Codex + anytime"): (4, -3, "left"), ("OfficeQA Pro", "Codex + CLM"): (4, 5, "left"),
    ("OfficeQA Pro", "Codex, majority of 3"): (0, -8, "center"),
    ("CompLit", "ADAPT"): (0, 6, "center"), ("CompLit", "Codex + CLM"): (-5, 0, "right"),
    ("CompLit", "Codex, vote of 10"): (0, -8, "center"), ("CompLit", "Codex w/o code-only"): (4, -10, "left"),
    ("DataSpace", "Codex"): (-5, 0, "right"), ("DataSpace", "Codex + CLM"): (4, 5, "left"),
    ("DataSpace", "ADAPT"): (4, 4, "left"), ("DataSpace", "Codex + Scroll"): (4, -3, "left"),
    ("DataSpace", "Codex, majority of 3"): (5, -3, "left"),
}


def fig_cost(plt, data: dict, out: Path) -> None:
    from matplotlib.lines import Line2D
    from matplotlib.ticker import FixedLocator, FuncFormatter, NullLocator
    fig, axes = plt.subplots(2, 2, figsize=(6.3, 4.3))
    for ax, (bench, arms) in zip(axes.flat, data.items()):
        for name, a in arms.items():
            c = BLUE if name == "COMPASS" else ORANGE if a.get("budget") else GRAY
            x, y = a["per_item"] / 1e3, a["acc"]
            ax.plot(x, y, "o", markersize=6 if c != GRAY else 5, color=c, markeredgecolor="white",
                    markeredgewidth=1.0, zorder=4 if c != GRAY else 3)
            dx, dy, ha = COST_LABEL.get((bench, name), (5, 0, "left"))
            ax.annotate(name, (x, y), xytext=(dx, dy), textcoords="offset points", ha=ha, va="center",
                        fontsize=6.5, color=INK if c != GRAY else INK2,
                        fontweight="bold" if name == "COMPASS" else "normal")
        ax.set_xscale("log")
        xs = [a["per_item"] / 1e3 for a in arms.values()]
        x0, x1 = min(xs) / 1.6, max(xs) * 2.7  # room for the labels right of the points
        ax.set_xlim(x0, x1)
        ticks = [t for t in (50, 100, 200, 500, 1000, 2000, 5000) if x0 <= t <= x1]
        ax.xaxis.set_major_locator(FixedLocator(ticks))
        ax.xaxis.set_minor_locator(NullLocator())
        ax.xaxis.set_major_formatter(FuncFormatter(_tok))
        ys = [a["acc"] for a in arms.values()]
        ax.set_ylim(5 * int(min(ys) // 5) - 3, 5 * int(max(ys) // 5 + 1) + 2)
        ax.set_title(f"{bench} ({arms['COMPASS']['n']})", loc="left", pad=4)
        _grid(ax, "both")
    for ax in axes[:, 0]:
        ax.set_ylabel("Accuracy (%)")
    for ax in axes[1]:
        ax.set_xlabel("Input tokens per item, cached included (log scale)")
    key = [(BLUE, "COMPASS, one run"), (ORANGE, "Codex given about COMPASS's tokens"),
           (GRAY, "Other methods, one run")]
    fig.legend([Line2D([], [], marker="o", linestyle="", color=c, markeredgecolor="white", markersize=6)
                for c, _ in key], [t for _, t in key], loc="upper left", bbox_to_anchor=(0.06, 1.0),
               ncol=3, handletextpad=0.3, columnspacing=1.6)
    fig.subplots_adjust(top=0.9, hspace=0.42, wspace=0.18)
    _save(fig, out, "fig_cost")
    plt.close(fig)


def fig_ablation(plt, rows: list[dict], out: Path) -> None:
    # A half-row gap between benchmarks.
    ys, y = [], 0.0
    for i, r in enumerate(rows):
        if i and r["bench"] != rows[i - 1]["bench"]:
            y += 0.5
        ys.append(y)
        y += 1
    fig, ax = plt.subplots(figsize=(3.1, 0.55 + 0.25 * ys[-1] + 0.25))
    for y, r in zip(ys, rows):
        ax.plot([r["lo"], r["hi"]], [y, y], color=BLUE, linewidth=1.2, solid_capstyle="round", zorder=2)
        ax.plot(r["delta"], y, "o", markersize=5.5, color=BLUE, markeredgecolor="white",
                markeredgewidth=1.0, zorder=3)
    ax.axvline(0, color=AXIS, linewidth=0.8, zorder=1)
    ax.set_xlim(-5 * int(-min(r["lo"] for r in rows) // 5 + 1), max(10, 5 * int(max(r["hi"] for r in rows) // 5 + 1)))
    ax.set_yticks(ys, [f"{r['bench'].split()[0]}: {r['arm'].lower()}" for r in rows])
    ax.set_ylim(ys[-1] + 0.6, -0.6)
    # Two columns right of the plot: Δ (right-aligned) and wins / losses with the McNemar p.
    for text, dx, ha in (("Δ", 26, "right"), ("better / worse, p", 31, "left")):
        ax.annotate(text, (1.0, -0.95), xycoords=("axes fraction", "data"), xytext=(dx, 0),
                    textcoords="offset points", va="center", ha=ha, fontsize=6.5, color=MUTED, annotation_clip=False)
    for y, r in zip(ys, rows):
        sign = "−" if r["delta"] < 0 else "+"
        p = f"{r['p']:.2f}" if r["p"] >= 0.01 else f"{r['p']:.3f}"
        for text, dx, ha in ((f"{sign}{abs(r['delta']):.1f}", 26, "right"), (f"{r['wins']} / {r['losses']}, {p}", 31, "left")):
            ax.annotate(text, (1.0, y), xycoords=("axes fraction", "data"), xytext=(dx, 0), textcoords="offset points",
                        va="center", ha=ha, fontsize=6.5, color=INK2)
    _grid(ax)
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0)
    ax.set_xlabel("Change in accuracy vs full COMPASS, same day (points)")
    _save(fig, out, "fig_ablation")
    plt.close(fig)


def fig_loca_scale(plt, scale: dict, out: Path) -> None:
    order = ["8k", "16k", "128k", "256k"]
    # (color, marker, line style, z-order, horizontal nudge): Codex and Codex re-checking tie at 256K.
    style = {"COMPASS": (BLUE, "o", "-", 5, 0.0), "Codex re-checking": (ORANGE, "s", "-", 4, 0.06),
             "Codex": (GRAY, "^", "-", 3, -0.06), "Codex w/o code-only": (GRAY, "v", (0, (3, 1.5)), 2, 0.0)}
    fig, ax = plt.subplots(figsize=(3.1, 2.2))
    for name, by in scale.items():
        c, m, ls, z, dx = style[name]
        ys = [100 * by[s][0] / by[s][1] for s in order]
        ax.plot([i + dx for i in range(4)], ys, color=c, linewidth=1.5, linestyle=ls, solid_joinstyle="round",
                solid_capstyle="round", dash_capstyle="round", marker=m, markersize=5.5,
                markeredgecolor="white", markeredgewidth=1.0, label=name, zorder=z)
    n = scale["COMPASS"]
    ax.set_xticks(range(4), [f"{s.upper()}\n({n[s][1]})" for s in order])
    ax.set_xlim(-0.3, 3.3)
    ax.set_ylim(0, 90)
    ax.set_ylabel("Accuracy (%)")
    ax.set_xlabel("Context scale (environments)")
    _grid(ax, "y")
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, handlelength=2.2, columnspacing=1.2,
              borderaxespad=0.2)
    _save(fig, out, "fig_loca_scale")
    plt.close(fig)


# ---------------------------------------------------------------- tables

def _k(x: float) -> str:
    return f"{x / 1e6:.2f}M" if x >= 1e6 else f"{x / 1e3:,.0f}K"


def _arm_label(name: str, a: dict) -> str:
    return f"{name} ({a['per']} runs per item)" if a["per"] > 1 else name


def write_tables(data: dict, rows: list[dict], scale: dict, out: Path) -> None:
    md = ["| Benchmark | Method | Solved | Accuracy | Input per item | vs COMPASS | Median input per run | Median wall clock per run |",
          "|---|---|---|---|---|---|---|---|"]
    tex = [r"\begin{tabular}{llrrrrrr}", r"\toprule",
           r"Benchmark & Method & Solved & Acc.\ (\%) & Input / item & vs.\ COMPASS & Median input / run & Median wall / run \\",
           r"\midrule"]
    for bi, (bench, arms) in enumerate(data.items()):
        names = MAIN_ORDER + [n for n, a in arms.items() if a.get("budget")]
        for i, name in enumerate(names):
            a = arms[name]
            label = _arm_label(name, a)
            md.append(f"| {bench if i == 0 else ''} | {label} | {a['k']}/{a['n']} | {a['acc']:.1f}% | "
                      f"{_k(a['per_item'])} | {a['ratio']:.2f}× | {_k(a['median_run'])} | {a['median_wall']:.0f} s |")
            tex.append(f"{bench if i == 0 else ''} & {label} & {a['k']}/{a['n']} & {a['acc']:.1f} & "
                       f"{_k(a['per_item'])} & {a['ratio']:.2f}$\\times$ & {_k(a['median_run'])} & {a['median_wall']:.0f}\\,s \\\\")
        if bi < len(data) - 1:
            tex.append(r"\midrule")
    tex += [r"\bottomrule", r"\end{tabular}"]
    (out / "cost_table.md").write_text("\n".join(md) + "\n")
    (out / "cost_table.tex").write_text("\n".join(tex) + "\n")
    with open(out / "figure_data.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["figure", "benchmark", "series", "x", "solved", "n", "accuracy_pct", "ci_lo_pct",
                    "ci_hi_pct", "input_tokens_total", "input_tokens_per_item", "median_input_per_run",
                    "median_wall_s", "runs_per_item", "tokens_vs_compass", "wins", "losses", "p"])
        for bench, arms in data.items():
            for name, a in arms.items():
                w.writerow(["main+cost", bench, name, "", a["k"], a["n"], f"{a['acc']:.2f}", f"{a['lo']:.2f}",
                            f"{a['hi']:.2f}", a["total"], f"{a['per_item']:.0f}", f"{a['median_run']:.0f}",
                            f"{a['median_wall']:.0f}", a["per"], f"{a['ratio']:.3f}", "", "", ""])
        for r in rows:
            w.writerow(["ablation", r["bench"], r["arm"], "", r["k"], r["n"], f"{r['delta']:.2f}",
                        f"{r['lo']:.2f}", f"{r['hi']:.2f}", "", "", "", "", 1, "", r["wins"], r["losses"],
                        f"{r['p']:.3f}"])
        for name, by in scale.items():
            for s in ("8k", "16k", "128k", "256k"):
                k, n = by[s]
                w.writerow(["loca_scale", "LOCA", name, s, k, n, f"{100 * k / n:.2f}"] + [""] * 11)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(PROJECT / "figures"))
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _style(plt)
    data, rows, scale = collect(), collect_ablations(), collect_loca_scale()
    fig_main(plt, data, out)
    fig_cost(plt, data, out)
    fig_ablation(plt, rows, out)
    fig_loca_scale(plt, scale, out)
    write_tables(data, rows, scale, out)
    print((out / "cost_table.md").read_text())
    for r in rows:
        print(f"{r['bench']:12s} {r['arm']:22s} {r['k']}/{r['n']} vs {r['ref_k']}  {r['wins']}/{r['losses']}  "
              f"{r['delta']:+.1f} ({r['lo']:+.1f} to {r['hi']:+.1f})  p={r['p']:.3f}")
    print("wrote", ", ".join(sorted(p.name for p in out.iterdir())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
