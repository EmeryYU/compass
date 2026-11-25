"""Converts Codex's own rollout file into a run record in the ADAPT runner's (`ours`) format.

trace/
  user_<id>/   message.md, meta.json                     one per user message
  step_<id>/   meta.json [, message.md]                  one per model response
    call_<id>/ action.json, meta.json, observation*      the tool calls that response made;
                                                         code-mode nested calls get their own
                                                         entry with details.program = <program call_id>
  compaction_<id>/ meta.json [, summary.md]              (codexrun addition) one per compaction

IDs are the first 8 hex digits of sha1(harness id), so they are stable across re-conversions.
"""
from __future__ import annotations

import glob
import hashlib
import json
from datetime import datetime
from pathlib import Path


def sid(prefix: str, harness_id: str) -> str:
    return f"{prefix}_{hashlib.sha1(harness_id.encode()).hexdigest()[:8]}"


def ts_of(rec: dict) -> float:
    return datetime.fromisoformat(rec["timestamp"].replace("Z", "+00:00")).timestamp()


def find_rollouts(codex_home: Path) -> list[Path]:
    return sorted(Path(p) for p in glob.glob(str(codex_home / "sessions" / "**" / "*.jsonl"), recursive=True))


def input_tokens_so_far(codex_home: Path) -> int:
    """Input tokens of every model request so far, from the rollouts' token_usage_record entries:
    the same sum convert() reports as usage.input_tokens at the end of the run."""
    n = 0
    for p in find_rollouts(codex_home):
        for line in open(p):
            if '"token_usage_record"' not in line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("type") == "token_usage_record":
                n += int(((r.get("payload") or {}).get("usage") or {}).get("input_tokens") or 0)
    return n


def _write(d: Path, name: str, data) -> None:
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(data if isinstance(data, str) else json.dumps(data, indent=2, ensure_ascii=False))


def _observation_files(d: Path, texts: list[str]) -> dict:
    media = {}
    single = len(texts) == 1
    for i, t in enumerate(texts, 1):
        is_json = False
        s = t.strip()
        if s[:1] in "[{":
            try:
                json.loads(s)
                is_json = True
            except ValueError:
                pass
        stem = "observation" if single else f"observation-{i}"
        name = stem + (".json" if is_json else ".txt")
        _write(d, name, t)
        media[name] = "application/json" if is_json else "text/plain"
    return media


def _text_items(output) -> list[str]:
    if isinstance(output, str):
        return [output]
    out = []
    for c in output or []:
        if isinstance(c, dict):
            out.append(c.get("text") or c.get("output") or json.dumps(c))
    return out


def _mcp_texts(result) -> tuple[list[str], bool]:
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return [result], False
    if not isinstance(result, dict):
        return [json.dumps(result)], False
    content = result.get("content") or result.get("Ok", {}).get("content") or []
    texts = [c.get("text", json.dumps(c)) for c in content if isinstance(c, dict)]
    return texts or [json.dumps(result)], bool(result.get("isError") or result.get("is_error"))


def convert(codex_home: Path, trace_dir: Path, harness_name: str) -> dict:
    """Writes trace/ and returns summary stats (counts, usage, compactions, final message)."""
    records = []
    for p in find_rollouts(codex_home):
        records += [json.loads(l) for l in open(p) if l.strip()]
    records.sort(key=lambda r: (ts_of(r), r.get("ordinal", 0)))
    thread = next((r["payload"].get("id") for r in records if r.get("type") == "session_meta"), None)

    steps, pending_items, calls_by_id = [], [], {}
    nested_items, users, compactions, per_request = [], [], [], []
    last_agent_message = None

    for r in records:
        t, p = r.get("type"), r.get("payload") or {}
        if t == "compacted":  # top-level record: {message, replacement_history}
            compactions.append(r)
            continue
        if t == "response_item":
            pt = p.get("type")
            if pt in ("message", "reasoning", "custom_tool_call", "function_call") and p.get("role") != "user" \
                    and p.get("role") != "developer":
                pending_items.append(r)
            elif pt in ("custom_tool_call_output", "function_call_output"):
                c = calls_by_id.get(p.get("call_id"))
                if c is not None:
                    c["output"], c["output_ts"] = p.get("output"), ts_of(r)
            elif pt in ("compaction", "compacted", "compaction_summary"):
                compactions.append(r)
        elif t == "token_usage_record":
            per_request.append({"response_id": p.get("response_id"), "turn_id": p.get("turn_id"),
                                "timestamp": r["timestamp"], **(p.get("usage") or {})})
            step = {"response_id": p.get("response_id") or f"resp_{len(steps)}", "ts": r["timestamp"],
                    "items": pending_items, "calls": []}
            for it in pending_items:
                ip = it["payload"]
                if ip.get("type") in ("custom_tool_call", "function_call"):
                    call = {"call_id": ip.get("call_id"), "name": ip.get("name"), "ts": ts_of(it),
                            "timestamp": it["timestamp"],
                            "input": ip.get("input") if ip.get("type") == "custom_tool_call" else ip.get("arguments"),
                            "output": None, "output_ts": None, "nested": []}
                    calls_by_id[call["call_id"]] = call
                    step["calls"].append(call)
                elif ip.get("type") == "message":
                    texts = [c.get("text", "") for c in ip.get("content") or [] if isinstance(c, dict)]
                    step["message"] = "\n".join(texts)
            steps.append(step)
            pending_items = []
        elif t == "event_msg":
            pt = p.get("type")
            if pt == "item_completed":
                item = p.get("item") or {}
                if item.get("type") == "UserMessage":
                    users.append((r, item))
                elif item.get("type") in ("McpToolCall", "CommandExecution", "FileChange", "WebSearch"):
                    nested_items.append((ts_of(r), r["timestamp"], item))
                elif item.get("type") == "AgentMessage":
                    last_agent_message = "\n".join(c.get("text", "") for c in item.get("content") or [])
            elif pt in ("context_compacted", "compaction_completed", "compacted"):
                compactions.append(r)
            elif pt == "task_complete" and p.get("last_agent_message"):
                last_agent_message = p["last_agent_message"]

    # Attach nested (code-mode) calls to the program whose execution window contains them.
    programs = [c for s in steps for c in s["calls"] if c["name"] in ("exec", "wait")]
    for ts, stamp, item in nested_items:
        owner = None
        for c in programs:
            end = c["output_ts"] if c["output_ts"] is not None else float("inf")
            if c["ts"] <= ts <= end:
                owner = c
        if owner is None and programs:
            owner = max((c for c in programs if c["ts"] <= ts), key=lambda c: c["ts"], default=None)
        if owner is not None:
            owner["nested"].append((stamp, item))

    # Write trace/.
    n_calls = 0
    for r, item in users:
        d = trace_dir / sid("user", item.get("id", r["timestamp"]))
        text = "\n".join(c.get("text", "") for c in item.get("content") or [] if isinstance(c, dict))
        _write(d, "message.md", text)
        _write(d, "meta.json", {"id": d.name, "thread": thread, "timestamp": r["timestamp"],
                                "harness": harness_name, "harness_id": item.get("id"),
                                "media_types": {}, "names": {}, "files": []})
    for s in steps:
        d = trace_dir / sid("step", s["response_id"])
        reasoning = "summary" if any(i["payload"].get("type") == "reasoning" and i["payload"].get("summary")
                                     for i in s["items"]) else "none"
        _write(d, "meta.json", {"id": d.name, "thread": thread, "timestamp": s["ts"], "harness": harness_name,
                                "harness_id": s["response_id"], "reasoning": reasoning})
        if s.get("message"):
            _write(d, "message.md", s["message"])
        for c in s["calls"]:
            n_calls += 1
            cd = d / sid("call", c["call_id"] or c["timestamp"])
            args = {"input": c["input"]} if c["name"] in ("exec", "wait") and isinstance(c["input"], str) else c["input"]
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {"input": args}
            _write(cd, "action.json", {"tool": c["name"], "arguments": args})
            media = _observation_files(cd, _text_items(c["output"])) if c["output"] is not None else {}
            _write(cd, "meta.json", {"id": cd.name, "step": d.name, "timestamp": c["timestamp"],
                                     "harness_id": c["call_id"], "media_type": "text/plain",
                                     "media_types": media, "names": {}, "files": list(media),
                                     "captured": c["output"] is not None, "truncated_in_prompt": False,
                                     "note": None, "details": {}})
            for stamp, item in c["nested"]:
                n_calls += 1
                nd = d / sid("call", item.get("id", stamp))
                details = {"program": c["call_id"]}
                if item["type"] == "McpToolCall":
                    action = {"tool": f"mcp__{item.get('server')}__{item.get('tool')}",
                              "arguments": item.get("arguments")}
                    texts, is_err = _mcp_texts(item.get("result") if item.get("result") is not None
                                               else item.get("error"))
                    details["is_error"] = is_err or item.get("status") == "failed"
                elif item["type"] == "CommandExecution":
                    action = {"tool": "exec_command", "arguments": {"cmd": item.get("command"),
                                                                    "cwd": item.get("cwd")}}
                    texts = [item.get("aggregated_output") or ""]
                    dur = item.get("duration") or {}
                    details.update(exit_code=item.get("exit_code"),
                                   duration_s=(dur.get("secs", 0) + dur.get("nanos", 0) / 1e9) if dur else None)
                else:
                    action = {"tool": item["type"], "arguments": {k: v for k, v in item.items()
                                                                  if k not in ("id", "type")}}
                    texts = []
                media = _observation_files(nd, texts) if texts else {}
                _write(nd, "action.json", action)
                _write(nd, "meta.json", {"id": nd.name, "step": d.name, "timestamp": stamp,
                                         "harness_id": item.get("id"), "media_type": "text/plain",
                                         "media_types": media, "names": {}, "files": list(media),
                                         "captured": True, "truncated_in_prompt": False, "note": None,
                                         "details": details})
    compaction_log = []
    for r in compactions:
        p = r.get("payload") or {}
        rh = p.get("replacement_history") or []
        remote = any(i.get("type") == "compaction" and i.get("encrypted_content") for i in rh) \
            or bool(p.get("encrypted_content"))
        ts = ts_of(r)
        before = max((x for x in per_request if ts_of(x) <= ts), key=ts_of, default=None)
        after = min((x for x in per_request if ts_of(x) > ts), key=ts_of, default=None)
        entry = {"timestamp": r["timestamp"], "remote": remote,
                 "replacement_items": len(rh),
                 "input_tokens_before": (before or {}).get("input_tokens"),
                 "input_tokens_after": (after or {}).get("input_tokens")}
        compaction_log.append(entry)
        cd = trace_dir / sid("compaction", p.get("id") or r["timestamp"])
        _write(cd, "meta.json", {"id": cd.name, "thread": thread, "record_type": r.get("type"), **entry})
        summary = p.get("message") or p.get("summary")
        if isinstance(summary, str) and summary.strip():  # local compaction leaves a readable summary
            _write(cd, "summary.md", summary)

    usage_keys = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens",
                  "reasoning_output_tokens", "total_tokens")
    usage = {k: sum(int(x.get(k) or 0) for x in per_request) for k in usage_keys}
    usage["input_tokens_details"] = {"cached_tokens": usage["cached_input_tokens"],
                                     "cache_write_tokens": usage["cache_write_input_tokens"]}
    usage["output_tokens_details"] = {"reasoning_tokens": usage["reasoning_output_tokens"]}
    usage["requests"] = len(per_request)
    usage["max_request_input_tokens"] = max((int(x.get("input_tokens") or 0) for x in per_request), default=0)
    return {"thread": thread, "user_messages": len(users), "steps": len(steps), "calls": n_calls,
            "usage": usage, "per_request": per_request, "compactions": compaction_log,
            "last_agent_message": last_agent_message}
