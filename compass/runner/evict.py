"""Request eviction (`--enable evict`): the requests of turns that have ended leave the window.

Why (EvoCode data9 and data13, 48K, 2026-11-16): a session gets one request per turn, each a
2-4K-token specification. Codex keeps user messages verbatim through compaction (up to about 20K
tokens of them), so after five turns the context right after a compaction was 32K of the 48K at
which the next compaction starts: 15.6K of it the five earlier requests, 1K the summary of the
work. The agent then compacted every ~9 requests and re-read the same files after each one
(295 and 358 compactions; turn 6 did not finish in 150 minutes).

What it does: on every model request, each user message that is a known request of this run,
other than the most recent one present, is replaced by one line with its title and the address
of its full text in the store ($.requests.r<N>, read with mcp__compass__ref). The most recent
request stays in full. Nothing else in the request is touched. The replacement is a pure
function of the message, so the request prefix stays stable for the provider's prompt cache.

Runs with a single request are unchanged (nothing is ever older than the current request).

Without more, the whole request leaves, including the rules in it that stay in force: on sec15
and data13 that took the execution-environment note out of the window and the agent stopped
working in the task container.

`--enable evict,rules` (2026-11-17, first version): the pointer keeps those sentences
(compass/runner/standing.py). That holds only while Codex still sends the message. Codex keeps
about 20K tokens of user messages through a compaction, counted on its own copy of the history,
which has the requests in full; on data13 it dropped request 1 in turn 6, the pointer and its
rules went with it, and the agent left the container in turn 10.

`--enable evict,block`: the rules do not ride on a message Codex may drop. Every model request
gets one block right after Codex's own instructions: the rules of all earlier requests, then one
line per earlier request with its title and address. The block is a function of the current
turn only, so it is the same in every model request of a turn.
"""
from __future__ import annotations

PREFIX = 200   # Codex may shorten a kept user message at compaction; its beginning still identifies it


def message_text(item: dict) -> str | None:
    """The text of a user message item of a Responses-API request, else None."""
    if not isinstance(item, dict) or item.get("type") != "message" or item.get("role") != "user":
        return None
    c = item.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list) and c and all(isinstance(p, dict) and p.get("type") == "input_text" for p in c):
        return "".join(p.get("text") or "" for p in c)
    return None


def which_prompt(text: str, prompts: list[str]) -> int | None:
    """Index of the run's request this message is: equal to it, or (after Codex shortened it)
    starting like exactly one of them."""
    for k, p in enumerate(prompts):
        if text == p:
            return k
    if len(text) >= PREFIX:
        hits = [k for k, p in enumerate(prompts) if p.startswith(text[:PREFIX])]
        if len(hits) == 1:
            return hits[0]
    return None


def title_of(prompt: str, n: int = 120) -> str:
    line = next((ln.strip().lstrip("#").strip() for ln in prompt.splitlines() if ln.strip().lstrip("#").strip()), "")
    return line if len(line) <= n else line[: n - 1].rstrip() + "…"


def address(k: int) -> str:
    return f"$.requests.r{k + 1}"


def pointer(k: int, prompt: str, rules: list[str] | None = None) -> str:
    """The line that replaces request k+1. `rules`: sentences of it that stay in force
    (compass/runner/standing.py); they are kept in the window, in the user's own words."""
    text = (f"[compass] Request {k + 1} of this conversation, from an earlier turn that has ended: "
            f"\"{title_of(prompt)}\". Its text (~{max(1, len(prompt) // 4)} tokens) was moved out of your context and "
            f"is stored at {address(k)}. Read it with mcp__compass__ref({{\"address\": \"{address(k)}\", "
            f"\"path\": \"text\"}}) only when the current request depends on its details.")
    if rules:
        text += ("\nThese instructions from it still apply to the current request and to every later one:\n"
                 + "\n".join(f"- {r}" for r in rules))
    return text


def file_of(files, k: int) -> str:
    """Where request k+1 is kept when there is no store: one text file per request (`files` is the
    directory). Used by the standalone variant (mode passthrough), which adds no tools."""
    return f"{files}/r{k + 1}.md"


def short_pointer(k: int, prompt: str, files=None) -> str:
    """The line that replaces request k+1 when the block (below) lists it."""
    # the directory is named once, in the block; repeating it in every pointer would cost ~100 tokens each
    where = f"is in the file r{k + 1}.md" if files else f"is stored at {address(k)}"
    return (f"[compass] Request {k + 1} of this conversation (\"{title_of(prompt)}\") is from an earlier turn that "
            f"has ended. Its text {where}; see the list of earlier requests above.")


def block(prompts: list[str], current: int, rules: dict[int, list[str]], keep=frozenset(), files=None,
          defines: dict[int, str] | None = None) -> str:
    """Standing rules and the index of the requests before `current`. Requests in `keep` are still
    in the window in full and are not listed."""
    gone = [k for k in range(current) if k not in keep]
    if not gone:
        return ""

    def what(k):   # `--enable index`: the names the request introduces, so a title is not the only clue
        return f". Defines: {defines[k]}" if defines and defines.get(k) else ""
    L = []
    quoted = [(k, r) for k in gone for r in rules.get(k) or []]
    if quoted:
        L.append("[compass] The user's instructions from earlier requests of this conversation that still apply "
                 "to the current request and to every later one (quoted from those requests):")
        L += [f"- {r} (request {k + 1})" for k, r in quoted]
    if files:
        L.append(("" if quoted else "[compass] ") + "Earlier requests of this conversation. Their turns have ended and "
                 f"their full text was moved out of your context into files in {files} (on the machine this "
                 "session runs on, outside the project). Read one with your own shell, for example "
                 f"`cat {files}/r<N>.md`, only when the current request depends on its details:")
        L += [f"- r{k + 1}.md: \"{title_of(prompts[k])}\" (~{max(1, len(prompts[k]) // 4)} tokens)" + what(k) for k in gone]
        return "\n".join(L)
    L.append(("" if quoted else "[compass] ") + "Earlier requests of this conversation. Their turns have ended and "
             "their full text was moved out of your context into the store. Read one with "
             "mcp__compass__ref({\"address\": \"$.requests.r<N>\", \"path\": \"text\"}) only when the current "
             "request depends on its details:")
    L += [f"- {address(k)}: \"{title_of(prompts[k])}\" (~{max(1, len(prompts[k]) // 4)} tokens)" + what(k) for k in gone]
    return "\n".join(L)


def insert_block(req: dict, text: str) -> dict:
    """The request with the block as a developer message before the first user message (after Codex's
    own instructions, which never change, so the cached prefix up to there is kept)."""
    items = req.get("input")
    if not text or not isinstance(items, list):
        return req
    at = next((i for i, it in enumerate(items)
               if isinstance(it, dict) and it.get("type") == "message" and it.get("role") == "user"), len(items))
    msg = {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": text}]}
    return {**req, "input": items[:at] + [msg] + items[at:]}


def locate(req: dict, prompts: list[str]) -> tuple[list[tuple[int, int]], int | None]:
    """-> ((position in input, prompt index) of every user message that is a request of the run,
    index of the most recent request present)."""
    items = req.get("input")
    if not isinstance(items, list) or len(prompts) < 2:
        return [], None
    found = []
    for i, it in enumerate(items):
        text = message_text(it)
        if text is None:
            continue
        k = which_prompt(text, prompts)
        if k is not None:
            found.append((i, k))
    return found, max((k for _, k in found), default=None)


def evict(req: dict, prompts: list[str], rules: dict[int, list[str]] | None = None,
          keep: frozenset[int] | set[int] = frozenset(), short: bool = False, files=None) -> tuple[dict | None, list[int]]:
    """-> (the rewritten request or None when nothing changes, indices of the evicted requests).
    `rules[k]`: standing rules to keep in request k's pointer. `keep`: requests left in full.
    `short`: the block lists the requests, so the pointer is one short line."""
    found, current = locate(req, prompts)
    old = [(i, k) for i, k in found if k < current and k not in keep]
    if not old:
        return None, []
    items = req["input"]
    new_items = list(items)
    for i, k in old:
        text = short_pointer(k, prompts[k], files) if short else pointer(k, prompts[k], (rules or {}).get(k))
        new_items[i] = {**items[i], "content": [{"type": "input_text", "text": text}]}
    return {**req, "input": new_items}, sorted({k for _, k in old})
