#!/usr/bin/env python3
"""Where does the execution-environment note go, and where does the agent work?

screen.py appends one paragraph to the first request of every run: the project is in /app in the
task container, and all project reads, edits, builds and tests go through the terminal bash tool.
This script reads the model requests a finished cell saved and reports, per round:

  requests        model requests of that round (the round of a request is the latest user request in it)
  note_standing   requests where the note is in a message (the request itself, a pointer, a summary, a block)
  note_anywhere   requests where the note is anywhere in the input, tool outputs included
  container_cmds  commands the agent ran through the terminal bash tool (they reach the container)
  local_cmds      commands and file edits with Codex's own shell (they stay on this Mac; not graded)
  score           passed/total cases of that round

    python3 rule_trace.py                 one row per finished cell; also written to rule_trace.md
    python3 rule_trace.py data13 C-48     the per-round table of one cell (--rep N for a repeat)

Needs the zstd command for cells whose requests are in bodies.tar.zst. No model calls.
"""
import collections
import glob
import gzip
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

CELLS = Path(os.environ.get("EVOSCREEN_RUNS", Path.home() / "evocode-screen-runs")) / "cells"
KEY = "Use the terminal MCP bash tool"
PREFIX = 200           # Codex may shorten a kept user message at compaction; its beginning still identifies it
USER_MESSAGE_CAP = 20000   # tokens of user messages Codex keeps through a compaction (oldest dropped first)


def message_text(item):
    """The text of a user message item of a Responses-API request, else None."""
    if not isinstance(item, dict) or item.get("type") != "message" or item.get("role") != "user":
        return None
    c = item.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list) and c and all(isinstance(p, dict) and p.get("type") == "input_text" for p in c):
        return "".join(p.get("text") or "" for p in c)
    return None


def which_prompt(text, prompts):
    """Index of the run's request this message is (equal, or starting like exactly one of them)."""
    for k, p in enumerate(prompts):
        if text == p:
            return k
    if len(text) >= PREFIX:
        hits = [k for k, p in enumerate(prompts) if p.startswith(text[:PREFIX])]
        if len(hits) == 1:
            return hits[0]
    return None


def prompts_of(cell):
    cmd = json.loads((cell / "launch.json").read_text())["command"]
    return [cmd[cmd.index("--prompt") + 1]] + [cmd[i + 1] for i, x in enumerate(cmd) if x == "--follow-up"]


def _usage_from_sse(raw):
    """input_tokens of a streamed Responses reply (its response.completed event), else None."""
    i = raw.rfind(b'"response.completed"')
    j = raw.find(b'"input_tokens":', i) if i >= 0 else -1
    if j < 0:
        return None
    digits = raw[j + 15:j + 30].split(b",")[0].strip()
    return int(digits) if digits.isdigit() else None


def _read_requests(cell, run, *, with_usage=False):
    """Yield request bodies from the capture proxy, ADAPT archive, or COMPASS log."""
    capture = cell / "capture"
    request_dir = run / "requests"
    archive = request_dir / "bodies.tar.zst"
    index = request_dir / "index.jsonl"

    if capture.is_dir():
        for path in sorted(capture.glob("*.request.bin")):
            raw = path.read_bytes()
            if raw[:1] != b"{":
                continue
            try:
                body = json.loads(raw)
            except ValueError:
                continue
            tokens = None
            if with_usage:
                response = path.with_name(path.name.replace(".request.bin", ".response.bin"))
                if response.exists():
                    tokens = _usage_from_sse(response.read_bytes())
            yield body, tokens
    elif archive.exists():
        usage = {}
        if with_usage:
            for line in index.read_text().splitlines():
                entry = json.loads(line) if line.strip() else {}
                if entry.get("file"):
                    usage[entry["file"]] = (entry.get("usage") or {}).get("input_tokens")
        with subprocess.Popen(["zstd", "-dc", str(archive)], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE) as process:
            with tarfile.open(fileobj=process.stdout, mode="r|") as tar:
                for member in tar:
                    if not member.isfile():
                        continue
                    try:
                        entry = json.load(tar.extractfile(member))
                    except ValueError:
                        continue
                    body = entry.get("request") if isinstance(entry.get("request"), dict) else entry
                    if isinstance(body, dict) and isinstance(body.get("body"), dict):
                        body = body["body"]
                    yield body, usage.get(os.path.basename(member.name))
    elif index.exists():
        for line in index.read_text().splitlines():
            entry = json.loads(line) if line.strip() else {}
            path = request_dir / f"{entry.get('n', 0):06d}.json.gz"
            if entry.get("internal") or not path.exists():
                continue
            with gzip.open(path, "rt") as saved:
                body = json.load(saved).get("request")
            if isinstance(body, dict):
                tokens = (entry.get("usage") or {}).get("input_tokens") if with_usage else None
                yield body, tokens


def bodies(cell, run):
    for body, _ in _read_requests(cell, run):
        yield body


def requests_with_tokens(cell, run):
    yield from _read_requests(cell, run, with_usage=True)


def floors(cell, drop=0.7):
    """-> {turn: [input tokens of the first request after each compaction in that turn]}. A compaction
    shows as a request whose input is below `drop` times the previous request's."""
    run = Path(sorted(glob.glob(str(cell / "runs" / "*" / "")))[0])
    prompts = prompts_of(cell)
    per, prev, cur = {}, None, 0
    for q, tokens in requests_with_tokens(cell, run):
        items = q.get("input") if isinstance(q, dict) else None
        if not isinstance(items, list) or not tokens:
            continue
        ks = [k for k in (which_prompt(t, prompts) for t in map(message_text, items) if t is not None)
              if k is not None]
        if not ks:
            continue
        cur = max(cur, max(ks))
        per.setdefault(cur + 1, [])
        if prev is not None and tokens < drop * prev:
            per[cur + 1].append(tokens)
        prev = tokens
    return per


def trace(cell):
    """-> rows (round, requests, note_standing, note_anywhere, container_cmds, local_cmds, score)."""
    runs = sorted(glob.glob(str(cell / "runs" / "*" / "")))
    if not runs:
        return None
    run = Path(runs[0])
    prompts = prompts_of(cell)
    per = collections.defaultdict(collections.Counter)
    cur = 0
    for q in bodies(cell, run):
        items = q.get("input") if isinstance(q, dict) else None
        if not isinstance(items, list):
            continue
        ks, standing, anywhere = [], False, False
        for it in items:
            t = message_text(it)
            k = which_prompt(t, prompts) if t is not None else None
            if k is not None:
                ks.append(k)
            if KEY in (t if isinstance(t, str) else json.dumps(it, ensure_ascii=False)):
                anywhere = True
                # a user message (the request, a pointer, a summary) or a developer message (COMPASS's block);
                # a tool output that happens to quote the note does not count
                standing = standing or (isinstance(it, dict) and it.get("type") == "message")
        if not ks:                 # compaction calls and other requests that carry no user request
            continue
        cur = max(cur, max(ks))
        c = per[cur + 1]
        c["n"] += 1
        c["standing"] += standing
        c["anywhere"] += anywhere
    work, turn = collections.defaultdict(collections.Counter), 0
    exec_log = run / "harness" / "exec.jsonl"
    for line in exec_log.read_text().splitlines() if exec_log.exists() else []:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        if e.get("type") == "turn.started":
            turn += 1
        elif e.get("type") == "item.completed":
            it = e.get("item") or {}
            if it.get("type") == "mcp_tool_call" and it.get("tool") == "bash":
                work[turn]["container"] += 1
            elif it.get("type") in ("command_execution", "file_change"):
                work[turn]["local"] += 1
    scores = {}
    if (cell / "scores.json").exists():
        scores = {int(x["round"].split("-")[1]): x for x in json.loads((cell / "scores.json").read_text())}
    rows = []
    for k in range(1, len(prompts) + 1):
        c, w, sc = per.get(k, {}), work.get(k, {}), scores.get(k, {})
        rows.append((k, c.get("n", 0), c.get("standing", 0), c.get("anywhere", 0), w.get("container", 0),
                     w.get("local", 0), f"{sc.get('passed', '-')}/{sc.get('total', '-')}"))
    return rows


def summary(rows):
    """-> (first round where no request has the note as a standing message, first round the agent
    ran nothing in the container); None when it never happens. Rounds without requests are skipped."""
    gone = next((k for k, n, st, *_ in rows if n and st == 0), None)
    left = next((k for k, n, _, _, co, *_ in rows if n and co == 0), None)
    return gone, left


def request_tokens(cell):
    """-> (total tokens of the run's requests, round in which their sum passes USER_MESSAGE_CAP),
    estimated at 4 characters per token."""
    total, cross = 0, None
    for i, p in enumerate(prompts_of(cell), 1):
        total += len(p) // 4
        if cross is None and total > USER_MESSAGE_CAP:
            cross = i
    return total, cross


def main(argv):
    if argv and not argv[0].startswith("-"):
        rep = argv[argv.index("--rep") + 1] if "--rep" in argv else "1"
        cell = CELLS / argv[0] / f"{argv[1]}-r{rep}"
        rows = trace(cell)
        if rows is None:
            sys.exit(f"error: no run in {cell}")
        print("round requests note_standing note_anywhere container_cmds local_cmds score")
        for r in rows:
            print(" ".join(str(v).rjust(len(h)) for v, h in zip(r, ("round", "requests", "note_standing",
                  "note_anywhere", "container_cmds", "local_cmds", "score"))))
        gone, left = summary(rows)
        print(f"note absent from round {gone}; no container command from round {left}")
        return
    lines = ["| task | arm | rep | request tokens | passes 20K in round | note gone from round | "
             "agent leaves the container in round |", "|---|---|---|---|---|---|---|"]
    for cell in sorted(p for p in CELLS.glob("*/*") if (p / "scores.json").exists()):
        rows = trace(cell)
        if rows is None:
            continue
        gone, left = summary(rows)
        total, cross = request_tokens(cell)
        arm, _, rep = cell.name.rpartition("-r")
        lines.append(f"| {cell.parent.name} | {arm} | {rep} | {total / 1000:.1f}K | {cross or '-'} | "
                     f"{gone or '-'} | {left or '-'} |")
        print(lines[-1], flush=True)
    out = Path(__file__).with_name("rule_trace.md")
    out.write_text("\n".join(lines) + "\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main(sys.argv[1:])
