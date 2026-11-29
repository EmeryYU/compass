"""Replace earlier user requests with references to their archived text.

The latest matching request stays in full. In block mode, resend the index and standing rules
when Codex drops earlier messages during compaction. See bench/evocode/README.md for run details.
"""
from __future__ import annotations

PREFIX = 200  # Match truncated messages by a unique prefix.


def message_text(item: dict) -> str | None:
    """The text of a user message item of a Responses-API request, else None."""
    if not isinstance(item, dict) or item.get("type") != "message" or item.get("role") != "user":
        return None
    content = item.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list) and content and all(
        isinstance(part, dict) and part.get("type") == "input_text" for part in content
    ):
        return "".join(part.get("text") or "" for part in content)
    return None


def which_prompt(text: str, prompts: list[str]) -> int | None:
    """Match the full prompt first, then fall back to a unique prefix."""
    for k, p in enumerate(prompts):
        if text == p:
            return k
    if len(text) >= PREFIX:
        hits = [k for k, p in enumerate(prompts) if p.startswith(text[:PREFIX])]
        if len(hits) == 1:
            return hits[0]
    return None


def title_of(prompt: str, n: int = 120) -> str:
    title = ""
    for line in prompt.splitlines():
        title = line.strip().lstrip("#").strip()
        if title:
            break
    return title if len(title) <= n else title[: n - 1].rstrip() + "…"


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


def request_filename(index: int) -> str:
    return f"r{index + 1}.md"


def short_pointer(k: int, prompt: str, files=None) -> str:
    """The line that replaces request k+1 when the block (below) lists it."""
    # The block contains the directory path.
    where = f"is in the file {request_filename(k)}" if files else f"is stored at {address(k)}"
    return (f"[compass] Request {k + 1} of this conversation (\"{title_of(prompt)}\") is from an earlier turn that "
            f"has ended. Its text {where}; see the list of earlier requests above.")


def block(prompts: list[str], current: int, rules: dict[int, list[str]], keep=frozenset(), files=None,
          defines: dict[int, str] | None = None) -> str:
    """Standing rules and the index of the requests before `current`. Requests in `keep` are still
    in the window in full and are not listed."""
    archived = [index for index in range(current) if index not in keep]
    if not archived:
        return ""

    lines = []
    quoted = [(index, rule) for index in archived for rule in rules.get(index) or []]
    if quoted:
        lines.append("[compass] The user's instructions from earlier requests of this conversation that still apply "
                     "to the current request and to every later one (quoted from those requests):")
        lines.extend(f"- {rule} (request {index + 1})" for index, rule in quoted)
    header = "Earlier requests of this conversation. Their turns have ended and their full text was moved out of your context"
    if files:
        header += (f" into files in {files} (on the machine this session runs on, outside the project). "
                   "Read one with your own shell, for example "
                   f"`cat {files}/r<N>.md`, only when the current request depends on its details:")
    else:
        header += (' into the store. Read one with mcp__compass__ref({"address": "$.requests.r<N>", "path": "text"}) '
                   "only when the current request depends on its details:")
    lines.append(header if quoted else f"[compass] {header}")
    for index in archived:
        prompt = prompts[index]
        reference = request_filename(index) if files else address(index)
        line = f'- {reference}: "{title_of(prompt)}" (~{max(1, len(prompt) // 4)} tokens)'
        names = defines.get(index) if defines else None
        if names:
            line += f". Defines: {names}"
        lines.append(line)
    return "\n".join(lines)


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
          keep: frozenset[int] | set[int] = frozenset(), short: bool = False, files=None,
          *, located: tuple[list[tuple[int, int]], int | None] | None = None) -> tuple[dict | None, list[int]]:
    """Return the rewritten request (or None) and the indices it replaces.

    Pass the result of locate() when the caller already inspected the request. Keep full text for
    indices in `keep`, and use short references when the index block contains the details.
    """
    found, current = locate(req, prompts) if located is None else located
    if current is None:
        return None, []
    old = [(i, k) for i, k in found if k < current and k not in keep]
    if not old:
        return None, []
    items = req["input"]
    new_items = list(items)
    for i, k in old:
        text = short_pointer(k, prompts[k], files) if short else pointer(k, prompts[k], (rules or {}).get(k))
        new_items[i] = {**items[i], "content": [{"type": "input_text", "text": text}]}
    return {**req, "input": new_items}, sorted({k for _, k in old})
