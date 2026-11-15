#!/usr/bin/env python3
"""Minimal stdio MCP server for the Phase 0 smoke task (no dependencies).

Tools:
  search_companies(query, page)  -> short snippets, 10 per page
  get_profile(company)           -> a long (~3.5K token) profile page that names the CEO
  get_registry_dump()            -> one very large (~40K token) result, to exercise truncation

The data are synthetic and deterministic (seeded), so every method sees the same environment.
Every call is appended to $SMOKE_TOOL_LOG (if set) for later comparison with traces.
"""
import json
import os
import random
import sys
import time

RNG = random.Random(20261113)
FIRST = ["Ava", "Liam", "Mia", "Noah", "Zoe", "Ethan", "Iris", "Omar", "Lena", "Ravi",
         "Sofia", "Kenji", "Nora", "Diego", "Hana", "Felix", "Priya", "Jonas", "Maya", "Tariq"]
LAST = ["Okafor", "Lindqvist", "Tanaka", "Moreau", "Haddad", "Novak", "Castillo", "Brennan",
        "Iyer", "Kowalski", "Mbeki", "Larsen", "Quint", "Reyes", "Strand", "Volkov"]
SECTORS = ["solar", "logistics", "biotech", "fintech", "robotics", "packaging", "aerospace"]
WORDS = ("market growth capacity revenue segment strategy customers platform regional supply "
         "contract partnership operations quarterly guidance product expansion facility").split()

COMPANIES = []
for i in range(40):
    name = f"{RNG.choice(['Blue', 'North', 'Iron', 'Clear', 'Bright', 'Silver'])}" \
           f"{RNG.choice(['field', 'gate', 'stone', 'line', 'wave', 'peak'])} " \
           f"{RNG.choice(['Systems', 'Labs', 'Holdings', 'Works', 'Group'])} {i:02d}"
    COMPANIES.append({
        "name": name,
        "sector": RNG.choice(SECTORS),
        "ceo": f"{RNG.choice(FIRST)} {RNG.choice(LAST)}",
        "former_ceo": f"{RNG.choice(FIRST)} {RNG.choice(LAST)}",
        "founded": RNG.randint(1960, 2020),
    })


def filler(rng, n_words):
    return " ".join(rng.choice(WORDS) for _ in range(n_words))


HANDOVER = [  # SMOKE_HARD=1: paraphrased leadership changes, so a fixed regex cannot extract them
    "{former} handed the top job to {ceo} in {y} and moved to an advisory role.",
    "In {y} the board replaced {former}; {ceo} has led the company ever since.",
    "{ceo} took the helm in {y}, succeeding {former}, who had run the firm for a decade.",
    "Leadership passed from {former} to {ceo} in {y}, after a lengthy search.",
    "Since {y}, day-to-day leadership has rested with {ceo}; {former} now chairs a foundation.",
]


def profile(c):
    rng = random.Random(c["name"])
    paras = [filler(rng, 120) for _ in range(20)]
    if os.environ.get("SMOKE_HARD") == "1":
        y = c["founded"] + rng.randint(10, 40)
        paras[rng.randint(3, 17)] += " " + rng.choice(HANDOVER).format(former=c["former_ceo"], ceo=c["ceo"], y=y)
        paras[rng.randint(1, 18)] += f" {c['former_ceo']} was praised in a {y - 3} industry survey."
    else:
        # The current CEO appears once, deep in the page; the former CEO appears earlier (a distractor).
        paras[4] += f" In {c['founded'] + 5}, {c['former_ceo']} served as chief executive officer."
        paras[15] += f" The company's current chief executive officer is {c['ceo']}."
    return f"# {c['name']}\nSector: {c['sector']}\nFounded: {c['founded']}\n\n" + "\n\n".join(paras)


def search(query, page):
    q = (query or "").lower()
    hits = [c for c in COMPANIES if any(t in c["name"].lower() or t in c["sector"] for t in q.split())] or COMPANIES
    page = max(1, int(page or 1))
    chunk = hits[(page - 1) * 10: page * 10]
    return {"page": page, "total": len(hits),
            "results": [{"company": c["name"], "snippet": f"{c['sector']} company founded {c['founded']}"} for c in chunk]}


def registry_dump():
    rng = random.Random(7)
    rows = [f"{c['name']} | {c['sector']} | founded {c['founded']} | notes: {filler(rng, 250)}" for c in COMPANIES]
    return "\n".join(rows * 4)


TOOLS = [
    {"name": "search_companies", "description": "Search the company directory. Returns 10 snippets per page.",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "page": {"type": "integer"}},
                     "required": ["query"]}},
    {"name": "get_profile", "description": "Fetch a company's full profile page by exact company name.",
     "inputSchema": {"type": "object", "properties": {"company": {"type": "string"}}, "required": ["company"]}},
    {"name": "get_registry_dump", "description": "Return the entire company registry as one text dump.",
     "inputSchema": {"type": "object", "properties": {}}},
]


def call(name, args):
    if name == "search_companies":
        return json.dumps(search(args.get("query"), args.get("page")))
    if name == "get_profile":
        for c in COMPANIES:
            if c["name"].lower() == str(args.get("company", "")).strip().lower():
                return profile(c)
        raise ValueError(f"no company named {args.get('company')!r}")
    if name == "get_registry_dump":
        return registry_dump()
    raise ValueError(f"unknown tool {name}")


def log(entry):
    path = os.environ.get("SMOKE_TOOL_LOG")
    if path:
        with open(path, "a") as f:
            f.write(json.dumps(entry) + "\n")


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:  # notification
            continue
        try:
            if method == "initialize":
                result = {"protocolVersion": msg.get("params", {}).get("protocolVersion", "2025-06-18"),
                          "capabilities": {"tools": {}},
                          "serverInfo": {"name": "mock-directory", "version": "0.1"}}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                p = msg.get("params", {})
                t0 = time.time()
                text = call(p.get("name"), p.get("arguments") or {})
                log({"ts": t0, "tool": p.get("name"), "args": p.get("arguments"), "chars": len(text)})
                result = {"content": [{"type": "text", "text": text}], "isError": False}
            elif method == "ping":
                result = {}
            else:
                raise ValueError(f"unsupported method {method}")
            out = {"jsonrpc": "2.0", "id": mid, "result": result}
        except Exception as e:  # tool errors are reported as tool results
            if method == "tools/call":
                out = {"jsonrpc": "2.0", "id": mid,
                       "result": {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True}}
            else:
                out = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": str(e)}}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--gold":
        print(json.dumps({c["name"]: c["ceo"] for c in COMPANIES[:20]}, indent=1))
    else:
        main()
