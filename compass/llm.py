"""COMPASS's internal LLM calls (COMPASS_PLAN.md §3.7), e.g. the C1 structure design at run start.

Each call is one Responses-API request sent through the run's own model proxy, so it is logged in
<run>/requests/index.jsonl (tagged `"internal": <purpose>`) and its tokens count toward the
method's totals, like the agent's own requests. Its time counts toward the run's wall clock.
"""
from __future__ import annotations

import json
import time
import urllib.request


def _message(role: str, text: str) -> dict:
    return {"type": "message", "role": role, "content": [{"type": "input_text", "text": text}]}


def parse_sse(raw: str) -> tuple[str, dict | None]:
    """-> (output text, usage) from a streamed Responses reply."""
    text, usage, deltas = None, None, []
    for block in raw.split("\n\n"):
        for line in block.split("\n"):
            if not line.startswith("data: "):
                continue
            try:
                ev = json.loads(line[6:])
            except ValueError:
                continue
            kind = ev.get("type")
            if kind == "response.output_text.delta":
                deltas.append(ev.get("delta") or "")
            elif kind == "response.output_text.done":
                text = ev.get("text")
            elif kind == "response.completed":
                resp = ev.get("response") or {}
                usage = resp.get("usage")
                if text is None:
                    for item in resp.get("output") or []:
                        for c in item.get("content") or [] if isinstance(item, dict) else []:
                            if isinstance(c, dict) and c.get("type") == "output_text":
                                text = (text or "") + c.get("text", "")
    return (text if text is not None else "".join(deltas)), usage


def complete(base_url: str, *, model: str, system: str, user: str, schema: dict | None = None,
             schema_name: str = "output", effort: str = "medium", purpose: str = "internal",
             timeout: float = 180.0) -> dict:
    """One model call. Returns {"text", "json" (when a schema is given), "usage", "latency_s"};
    raises on HTTP errors, timeouts, or output that is not valid JSON when a schema is given."""
    body = {"model": model, "input": [_message("developer", system), _message("user", user)],
            "reasoning": {"effort": effort}, "store": False, "stream": True,
            "text": {"verbosity": "low"}}
    if schema is not None:
        body["text"]["format"] = {"type": "json_schema", "name": schema_name, "schema": schema, "strict": False}
    req = urllib.request.Request(base_url.rstrip("/") + "/responses", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "text/event-stream",
                                          "Authorization": "Bearer local", "X-Compass-Internal": purpose})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
    text, usage = parse_sse(raw)
    out = {"text": text, "usage": usage, "latency_s": round(time.time() - t0, 2)}
    if schema is not None:
        s = text.strip()
        if s.startswith("```"):
            s = s.strip("`").split("\n", 1)[1] if "\n" in s else s
        out["json"] = json.loads(s)
    return out
