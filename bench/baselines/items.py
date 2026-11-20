"""Helpers for the OpenAI Responses-API input items that Codex 0.159 sends on every model call.

Codex sends its whole history each time: an `additional_tools` item, developer messages, the
environment context, the task, then the run's messages, reasoning items, tool calls
(`function_call`, `custom_tool_call`, ...) and their outputs (`*_output`, paired by `call_id`).
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter

CALL_TYPES = {"function_call", "custom_tool_call", "local_shell_call", "tool_search_call"}
OUTPUT_TYPES = {"function_call_output", "custom_tool_call_output", "local_shell_call_output",
                "tool_search_output"}


def is_reasoning(it: dict) -> bool:
    return it.get("type") == "reasoning"


def is_call(it: dict) -> bool:
    return it.get("type") in CALL_TYPES


def is_output(it: dict) -> bool:
    return it.get("type") in OUTPUT_TYPES


def is_assistant_message(it: dict) -> bool:
    return it.get("type") == "message" and it.get("role") == "assistant"


def content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for p in content:
            if isinstance(p, str):
                out.append(p)
            elif isinstance(p, dict) and isinstance(p.get("text"), str):
                out.append(p["text"])
        return "\n".join(x for x in out if x)
    return ""


def call_name(it: dict) -> str:
    return str(it.get("name") or it.get("type") or "")


def call_args(it: dict) -> str:
    if it.get("type") == "custom_tool_call":
        return str(it.get("input") or "")
    if it.get("type") == "local_shell_call":
        return json.dumps(it.get("action") or {})
    a = it.get("arguments")
    return a if isinstance(a, str) else json.dumps(a or {})


def output_text(it: dict) -> str:
    return content_text(it.get("output"))


def with_output_text(it: dict, text: str) -> dict:
    """The same output item with its content replaced by plain text."""
    out = {k: v for k, v in it.items() if k != "id"}
    out["output"] = text
    return out


def item_text(it: dict) -> str:
    t = it.get("type")
    if t == "message":
        return content_text(it.get("content"))
    if is_call(it):
        return f"{call_name(it)} {call_args(it)}".strip()
    if is_output(it):
        return output_text(it)
    if is_reasoning(it):
        return content_text(it.get("summary"))
    return json.dumps({k: v for k, v in it.items() if k != "id"}, ensure_ascii=False)


def item_key(it: dict) -> str:
    """Identity that survives a resumed Codex process re-sending the same history: calls and
    outputs by call_id, everything else by its content (ids are left out)."""
    t = it.get("type")
    if (is_call(it) or is_output(it)) and it.get("call_id"):
        return f"{t}:{it['call_id']}"
    body = {k: v for k, v in it.items() if k not in ("id", "status", "metadata",
                                                       "internal_chat_message_metadata_passthrough")}
    return t + ":" + hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]


def new_items(items: list[dict], seen: Counter) -> tuple[list[dict], Counter]:
    """The items not seen before (a repeated identical message counts as new), and the updated
    counts. Reasoning items are never part of a baseline's context, so they are skipped."""
    now: Counter = Counter()
    fresh = []
    for it in items:
        if is_reasoning(it):
            continue
        k = item_key(it)
        now[k] += 1
        if now[k] > seen[k]:
            fresh.append(it)
    return fresh, seen | now


def user_message(text: str) -> dict:
    return {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}


def assistant_message(text: str) -> dict:
    return {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}


def sanitize_pairs(items: list[dict]) -> list[dict]:
    """Keep the Responses API's pairing rule: every call has an output after it and every output
    has its call before it. An unpaired call or output becomes a plain message with its text."""
    calls = {it.get("call_id") for it in items if is_call(it)}
    outs = {it.get("call_id") for it in items if is_output(it)}
    fixed, open_calls = [], set()
    for it in items:
        if is_call(it):
            if it.get("call_id") in outs:
                fixed.append(it)
                open_calls.add(it.get("call_id"))
            else:
                fixed.append(assistant_message(item_text(it)))
        elif is_output(it):
            if it.get("call_id") in calls and it.get("call_id") in open_calls:
                fixed.append(it)
            else:
                fixed.append(user_message(item_text(it)))
        else:
            fixed.append(it)
    return fixed
