"""COMPASS model proxy: a localhost Responses-API provider in front of the ChatGPT backend.

Why it exists: Codex compacts *locally*, honoring `compact_prompt`, only when its model provider
is not the built-in OpenAI provider (PHASE0_REPORT.md F6). ADAPT uses the same seam.

What it does per request (POST {base}/responses from Codex):
  1. optional `transform(body, ctx) -> new body | None` (COMPASS's context hook; None = unchanged);
  2. forwards to https://chatgpt.com/backend-api/codex<path> with the ChatGPT login read fresh
     from auth.json (so token refreshes by other Codex processes are picked up);
  3. streams the SSE reply back to Codex unchanged;
  4. records metadata, usage (from `response.completed`) and the quota headers to
     <log_dir>/index.jsonl, and the gzipped request/response bodies.

It only ever connects to chatgpt.com. It binds 127.0.0.1 on a free port.
"""
from __future__ import annotations

import gzip
import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

UPSTREAM_HOST = "chatgpt.com"
UPSTREAM_PREFIX = "/backend-api/codex"
DROP_REQ = {"host", "content-length", "authorization", "connection", "accept-encoding", "chatgpt-account-id",
            "x-compass-internal"}
DROP_RESP = {"transfer-encoding", "content-length", "connection", "content-encoding"}
QUOTA_PREFIX = "x-codex-"


def load_login(auth_path: Path) -> tuple[str, str]:
    d = json.loads(Path(auth_path).read_text())
    t = d.get("tokens") or {}
    if not t.get("access_token") or not t.get("account_id"):
        raise RuntimeError(f"no ChatGPT tokens in {auth_path}; run `codex login`")
    return t["access_token"], t["account_id"]


def usage_from_sse(raw: bytes) -> dict | None:
    """The `response.completed` event carries response.usage."""
    for block in raw.split(b"\n\n")[::-1]:
        for line in block.split(b"\n"):
            if line.startswith(b"data: ") and b'"response.completed"' in line:
                try:
                    return json.loads(line[6:])["response"].get("usage")
                except (ValueError, KeyError):
                    return None
    return None


class ModelProxy:
    def __init__(self, log_dir: Path, auth_path: Path, transform: Callable[[dict, dict], dict] | None = None,
                 save_bodies: bool = True):
        self.log_dir, self.auth_path = Path(log_dir), Path(auth_path)
        self.transform = transform
        self.save_bodies = save_bodies
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._n = 0
        self.server: ThreadingHTTPServer | None = None
        self.usage_total = {"input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0,
                            "requests": 0}
        self.last_quota: dict = {}

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def start(self) -> str:
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"   # close-delimited streaming; no chunk framing needed

            def log_message(self, *a):      # quiet
                pass

            def do_POST(self):
                proxy._handle(self)

            def do_GET(self):
                proxy._handle(self)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self.base_url

    def stop(self) -> None:
        if self.server:
            self.server.shutdown()
            self.server.server_close()

    # ---------------------------------------------------------------------------------------
    def _handle(self, h: BaseHTTPRequestHandler) -> None:
        with self._lock:
            self._n += 1
            n = self._n
        t0 = time.time()
        path = h.path[3:] if h.path.startswith("/v1") else h.path
        length = int(h.headers.get("content-length") or 0)
        body = h.rfile.read(length) if length else b""
        info: dict = {"n": n, "started": t0, "method": h.command, "path": path}
        if h.headers.get("x-compass-internal"):   # COMPASS's own call (compass/llm.py), not the agent's
            info["internal"] = h.headers["x-compass-internal"]
        if self.transform and body and not h.headers.get("content-encoding") and "internal" not in info:
            try:
                req2 = self.transform(json.loads(body), {"n": n, "path": path, "headers": dict(h.headers)})
                if req2 is not None:          # None = leave the request byte-for-byte unchanged
                    body = json.dumps(req2).encode()
                    info["transformed"] = True
            except Exception as e:  # never break the agent because of the context hook
                info["transform_error"] = repr(e)
        headers = {k: v for k, v in h.headers.items() if k.lower() not in DROP_REQ}
        status, resp_headers, raw = self._forward(h, path, body, headers, info)
        info.update(ended=time.time(), latency_s=round(time.time() - t0, 3), status=status)
        quota = {k: v for k, v in resp_headers.items() if k.lower().startswith(QUOTA_PREFIX)}
        if quota:
            self.last_quota = quota
            info["quota"] = {k: quota[k] for k in quota if "percent" in k or "reset" in k}
        u = usage_from_sse(raw) if status == 200 else None
        if u:
            info["usage"] = u
            with self._lock:
                self.usage_total["requests"] += 1
                self.usage_total["input_tokens"] += int(u.get("input_tokens") or 0)
                self.usage_total["cached_tokens"] += int((u.get("input_tokens_details") or {}).get("cached_tokens") or 0)
                self.usage_total["output_tokens"] += int(u.get("output_tokens") or 0)
                self.usage_total["reasoning_tokens"] += int((u.get("output_tokens_details") or {}).get("reasoning_tokens") or 0)
        with self._lock, open(self.log_dir / "index.jsonl", "a") as f:
            f.write(json.dumps(info) + "\n")
        if self.save_bodies:
            with gzip.open(self.log_dir / f"{n:06d}.json.gz", "wt") as f:
                json.dump({"request": json.loads(body) if body[:1] == b"{" else None, "status": status,
                           "response_sse": raw.decode("utf-8", "replace")}, f)

    def _forward(self, h, path, body, headers, info):
        for attempt in (1, 2):
            token, account = load_login(self.auth_path)
            up = dict(headers, Authorization=f"Bearer {token}", **{"ChatGPT-Account-ID": account},
                      **{"Accept-Encoding": "identity", "Content-Length": str(len(body))})
            conn = http.client.HTTPSConnection(UPSTREAM_HOST, timeout=900)
            try:
                conn.request(h.command, UPSTREAM_PREFIX + path, body=body if body else None, headers=up)
                resp = conn.getresponse()
            except Exception as e:
                conn.close()
                if attempt == 2:
                    msg = json.dumps({"error": {"message": f"compass proxy: upstream error {e!r}"}}).encode()
                    h.send_response(502)
                    h.send_header("Content-Type", "application/json")
                    h.end_headers()
                    h.wfile.write(msg)
                    return 502, {}, msg
                continue
            if resp.status == 401 and attempt == 1:   # token may have just been refreshed on disk
                resp.read()
                conn.close()
                time.sleep(1)
                continue
            resp_headers = {k: v for k, v in resp.getheaders()}
            h.send_response(resp.status)
            for k, v in resp_headers.items():
                if k.lower() not in DROP_RESP:
                    h.send_header(k, v)
            h.send_header("Connection", "close")
            h.end_headers()
            chunks = []
            try:
                while True:
                    c = resp.read1(65536)
                    if not c:
                        break
                    chunks.append(c)
                    h.wfile.write(c)
                    h.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                info["client_disconnected"] = True
            finally:
                conn.close()
            return resp.status, resp_headers, b"".join(chunks)
        return 0, {}, b""
