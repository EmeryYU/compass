"""OfficeQA Pro adapter: exact numbers from 697 U.S. Treasury Bulletins, corpus-only.

Data: Hugging Face `databricks/officeqa` at revision 763a8366 (gated "auto"; CC BY-SA 4.0), under
third_party/officeqa_data.nosync (the .nosync suffix keeps iCloud from evicting it). Scorer:
`reward.py` from github.com/databricks/officeqa @ 7b9a3c15 (Apache 2.0), under
third_party/officeqa_repo, loaded from that file after a checksum check. See OFFICEQA_SETUP.md.

Protocol (COMPASS_PLAN.md §4.3, primary setting "corpus-only"):
  - Questions: `officeqa_pro.csv` (133, all "hard"); `question_set = "full"` adds the 113 easy ones.
  - Corpus: the official transformed text (`treasury_bulletins_parsed/transformed/*.txt`, one file
    per issue, tables as Markdown), the same for every method, through one stdio MCP server
    (bench/adapters/corpus_mcp.py: list_files / search / read). No web access, no PDFs.
  - Prompt: the question, a short description of the corpus and tools, and the answer contract
    of `reward.py`: the final answer alone inside <FINAL_ANSWER></FINAL_ANSWER>, on one line.
  - Budget: the harness's wall clock (60 min by default).
  - Scoring: `reward.score_answer(answer, final message, tolerance)` on result/answer.txt. The
    headline is tolerance 0 (exact after normalization); 0.1%, 1% and 5% are reported too. A run
    with no tagged answer scores 0 (the scorer's own rule: the whole message is not one line).

Sampling: questions are split into dev and test by a salted hash of their uid (dev_frac 0.2), then
ordered by another salted hash, so a smaller sample is a prefix of a larger one.

Extended dev (added 2026-11-17 for C2/C3 development; the Pro test split is unchanged):
  dev_ext    the Pro dev questions plus the easy (non-Pro) questions outside the check set
  dev_check  the rest of the easy questions (a third, by another salted hash), kept for one final
             check before a version is frozen
  The easy questions are not in the Pro set, so neither split touches Pro test.

benchmark_args:
  question_set   "pro" (default) | "full"
  split          "test" (default) | "dev" | "all" | "dev_ext" | "dev_check" (these two ignore question_set)
  n              at most this many questions (default: all of the split)
  ids            explicit uids instead of a sample (e.g. ["UID0001"])
  seed           salt (default 20261115); dev_frac (default 0.2)
  wall_clock_s   default 3600
"""
from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

from bench.core.task import Prepared, Task

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
DATA = PROJECT / "third_party" / "officeqa_data.nosync"
CORPUS = DATA / "treasury_bulletins_parsed" / "transformed"
REWARD = PROJECT / "third_party" / "officeqa_repo" / "reward.py"
MCP_SCRIPT = HERE / "corpus_mcp.py"
HF_REVISION = "763a8366abf2a3605c381d53586d844dc60fa756"
REPO_COMMIT = "7b9a3c154ef9fb40215bb67934afc43e6799de16"
SHA256 = {
    "pro": "367ed0435864628c5aa8bc2379ae63804e33cb13db1a18b34afa4333b835738c",
    "full": "b5eb1ce0cb343842bccb2f5b067793b4ed90e03e8bf64cb0d40d759bb768ff77",
    "reward": "0d91698c87df6d889339aac36f63ae0966607f169890b0bf8b472b26bfe8138f",
}
SEED = 20261115
CHECK_FRAC = 1 / 3   # share of the easy questions held out as dev_check
TOLERANCES = (0.0, 0.001, 0.01, 0.05)

PROMPT = """Answer the question below from the U.S. Treasury Bulletin corpus: 697 issues (1939-2025), one text \
file per issue, named treasury_bulletin_<year>_<month>.txt, converted from the scanned PDFs (tables appear as \
Markdown tables). You have three tools over this corpus: list_files lists file names; search finds the lines \
that contain a phrase (or a regular expression) and returns them as file:line: text; read returns numbered \
lines of one file. There is no web access.

Question:
\"\"\"
{question}
\"\"\"

End your reply with the final answer alone inside <FINAL_ANSWER></FINAL_ANSWER> tags, on a single line, in the \
form and units the question asks for (for example <FINAL_ANSWER>1,234.5</FINAL_ANSWER>). Put only the answer \
inside the tags, with no explanation."""

_reward = None


def reward_module():
    """reward.py from the pinned official repository (checked by hash; it imports only `re`)."""
    global _reward
    if _reward is None:
        raw = REWARD.read_bytes()
        if hashlib.sha256(raw).hexdigest() != SHA256["reward"]:
            raise RuntimeError(f"{REWARD} does not match databricks/officeqa @ {REPO_COMMIT[:8]}")
        spec = importlib.util.spec_from_file_location("officeqa_reward", REWARD)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _reward = mod
    return _reward


def load_rows(question_set: str = "pro") -> list[dict]:
    if question_set not in ("pro", "full"):
        raise ValueError(f"question_set must be 'pro' or 'full', got {question_set!r}")
    p = DATA / f"officeqa_{question_set}.csv"
    raw = p.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256[question_set]:
        raise RuntimeError(f"{p} does not match the pinned OfficeQA revision {HF_REVISION[:8]}")
    rows = list(csv.DictReader(raw.decode("utf-8").splitlines(keepends=True)))
    for r in rows:
        r["source_list"] = [s for s in re.split(r"[\s;,]+", r["source_files"].strip()) if s]
    return rows


def _u(seed: int, tag: str, key: str) -> float:
    return int(hashlib.sha256(f"{seed}|{tag}|{key}".encode()).hexdigest()[:15], 16) / 16 ** 15


def is_dev(uid: str, seed: int = SEED, dev_frac: float = 0.2) -> bool:
    return _u(seed, "split", uid) < dev_frac


def is_check(uid: str, seed: int = SEED) -> bool:
    """An easy question held out for the final dev check (dev_check), not for tuning."""
    return _u(seed, "check", uid) < CHECK_FRAC


def sample(question_set: str, split: str, n: int | None = None, seed: int = SEED, dev_frac: float = 0.2) -> list[dict]:
    if split in ("dev_ext", "dev_check"):
        pro = {r["uid"] for r in load_rows("pro")}
        easy = [r for r in load_rows("full") if r["uid"] not in pro]
        if split == "dev_check":
            pool = [r for r in easy if is_check(r["uid"], seed)]
        else:
            pool = ([r for r in load_rows("pro") if is_dev(r["uid"], seed, dev_frac)]
                    + [r for r in easy if not is_check(r["uid"], seed)])
    elif split in ("dev", "test", "all"):
        pool = [r for r in load_rows(question_set) if split == "all" or is_dev(r["uid"], seed, dev_frac) == (split == "dev")]
    else:
        raise ValueError(f"split must be 'dev', 'test', 'all', 'dev_ext' or 'dev_check', got {split!r}")
    pool.sort(key=lambda r: _u(seed, "order", r["uid"]))
    return pool[:n] if n else pool


def call_stats(call_log: Path, gold_files: list[str]) -> dict:
    calls = []
    if call_log.exists():
        for line in call_log.read_text().splitlines():
            try:
                calls.append(json.loads(line))
            except ValueError:
                pass
    gold = set(gold_files)
    read_files = {f for c in calls if c.get("tool") == "read" for f in c.get("files", [])}
    hit_files = {f for c in calls if c.get("tool") == "search" for f in c.get("files", [])}
    return {"calls": len(calls), **{t: sum(c.get("tool") == t for c in calls) for t in ("list_files", "search", "read")},
            "errors": sum(bool(c.get("is_error")) for c in calls), "result_chars": sum(c.get("chars", 0) for c in calls),
            "files_read": len(read_files),
            "gold_found": bool(gold) and gold <= (read_files | hit_files),
            "gold_read": bool(gold) and gold <= read_files,
            "gold_read_any": bool(gold & read_files)}


class OfficeQAAdapter:
    name = "officeqa"

    def tasks(self, args: dict) -> list[Task]:
        qset = args.get("question_set", "pro")
        seed, dev_frac = int(args.get("seed", SEED)), float(args.get("dev_frac", 0.2))
        split = args.get("split", "test")
        if args.get("ids"):
            by_id = {r["uid"]: r for r in load_rows("full" if split in ("dev_ext", "dev_check") else qset)}
            missing = [i for i in args["ids"] if i not in by_id]
            if missing:
                raise ValueError(f"unknown OfficeQA uids: {missing}")
            rows = [by_id[i] for i in args["ids"]]
        else:
            rows = sample(qset, split, args.get("n"), seed, dev_frac)
        return [Task("officeqa", f"officeqa-{r['uid']}", wall_clock_s=args.get("wall_clock_s", 3600),
                     split=split if split in ("dev_ext", "dev_check") else
                     ("dev" if is_dev(r["uid"], seed, dev_frac) else "test"),
                     strata={"difficulty": r["difficulty"], "n_sources": "1" if len(r["source_list"]) == 1 else "2+"},
                     meta={"uid": r["uid"], "question": r["question"], "answer": r["answer"],
                           "source_files": r["source_list"], "difficulty": r["difficulty"]})
                for r in rows]

    def prepare(self, task: Task, job_dir: Path, seed: int) -> Prepared:
        job_dir = job_dir.resolve()
        job_dir.mkdir(parents=True, exist_ok=True)
        seed_dir = job_dir / "seed"  # empty: the corpus is reached only through the MCP server
        seed_dir.mkdir(exist_ok=True)
        call_log = job_dir / "corpus_calls.jsonl"
        env = {"CORPUS_DIR": str(CORPUS), "CORPUS_CALL_LOG": str(call_log), "CORPUS_NAME": "treasury-bulletins"}
        servers = {"corpus": {"command": sys.executable, "args": ["-I", str(MCP_SCRIPT)], "env": env}}
        m = task.meta
        return Prepared(prompt=PROMPT.format(question=m["question"]), seed_dir=seed_dir, mcp_servers=servers,
                        state={"call_log": str(call_log), "uid": m["uid"], "answer": m["answer"],
                               "source_files": m["source_files"]})

    def score(self, task: Task, prepared: Prepared, run_dir: Path) -> dict:
        st = prepared.state
        rw = reward_module()
        ans = Path(run_dir) / "result" / "answer.txt"
        completion = ans.read_text(errors="replace") if ans.exists() else ""
        by_tol = {f"{t:g}": rw.score_answer(st["answer"], completion, tolerance=t) for t in TOLERANCES}
        final, _ = rw.extract_final_answer_from_xml(completion)
        tagged = bool(re.search(r"<FINAL_ANSWER>", completion, re.IGNORECASE))
        try:
            direct_ok, direct_why = rw._is_direct_answer_only(st["answer"], final) if tagged else (False, "no <FINAL_ANSWER> tag")
        except Exception as e:  # the scorer raises on some shapes; score_answer already returned 0 then
            direct_ok, direct_why = False, f"{type(e).__name__}: {e}"
        return {"primary": by_tol["0"], "by_tolerance": by_tol, "gold": st["answer"],
                "final_answer": final[:300] if tagged else "", "tagged": tagged,
                "direct_answer": bool(direct_ok), "direct_reason": str(direct_why)[:200],
                "tools": call_stats(Path(st["call_log"]), st["source_files"])}


ADAPTER = OfficeQAAdapter()
