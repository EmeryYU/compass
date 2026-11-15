#!/usr/bin/env python3
"""A read-only local text corpus as one stdio MCP server: `list_files`, `search`, `read`.

COMPASS_PLAN.md §4.3 `corpus_mcp`: the one corpus interface every method gets (OfficeQA now; FQ and
WikiCeleb would use the same server). The corpus is a flat directory of UTF-8 .txt files; nothing
is ever written to it. The agent sees only these three tools, so all methods search the same text
with the same limits.

  list_files(pattern="*", offset=0, limit=200)
      File names matching a glob, with line and character counts.
  search(query, file_pattern="*", regex=false, case_sensitive=false, max_results=50, context=0)
      Matching lines as `file:line: text` (lines cut at 400 characters), over every file matching
      `file_pattern`; reports the total number of matches and whether the list was cut.
  read(file, start_line=1, num_lines=200)
      Numbered lines of one file (at most 400 lines and 30,000 characters per call), with the
      file's line count and where to continue.

Environment: CORPUS_DIR (required), CORPUS_CALL_LOG (optional JSON lines: tool, arguments, output
size, files returned or read, elapsed time; never shown to the agent), CORPUS_NAME (server name).
Standard library only; run with -I.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import sys
import threading
import time
from bisect import bisect_right
from pathlib import Path

CORPUS = Path(os.environ.get("CORPUS_DIR", ".")).resolve()
CALL_LOG = os.environ.get("CORPUS_CALL_LOG")
NAME = os.environ.get("CORPUS_NAME", "corpus")
MAX_LINE_CHARS = 400
MAX_OUT_CHARS = 30000
MAX_READ_LINES = 400
MAX_RESULTS = 200

_files: dict[str, Path] = {}
_text_cache: dict[str, tuple[str, list[int]]] = {}
_cache_lock = threading.Lock()
_out_lock = threading.Lock()


def _index() -> None:
    for p in sorted(CORPUS.glob("*.txt")):
        _files[p.name] = p


def _load(name: str) -> tuple[str, list[int]]:
    """File text and the offsets at which its lines start (kept for the 64 most recent files)."""
    with _cache_lock:
        hit = _text_cache.get(name)
        if hit:
            return hit
    text = _files[name].read_text(encoding="utf-8", errors="replace")
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    with _cache_lock:
        if len(_text_cache) >= 64:
            _text_cache.pop(next(iter(_text_cache)))
        _text_cache[name] = (text, starts)
    return text, starts


def _match_files(pattern: str) -> list[str]:
    pattern = (pattern or "*").strip()
    return [n for n in _files if fnmatch.fnmatch(n, pattern) or fnmatch.fnmatch(n, pattern + ".txt")]


def _cut(line: str) -> str:
    line = line.rstrip("\n")
    return line if len(line) <= MAX_LINE_CHARS else line[:MAX_LINE_CHARS] + " …"


def list_files(pattern: str = "*", offset: int = 0, limit: int = 200) -> tuple[str, list[str]]:
    names = _match_files(pattern)
    offset, limit = max(0, int(offset)), max(1, min(int(limit), 1000))
    page = names[offset:offset + limit]
    rows = []
    for n in page:
        text, starts = _load(n)
        rows.append(f"{n} | {len(starts)} lines | {len(text):,} chars")
    head = f"{len(names)} file(s) match {pattern!r}"
    if names:
        head += f"; showing {offset + 1}-{offset + len(page)}"
        if offset + len(page) < len(names):
            head += f" (next offset {offset + len(page)})"
    return head + ("\n" + "\n".join(rows) if rows else ""), page


def search(query: str, file_pattern: str = "*", regex: bool = False, case_sensitive: bool = False,
           max_results: int = 50, context: int = 0) -> tuple[str, list[str]]:
    if not query or not str(query).strip():
        return "Error: empty query.", []
    try:
        flags = (0 if case_sensitive else re.IGNORECASE) | re.MULTILINE  # ^ and $ match at line ends, as in grep
        rx = re.compile(query if regex else re.escape(query), flags)
    except re.error as e:
        return f"Error: invalid regular expression: {e}", []
    max_results = max(1, min(int(max_results), MAX_RESULTS))
    context = max(0, min(int(context), 5))
    names = _match_files(file_pattern)
    if not names:
        return f"No file matches {file_pattern!r}. Use list_files to see the file names.", []
    out, hit_files, total, size = [], [], 0, 0
    for n in names:
        text, starts = _load(n)
        last_line = -1
        file_hit = False
        for m in rx.finditer(text):
            ln = bisect_right(starts, m.start()) - 1  # 0-based line index
            if ln == last_line:
                continue
            last_line = ln
            total += 1
            file_hit = True
            if len(out) >= max_results or size > MAX_OUT_CHARS:
                continue
            lo, hi = max(0, ln - context), min(len(starts) - 1, ln + context)
            block = []
            for k in range(lo, hi + 1):
                end = starts[k + 1] if k + 1 < len(starts) else len(text)
                mark = ":" if k == ln else "-"
                block.append(f"{n}{mark}{k + 1}{mark} {_cut(text[starts[k]:end])}")
            entry = "\n".join(block)
            out.append(entry)
            size += len(entry) + 1
        if file_hit:
            hit_files.append(n)
    if not total:
        return f"No matches for {query!r} in {len(names)} file(s).", []
    head = f"{total} matching line(s) in {len(hit_files)} file(s)"
    if total > len(out):
        head += f"; showing the first {len(out)} (narrow the query or file_pattern to see others)"
    sep = "\n--\n" if context else "\n"
    return head + "\n" + sep.join(out), hit_files


def read(file: str, start_line: int = 1, num_lines: int = 200) -> tuple[str, list[str]]:
    name = (file or "").strip()
    if name not in _files and name + ".txt" in _files:
        name += ".txt"
    if name not in _files:
        close = [n for n in _files if name and name.lower() in n.lower()][:10]
        hint = (" Similar names: " + ", ".join(close)) if close else " Use list_files to see the file names."
        return f"Error: no file named {file!r}.{hint}", []
    text, starts = _load(name)
    n_lines = len(starts)
    start = max(1, int(start_line))
    if start > n_lines:
        return f"{name} has {n_lines} lines; start_line {start} is past the end.", [name]
    want = max(1, min(int(num_lines), MAX_READ_LINES))
    rows, size, k = [], 0, start - 1
    while k < n_lines and len(rows) < want:
        end = starts[k + 1] if k + 1 < n_lines else len(text)
        row = f"{k + 1}: {text[starts[k]:end].rstrip(chr(10))}"
        if rows and size + len(row) > MAX_OUT_CHARS:
            break
        rows.append(row)
        size += len(row) + 1
        k += 1
    head = f"{name}: lines {start}-{k} of {n_lines}"
    if k < n_lines:
        head += f" (continue with start_line={k + 1})"
    return head + "\n" + "\n".join(rows), [name]


TOOLS = [
    {"name": "list_files",
     "description": "List the corpus files whose names match a glob pattern (e.g. '*1985*'), with "
                    "their line and character counts.",
     "inputSchema": {"type": "object", "properties": {
         "pattern": {"type": "string", "description": "Glob over file names. Default '*'."},
         "offset": {"type": "integer", "description": "Skip this many matching files. Default 0."},
         "limit": {"type": "integer", "description": "At most this many files (max 1000). Default 200."}}}},
    {"name": "search",
     "description": "Search the corpus for lines containing a phrase (or a regular expression with "
                    "regex=true). Returns matching lines as file:line: text, the total number of "
                    "matches, and whether the list was cut. Restrict to some files with file_pattern.",
     "inputSchema": {"type": "object", "required": ["query"], "properties": {
         "query": {"type": "string", "description": "Text to find (case-insensitive by default)."},
         "file_pattern": {"type": "string", "description": "Glob over file names. Default '*'."},
         "regex": {"type": "boolean", "description": "Treat query as a Python regular expression."},
         "case_sensitive": {"type": "boolean"},
         "max_results": {"type": "integer", "description": "Matching lines to show (max 200). Default 50."},
         "context": {"type": "integer", "description": "Lines of context around each match (max 5). Default 0."}}}},
    {"name": "read",
     "description": "Read numbered lines of one corpus file (at most 400 lines or 30,000 characters "
                    "per call). The reply says how many lines the file has and where to continue.",
     "inputSchema": {"type": "object", "required": ["file"], "properties": {
         "file": {"type": "string", "description": "A file name as list_files shows it."},
         "start_line": {"type": "integer", "description": "First line to show (1-based). Default 1."},
         "num_lines": {"type": "integer", "description": "Lines to show (max 400). Default 200."}}}},
]
_IMPL = {"list_files": list_files, "search": search, "read": read}


def call_tool(name: str, args: dict) -> tuple[str, list[str], bool]:
    fn = _IMPL.get(name)
    if fn is None:
        return f"Error: unknown tool {name!r}", [], True
    allowed = set(TOOLS[[t["name"] for t in TOOLS].index(name)]["inputSchema"]["properties"])
    try:
        text, files = fn(**{k: v for k, v in (args or {}).items() if k in allowed})
    except (TypeError, ValueError) as e:
        return f"Error: bad arguments for {name}: {e}", [], True
    return text, files, text.startswith("Error:")


def _send(obj: dict) -> None:
    with _out_lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


def _log(entry: dict) -> None:
    if CALL_LOG:
        with _out_lock, open(CALL_LOG, "a") as f:
            f.write(json.dumps(entry) + "\n")


def _handle_call(mid, params: dict) -> None:
    name, args = params.get("name", ""), params.get("arguments") or {}
    t0 = time.monotonic()
    text, files, err = call_tool(name, args)
    _log({"ts": round(time.time(), 3), "tool": name, "args": args, "chars": len(text), "is_error": err,
          "elapsed_s": round(time.monotonic() - t0, 3), "files": files[:50], "n_files": len(files)})
    _send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": err}})


def main() -> None:
    _index()
    pending: list[threading.Thread] = []
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:  # notification
            continue
        if method == "tools/call":
            th = threading.Thread(target=_handle_call, args=(mid, msg.get("params") or {}), daemon=True)
            th.start()
            pending = [x for x in pending if x.is_alive()] + [th]
            continue
        if method == "initialize":
            result = {"protocolVersion": (msg.get("params") or {}).get("protocolVersion", "2025-06-18"),
                      "capabilities": {"tools": {}}, "serverInfo": {"name": NAME, "version": "1.0"}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "ping":
            result = {}
        else:
            _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unsupported method {method}"}})
            continue
        _send({"jsonrpc": "2.0", "id": mid, "result": result})
    for th in pending:  # stdin closed: answer the calls already in flight before exiting
        th.join(timeout=55)


if __name__ == "__main__":
    main()
