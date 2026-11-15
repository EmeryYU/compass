#!/usr/bin/env python3
"""CompLit's two arXiv tools (`arxiv_search`, `read_paper`) as one stdio MCP server.

The same server, with the same tool names, descriptions and outputs, is given to every method.
The tool logic is a port of the CompLit repository's `complit/tools/arxiv.py`
(dayoon-ko/CompLit @ 8d586331, under third_party/complit_repo), with Inspect removed:
  - arxiv_search: the public arXiv API, queried twice (the free-text query as `all:<query>`
    plus a strict AND of its first four content words) and interleaved, as upstream
    (DUAL_QUERY = True, AND_TERMS = 4); same formatting and 25-result cap.
  - read_paper: ar5iv HTML -> text with BeautifulSoup (as upstream with bs4 installed),
    truncated at 24,000 characters. No figures (upstream default `read_paper_images=0`).
The functions marked "verbatim" are copied unchanged; tests/test_complit.py checks them against
the upstream source with `ast` (the upstream file is never imported or executed).

Added for the harness (not in upstream):
  - A disk cache of raw HTTP bodies (gzip, keyed by URL), shared by every run and method, so a
    query or paper fetched once is answered identically afterwards and not refetched. Only
    successful responses and definite 404s are cached; transport errors and API feeds with no
    entries never are.
  - A cross-process throttle per host (fcntl lock file in the cache dir), held through the
    request, so concurrent runs together make one request at a time per host:
    export.arxiv.org every >= 3 s (arXiv API terms of use), ar5iv every >= 1 s.
    Upstream throttles only the API (0.5 s, per process) and retries 429/5xx; ar5iv is
    neither throttled nor retried upstream. Here both are, with the same retry delays.
  - A per-call deadline (default 50 s, under Codex's 60 s MCP tool timeout): when waiting for
    the throttle or a retry would exceed it, the call returns upstream's transport-error
    message ("... Retry the same query ...") instead of hanging.
  - A JSON-lines call log ($COMPLIT_CALL_LOG): tool, arguments, output size, cache hits,
    throttle wait, and the arXiv ids returned (search hits) or read in full. Never shown to the agent.

Environment: COMPLIT_CACHE_DIR (required), COMPLIT_CALL_LOG, COMPLIT_API_MIN_INTERVAL (3.0),
COMPLIT_AR5IV_MIN_INTERVAL (1.0), COMPLIT_CALL_DEADLINE_S (50), COMPLIT_OFFLINE=1 (cache only:
a miss is a transport error; for tests and replays).
Run with the CompLit venv's python and -I (third_party/complit_venv: beautifulsoup4 pinned).
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from itertools import zip_longest
from pathlib import Path

UPSTREAM = "dayoon-ko/CompLit@8d586331d9515a7dd8947f0598a29f461eaed19e complit/tools/arxiv.py"

# --- upstream constants (verbatim values) -------------------------------------------------------
ARXIV_API = "https://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
AR5IV_URL = "https://ar5iv.labs.arxiv.org/html/{}"
MAX_PAPER_CHARS = 24000
_RETRY_DELAYS = (5, 15, 30, 60)
_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
DUAL_QUERY = True
AND_TERMS = 4

_QUERY_STOPWORDS = frozenset("""a an the of for and or to in on with using via based by from that
this these those is are was were be been we our their its it as at into over under between within
can could should would may might will shall do does did not no than then there here which who whom
whose what when where why how paper method approach model models study work research propose
proposed novel new results result show shows shown also more most such other others only very""".split())

# Upstream sends "paper-search-eval/1.0 (inspect_ai)"; a generic client name, no contact details.
USER_AGENT = "complit-mcp/1.0"


# --- harness additions: cache, throttle, deadline ----------------------------------------------
class TransportError(Exception):
    pass


class HTTPStatus(Exception):
    def __init__(self, code: int):
        super().__init__(f"HTTP Error {code}")
        self.code = code


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


CACHE_DIR = Path(os.environ.get("COMPLIT_CACHE_DIR") or Path(__file__).resolve().parents[2] / "results" / "complit_arxiv_cache")
INTERVAL = {"export.arxiv.org": _env_float("COMPLIT_API_MIN_INTERVAL", 3.0),
            "ar5iv.labs.arxiv.org": _env_float("COMPLIT_AR5IV_MIN_INTERVAL", 1.0)}
DEADLINE_S = _env_float("COMPLIT_CALL_DEADLINE_S", 50.0)
OFFLINE = os.environ.get("COMPLIT_OFFLINE") == "1"
_host_locks = {h: threading.Lock() for h in INTERVAL}
_tls = threading.local()  # per tool call: deadline and stats


def _stats() -> dict:
    if not hasattr(_tls, "stats"):
        _tls.stats = {"requests": 0, "cache_hits": 0, "wait_s": 0.0, "retries": 0}
    return _tls.stats


def _cache_path(url: str) -> Path:
    h = hashlib.sha256(url.encode()).hexdigest()
    return CACHE_DIR / h[:2] / f"{h}.json.gz"


def _cache_get(url: str) -> dict | None:
    p = _cache_path(url)
    try:
        with gzip.open(p, "rt", encoding="utf-8") as f:
            d = json.load(f)
        return d if d.get("url") == url else None
    except (OSError, ValueError, EOFError):
        return None


def _cache_put(url: str, status: int, body: str, ctype: str) -> None:
    p = _cache_path(url)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump({"url": url, "status": status, "content_type": ctype, "body": body,
                   "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, f)
    tmp.replace(p)


def _remaining() -> float:
    return getattr(_tls, "deadline", time.monotonic() + DEADLINE_S) - time.monotonic()


def _request(url: str, timeout: float) -> tuple[int, str, str]:
    """One throttled GET. The per-host lock (in-process) and lock file (cross-process) are held
    through the request; the next request to the host waits INTERVAL after this one ends."""
    import fcntl
    host = urllib.parse.urlparse(url).hostname or ""
    interval = INTERVAL.get(host, 1.0)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    with _host_locks.setdefault(host, threading.Lock()), open(CACHE_DIR / f".throttle-{host}", "a+") as lf:
        while True:  # poll the cross-process lock so the deadline still applies while waiting
            try:
                fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if _remaining() < 1:
                    raise TransportError("arXiv rate limiter busy (other runs are querying); timed out waiting")
                time.sleep(0.1)
        try:
            lf.seek(0)
            raw = lf.read().strip()
            wait = interval - (time.time() - (float(raw) if raw else 0.0))
            if wait > 0:
                if wait > _remaining() - 1:
                    raise TransportError("arXiv rate limiter busy; timed out waiting")
                time.sleep(wait)
            _stats()["wait_s"] += time.monotonic() - t0
            _stats()["requests"] += 1
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=max(1.0, min(timeout, _remaining()))) as resp:
                    return resp.status, resp.read().decode("utf-8", errors="replace"), \
                        resp.headers.get("content-type", "").lower()
            except urllib.error.HTTPError as e:
                e.close()  # a long-lived server must not leak the response's socket
                raise HTTPStatus(e.code) from None
            finally:
                lf.seek(0)
                lf.truncate()
                lf.write(repr(time.time()))
                lf.flush()
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def _get(url: str, timeout: float) -> tuple[int, str, str]:
    """Cached GET with upstream's retry policy (429/5xx and transport errors: wait 5, 15, 30, 60 s),
    cut short by the call deadline. Returns (status, body, content_type); 404 is a result."""
    hit = _cache_get(url)
    if hit is not None:
        _stats()["cache_hits"] += 1
        return hit["status"], hit["body"], hit.get("content_type", "")
    if OFFLINE:
        raise TransportError("offline mode: not in the cache")
    last: Exception | None = None
    for delay in (*_RETRY_DELAYS, None):
        try:
            status, body, ctype = _request(url, timeout)
            # An API feed with no entries is not cached: arXiv sometimes returns empty feeds under
            # load, and a cached one would turn a transient failure into a permanent "no results".
            if status == 200 and not (url.startswith(ARXIV_API) and "<entry>" not in body):
                _cache_put(url, status, body, ctype)
            return status, body, ctype
        except HTTPStatus as e:
            if e.code == 404:
                _cache_put(url, 404, "", "")
                return 404, "", ""
            last = e
            if e.code not in _RETRYABLE_STATUS:
                break
        except TransportError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
        if delay is None or delay > _remaining() - 2:
            break
        _stats()["retries"] += 1
        time.sleep(delay)
    raise TransportError(f"{type(last).__name__}: {last}" if last else "arXiv fetch failed")


# --- arxiv_search (upstream logic) ----------------------------------------------------------------
def _fetch(query: str, max_results: int) -> str:
    return _fetch_raw(f"all:{query}", max_results)


def _fetch_raw(search_query: str, max_results: int) -> str:
    params = urllib.parse.urlencode({"search_query": search_query, "start": 0, "max_results": max_results})
    status, body, _ = _get(f"{ARXIV_API}?{params}", timeout=30)
    if status != 200:
        raise HTTPStatus(status)
    return body


def _and_query(query: str, k: int = AND_TERMS) -> str:  # verbatim
    seen, terms = set(), []
    for t in re.findall(r"[A-Za-z][A-Za-z0-9\-]+", query.lower()):
        if t in _QUERY_STOPWORDS or len(t) <= 2 or t in seen:
            continue
        seen.add(t)
        terms.append(t)
        if len(terms) == k:
            break
    return " AND ".join(f"all:{t}" for t in terms) if len(terms) >= 2 else ""


def _id_from_url(entry_id: str) -> str:  # verbatim
    return re.sub(r"^https?://arxiv\.org/abs/", "", (entry_id or "").strip())


def _entries(xml_text: str) -> list:  # verbatim
    return ET.fromstring(xml_text).findall(f"{ATOM}entry")


def _entry_id(e) -> str:  # verbatim
    return _id_from_url(e.findtext(f"{ATOM}id") or "")


def _interleave(primary: list, secondary: list, limit: int) -> list:  # verbatim
    merged, seen = [], set()
    for a, b in zip_longest(primary, secondary):
        for e in (a, b):
            if e is None:
                continue
            eid = _entry_id(e)
            if eid in seen:
                continue
            seen.add(eid)
            merged.append(e)
            if len(merged) >= limit:
                return merged
    return merged


def _format_entries(entries: list) -> str:  # verbatim
    if not entries:
        return "No results found. Try different or broader search terms."

    blocks: list[str] = []
    for idx, e in enumerate(entries, 1):
        title = " ".join((e.findtext(f"{ATOM}title") or "").split())
        published = e.findtext(f"{ATOM}published") or ""
        year = published[:4]
        authors = [
            (a.findtext(f"{ATOM}name") or "").strip()
            for a in e.findall(f"{ATOM}author")
        ]
        authors_str = ", ".join(authors[:6]) + (" et al." if len(authors) > 6 else "")
        summary = " ".join((e.findtext(f"{ATOM}summary") or "").split())
        if len(summary) > 500:
            summary = summary[:500] + "..."
        arxiv_id = _id_from_url(e.findtext(f"{ATOM}id") or "")
        blocks.append(
            f"[{idx}] {title}\n"
            f"    arxiv_id: {arxiv_id} | year: {year}\n"
            f"    authors: {authors_str}\n"
            f"    abstract: {summary}"
        )
    return "\n\n".join(blocks)


def _format(xml_text: str) -> str:  # verbatim
    return _format_entries(_entries(xml_text))


def arxiv_search(query: str, max_results: int = 10) -> str:
    """Upstream's `execute` body, synchronous."""
    max_results = max(1, min(int(max_results), 25))
    try:
        xml_text = _fetch(query, max_results)
        strict = _and_query(query) if DUAL_QUERY else ""
        if strict:
            try:
                broad_entries = _entries(xml_text)
                strict_entries = _entries(_fetch_raw(strict, max_results))
                if strict_entries:
                    return _format_entries(
                        _interleave(strict_entries, broad_entries, max_results)
                    )
            except Exception:
                pass
    except Exception as e:
        return (
            f"arXiv search could not be completed ({type(e).__name__}: {e}). "
            "This is a transport error, NOT an empty result set: the query was "
            "never executed. Retry the same query rather than reformulating it."
        )
    try:
        return _format(xml_text)
    except ET.ParseError as e:
        return f"Failed to parse arXiv response ({e}). Try again."


# --- read_paper (upstream logic, text only) -------------------------------------------------------
def _normalize_arxiv_id(arxiv_id: str) -> str:  # verbatim
    return re.sub(r"v\d+$", "", arxiv_id.strip())


def _fetch_paper_html(arxiv_id: str) -> str:
    status, html, ctype = _get(AR5IV_URL.format(_normalize_arxiv_id(arxiv_id)), timeout=60)
    if status != 200:
        return ""
    if "html" not in ctype:
        return ""
    head = html[:2000]
    if "This paper does not exist" in head or "Conversion failed" in head:
        return ""
    return html


def _html_to_text(html: str) -> str:  # verbatim
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style"]):
            tag.decompose()
        root = (
            soup.find("article")
            or soup.find("div", class_="ltx_document")
            or soup.body
            or soup
        )
        text = " ".join(root.get_text(" ").split())
    except Exception:
        text = " ".join(re.sub(r"<[^>]+>", " ", html).split())
    return text


def _fetch_paper_text(arxiv_id: str) -> str:  # verbatim
    html = _fetch_paper_html(arxiv_id)
    return _html_to_text(html) if html else ""


_NO_ID = "No arxiv_id provided. Pass an id from arxiv_search results."


def _read_error(arxiv_id: str, e: Exception) -> str:  # verbatim
    return (
        f"Failed to read paper {arxiv_id} ({type(e).__name__}: {e}). "
        "Try again or pick another candidate."
    )


def _unavailable(arxiv_id: str) -> str:  # verbatim
    return (
        f"Full text for {arxiv_id} is unavailable on ar5iv. Rely on the "
        "abstract from arxiv_search, or try another candidate."
    )


def _truncate(text: str) -> str:  # verbatim
    if len(text) > MAX_PAPER_CHARS:
        return text[:MAX_PAPER_CHARS] + "\n...[truncated]"
    return text


def read_paper(arxiv_id: str) -> str:
    """Upstream's text-only `execute` body, synchronous."""
    if not arxiv_id or not str(arxiv_id).strip():
        return _NO_ID
    try:
        text = _fetch_paper_text(str(arxiv_id))
    except Exception as e:
        return _read_error(arxiv_id, e)
    if not text:
        return _unavailable(arxiv_id)
    return _truncate(text)


# --- MCP tool definitions: names, descriptions and parameters from upstream's docstrings -----------
TOOLS = [
    {"name": "arxiv_search",
     "description": "Search arXiv for papers matching a query.\n\nReturns:\n    A numbered list of matching papers "
                    "with title, arxiv_id, year, authors\n    and a truncated abstract.",
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "Free-text search terms (keywords, concepts, author names, etc.). "
                                                    "Searches titles, abstracts, authors and other fields."},
         "max_results": {"type": "integer", "default": 10,
                         "description": "Number of results to return (default 10, keep modest)."}},
         "required": ["query"], "additionalProperties": False}},
    {"name": "read_paper",
     "description": "Read the full text of one arXiv paper to verify it against the description.\n\n"
                    "Use this once you have a promising candidate from arxiv_search: fetch its\n"
                    "full text and check whether it actually satisfies the constraints in the\n"
                    "description before reporting it.\n\nReturns:\n    The paper's full text (title, abstract, "
                    "body, tables), truncated if long.",
     "inputSchema": {"type": "object", "properties": {
         "arxiv_id": {"type": "string", "description": "The arXiv id of the paper (e.g. \"2106.09063\" or "
                                                       "\"2106.09063v4\"), as shown in arxiv_search results."}},
         "required": ["arxiv_id"], "additionalProperties": False}},
]


def call_tool(name: str, args: dict) -> str:
    _tls.deadline = time.monotonic() + DEADLINE_S
    _tls.stats = {"requests": 0, "cache_hits": 0, "wait_s": 0.0, "retries": 0}
    if name == "arxiv_search":
        if not isinstance(args.get("query"), str):
            raise ValueError("arxiv_search needs a string `query`")
        mr = args.get("max_results", 10)
        try:
            mr = int(mr)
        except (TypeError, ValueError):
            mr = 10
        return arxiv_search(args["query"], mr)
    if name == "read_paper":
        return read_paper(str(args.get("arxiv_id") or ""))
    raise ValueError(f"unknown tool {name!r}")


# --- stdio JSON-RPC loop --------------------------------------------------------------------------
_out_lock = threading.Lock()


def _send(obj: dict) -> None:
    with _out_lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


def _log(entry: dict) -> None:
    path = os.environ.get("COMPLIT_CALL_LOG")
    if path:
        with _out_lock, open(path, "a") as f:
            f.write(json.dumps(entry) + "\n")


def _handle_call(mid, params: dict) -> None:
    name, args = params.get("name"), params.get("arguments") or {}
    t0 = time.time()
    try:
        text, err = call_tool(name, args), False
    except Exception as e:  # bad arguments: a tool error the agent can read
        text, err = f"error: {e}", True
    # ids the agent was shown (search hits) or read in full: for "saw / read the gold paper" diagnostics
    if name == "arxiv_search":
        ids = re.findall(r"^    arxiv_id: (\S+) \| year:", text, re.M)
    else:
        ids = [str(args.get("arxiv_id") or "").strip()] if not err and not text.startswith(
            ("Full text for", "Failed to read paper", "No arxiv_id provided")) else []
    _log({"ts": round(t0, 3), "tool": name, "args": args, "chars": len(text), "is_error": err,
          "elapsed_s": round(time.time() - t0, 2), **{k: round(v, 2) if isinstance(v, float) else v
                                                      for k, v in _stats().items()},
          "transport_error": text.startswith(("arXiv search could not be completed", "Failed to read paper")),
          "ids": ids})
    _send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": err}})


def main() -> None:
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
        if method == "tools/call":  # concurrent calls do not queue behind each other's throttle waits
            threading.Thread(target=_handle_call, args=(mid, msg.get("params") or {}), daemon=True).start()
            continue
        if method == "initialize":
            result = {"protocolVersion": (msg.get("params") or {}).get("protocolVersion", "2025-06-18"),
                      "capabilities": {"tools": {}}, "serverInfo": {"name": "complit-arxiv", "version": "1.0"}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "ping":
            result = {}
        else:
            _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unsupported method {method}"}})
            continue
        _send({"jsonrpc": "2.0", "id": mid, "result": result})


if __name__ == "__main__":
    main()
