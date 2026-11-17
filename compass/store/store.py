"""The COMPASS store (ADAPT-equivalent base): every full tool result, and anything the agent
saves, kept outside the context with a semantic address and a profile.

Layout under <state_dir>:
  store.sqlite         objects(address, kind, server, tool, args, blob, tokens, profile, created, updated, versions)
  objects/<sha>.json   content-addressed values

Addresses are deterministic (no LLM call per record; COMPASS C6):
  tool results   $.<server>.<tool>.<slug>_<h6>   slug from the first string argument, h6 from all args
  saved values   $.saved.<key>
  evicted requests  $.requests.r<N>   (the N-th request of the run; only with `--enable evict`)
A repeated identical call updates the same address (versions += 1).
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS objects (
  address TEXT PRIMARY KEY, kind TEXT, server TEXT, tool TEXT, args TEXT, blob TEXT, tokens INTEGER,
  profile TEXT, metadata TEXT, created REAL, updated REAL, versions INTEGER DEFAULT 1)
"""
MAX_PROFILE_FIELDS = 40


def est_tokens(s: str) -> int:
    return max(1, len(s) // 4)


def slug(s: str, n: int = 40) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").lower()
    return (s[:n] or "item").rstrip("_")


def profile(v, depth: int = 0):
    """Fields and value types, recursively, with sizes: what a later computation needs to know
    before loading the value (ADAPT §2.2.1, 'data property discovery')."""
    if isinstance(v, dict):
        fields = {}
        for k in list(v)[:MAX_PROFILE_FIELDS]:
            fields[k] = profile(v[k], depth + 1) if depth < 3 else type(v[k]).__name__
        return {"type": "object", "fields": fields, **({"more_fields": len(v) - MAX_PROFILE_FIELDS}
                                                        if len(v) > MAX_PROFILE_FIELDS else {})}
    if isinstance(v, list):
        item = profile(v[0], depth + 1) if v and depth < 3 else None
        return {"type": "array", "count": len(v), **({"items": item} if item else {})}
    if isinstance(v, str):
        return {"type": "string", "tokens": est_tokens(v)} if len(v) > 200 else "string"
    return type(v).__name__


class Store:
    def __init__(self, state_dir: Path):
        self.dir = Path(state_dir)
        (self.dir / "objects").mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.dir / "store.sqlite", timeout=60, isolation_level=None)
        # Every tool relay opens the store at Codex startup, all at the same instant. Switching a new
        # file to WAL can fail with "database is locked" without waiting for the busy timeout, and a
        # relay that dies then fails Codex's MCP handshake (13/52 COMPASS dev runs ended this way).
        # The runner now creates the store before Codex starts; this retry is the second guard.
        for k in range(50):
            try:
                self.db.execute("PRAGMA journal_mode=WAL")
                self.db.execute(SCHEMA)
                break
            except sqlite3.OperationalError as e:
                if "locked" not in str(e) or k == 49:
                    raise
                time.sleep(0.05 + 0.01 * k)

    # -- writes ---------------------------------------------------------------------------
    def _blob(self, value) -> tuple[str, int]:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True)
        sha = hashlib.sha256(raw.encode()).hexdigest()
        p = self.dir / "objects" / f"{sha}.json"
        if not p.exists():
            p.write_text(raw)
        return sha, est_tokens(raw)

    def _upsert(self, address, kind, server, tool, args, value, metadata=None) -> dict:
        sha, tokens = self._blob(value)
        now = time.time()
        prof = json.dumps(profile(value))
        row = self.db.execute("SELECT versions FROM objects WHERE address=?", (address,)).fetchone()
        if row:
            self.db.execute("UPDATE objects SET blob=?, tokens=?, profile=?, metadata=?, updated=?, versions=versions+1 "
                            "WHERE address=?", (sha, tokens, prof, json.dumps(metadata or {}), now, address))
        else:
            self.db.execute("INSERT INTO objects VALUES (?,?,?,?,?,?,?,?,?,?,?,1)",
                            (address, kind, server, tool, json.dumps(args), sha, tokens, prof,
                             json.dumps(metadata or {}), now, now))
        return {"address": address, "tokens": tokens}

    def put_tool_result(self, server: str, tool: str, args: dict, result) -> dict:
        first = next((v for v in (args or {}).values() if isinstance(v, str) and v.strip()), "")
        h6 = hashlib.sha1(json.dumps(args, sort_keys=True).encode()).hexdigest()[:6]
        address = f"$.{slug(server, 30)}.{slug(tool, 40)}.{slug(first) if first else 'call'}_{h6}"
        return self._upsert(address, "tool_result", server, tool, args, result)

    def save(self, key: str, value, metadata: dict | None = None) -> dict:
        return self._upsert(f"$.saved.{slug(key, 60)}", "saved", None, None, None, value, metadata)

    def put_request(self, n: int, text: str, standing: list[str] | None = None) -> dict:
        """The full text of the run's n-th request, once it has left the window (compass/runner/evict.py),
        and the rules of it that were kept in the window (compass/runner/standing.py)."""
        value = {"text": text} if standing is None else {"text": text, "standing": standing}
        return self._upsert(f"$.requests.r{n}", "request", None, None, None, value)

    # -- reads ----------------------------------------------------------------------------
    def ls(self, address: str = "$") -> dict:
        """At the root or a namespace: children with counts. At a leaf: its profile and provenance."""
        address = address.rstrip(".") or "$"
        row = self.db.execute("SELECT address, kind, server, tool, args, tokens, profile, metadata, versions "
                              "FROM objects WHERE address=?", (address,)).fetchone()
        if row:
            keys = ("address", "kind", "server", "tool", "args", "tokens", "profile", "metadata", "versions")
            d = dict(zip(keys, row))
            for k in ("args", "profile", "metadata"):
                d[k] = json.loads(d[k]) if d[k] else None
            return {"leaf": d}
        prefix = address + "."
        rows = self.db.execute("SELECT address, tokens FROM objects WHERE address LIKE ? ESCAPE '\\'",
                               (prefix.replace("_", "\\_") + "%",)).fetchall()
        children: dict = {}
        for a, t in rows:
            head = a[len(prefix):].split(".", 1)
            name = head[0]
            c = children.setdefault(name, {"objects": 0, "tokens": 0, "leaf": len(head) == 1})
            c["objects"] += 1
            c["tokens"] += t
        if not children:
            raise KeyError(f"no stored data at {address}")
        return {"namespace": address, "children": children}

    def ref(self, address: str, path: str | None = None):
        row = self.db.execute("SELECT blob FROM objects WHERE address=?", (address,)).fetchone()
        if not row:
            raise KeyError(f"no stored object at {address}")
        value = json.loads((self.dir / "objects" / f"{row[0]}.json").read_text())
        for part in re.findall(r"[^.\[\]]+|\[\d+\]", path or ""):
            if part.startswith("["):
                value = value[int(part[1:-1])]
            else:
                if not isinstance(value, dict) or part not in value:
                    raise KeyError(f"{address}: no field {part!r}")
                value = value[part]
        return value

    def summary(self) -> dict:
        rows = self.db.execute("SELECT kind, server, tool, COUNT(*), SUM(tokens) FROM objects "
                               "GROUP BY kind, server, tool").fetchall()
        return {"groups": [{"kind": k, "server": s, "tool": t, "objects": n, "tokens": tok}
                           for k, s, t, n, tok in rows],
                "objects": sum(r[3] for r in rows), "tokens": sum(r[4] or 0 for r in rows)}


def value_of_tool_result(result) -> object:
    """MCP CallToolResult -> the value to store: parsed JSON when the text is JSON."""
    if not isinstance(result, dict):
        return result
    texts = [c.get("text") for c in result.get("content") or [] if isinstance(c, dict) and c.get("type") == "text"]
    if result.get("structuredContent") is not None:
        return result["structuredContent"]
    if len(texts) == 1:
        try:
            return json.loads(texts[0])
        except (ValueError, TypeError):
            return {"text": texts[0]}
    return {"content": result.get("content")}
