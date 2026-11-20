"""The model proxy the academic baselines use: COMPASS's localhost Responses-API proxy
(compass/runner/proxy.py, unchanged) plus two things a context manager needs.

- `on_response(n, request, status, usage)`: called after each forwarded model call with the
  request that was actually sent and the provider-reported usage, so a manager can calibrate its
  token count and acknowledge what the model has read.
- A synthetic final response: when the transform returns {"__synthetic_final__": text}, the proxy
  does not call the model. It streams back a completed response holding one assistant message
  with that text, which ends Codex's turn. CLM uses it to stop a run whose context is still over
  budget after its final turn, as its release does.

Like COMPASS's proxy, it only ever connects to chatgpt.com.
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Callable

from compass.runner.proxy import ModelProxy, usage_from_sse

SYNTHETIC = "__synthetic_final__"


def synthetic_sse(text: str, model: str = "") -> bytes:
    rid, mid = f"resp_local_{uuid.uuid4().hex}", f"msg_local_{uuid.uuid4().hex}"
    now = int(time.time())
    item = {"type": "message", "id": mid, "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}]}
    usage = {"input_tokens": 0, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 0,
             "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 0}
    base = {"id": rid, "object": "response", "created_at": now, "model": model}
    events = [
        ("response.created", {"type": "response.created", "sequence_number": 0,
                              "response": dict(base, status="in_progress", output=[])}),
        ("response.output_item.done", {"type": "response.output_item.done", "sequence_number": 1,
                                       "output_index": 0, "item": item}),
        ("response.completed", {"type": "response.completed", "sequence_number": 2,
                                "response": dict(base, status="completed", completed_at=now,
                                                 output=[item], usage=usage)}),
    ]
    return b"".join(f"event: {e}\ndata: {json.dumps(d)}\n\n".encode() for e, d in events)


class BaselineProxy(ModelProxy):
    def __init__(self, *a, on_response: Callable[[int, dict | None, int, dict | None], None] | None = None, **kw):
        super().__init__(*a, **kw)
        self.on_response = on_response
        self.n_synthetic = 0

    def _forward(self, h, path, body, headers, info):
        req = None
        if body[:1] == b"{":
            try:
                req = json.loads(body)
            except ValueError:
                req = None
        if isinstance(req, dict) and SYNTHETIC in req:
            raw = synthetic_sse(str(req[SYNTHETIC]), str(req.get("model") or ""))
            h.send_response(200)
            h.send_header("Content-Type", "text/event-stream")
            h.send_header("Connection", "close")
            h.end_headers()
            try:
                h.wfile.write(raw)
                h.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                info["client_disconnected"] = True
            info["synthetic_final"] = True
            self.n_synthetic += 1
            return 200, {}, raw
        status, resp_headers, raw = super()._forward(h, path, body, headers, info)
        if self.on_response is not None and "internal" not in info:
            try:
                self.on_response(info["n"], req, status, usage_from_sse(raw) if status == 200 else None)
            except Exception as e:  # never break the agent because of the manager's bookkeeping
                info["on_response_error"] = repr(e)
        return status, resp_headers, raw
