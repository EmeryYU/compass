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

With `--enable evict,rules` the pointer also keeps the sentences of the request that stay in
force for the rest of the session (compass/runner/standing.py). Without it the whole request
leaves, including such rules: on sec15 and data13 that took the execution-environment note out
of the window and the agent stopped working in the task container.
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
          keep: frozenset[int] | set[int] = frozenset()) -> tuple[dict | None, list[int]]:
    """-> (the rewritten request or None when nothing changes, indices of the evicted requests).
    `rules[k]`: standing rules to keep in request k's pointer. `keep`: requests left in full."""
    found, current = locate(req, prompts)
    old = [(i, k) for i, k in found if k < current and k not in keep]
    if not old:
        return None, []
    items = req["input"]
    new_items = list(items)
    for i, k in old:
        text = pointer(k, prompts[k], (rules or {}).get(k))
        new_items[i] = {**items[i], "content": [{"type": "input_text", "text": text}]}
    return {**req, "input": new_items}, sorted({k for _, k in old})
