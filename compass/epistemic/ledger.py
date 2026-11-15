"""What the agent has actually inspected, for checking ABSENT scopes and sources (P3 ledger).

Until C2 adds segment-level coverage, the ledger is coarse:
  $.<server>.<tool>.<name>_<h6>   a stored tool result (exact address), or a namespace prefix
                                  such as $.canvas.list_courses with at least one stored result
  ...#<part>                      a part of a stored result (checked at the document level)
  file:<path>                     a file that exists in the agent's workspace (or an absolute path)
  http(s)://...                   a URL that appears in the arguments of a stored call
"""
from __future__ import annotations

from pathlib import Path


class Ledger:
    def __init__(self, addresses: set[str] | None = None, args_text: str = "", workspace: Path | None = None,
                 loader=None):
        self.addresses = set(addresses or ())
        self.args_text = args_text
        self.ws = Path(workspace) if workspace else None
        self._prefixes = {a.rsplit(".", k)[0] for a in self.addresses for k in (1, 2)}
        self._loader = loader   # address -> stored value (for checks that read a source, e.g. a set's size)

    @classmethod
    def from_store(cls, store, workspace: Path | None = None) -> "Ledger":
        rows = store.db.execute("SELECT address, args FROM objects").fetchall()
        return cls({a for a, _ in rows}, "\n".join(x or "" for _, x in rows), workspace, loader=store.ref)

    def value(self, ref: str):
        """The content behind a reference: a stored value, or a workspace file's text. KeyError if unknown."""
        r = ref[4:] if ref.startswith("ref:") else ref
        base = r.split("#", 1)[0].strip()
        if base.startswith("$.") and base in self.addresses and self._loader:
            return self._loader(base)
        if base.startswith("file:"):
            p = Path(base[5:])
            p = p if p.is_absolute() or not self.ws else self.ws / p
            if p.is_file():
                return p.read_text(errors="replace")
        raise KeyError(ref)

    def has(self, ref: str) -> bool:
        r = ref[4:] if ref.startswith("ref:") else ref
        base = r.split("#", 1)[0].strip()
        if base.startswith("$."):
            return base in self.addresses or base in self._prefixes
        if base.startswith("file:"):
            p = Path(base[5:])
            if not p.is_absolute():
                if not self.ws:
                    return False
                p = self.ws / p
            return p.exists()
        if base.startswith(("http://", "https://")):
            return base in self.args_text
        return False
