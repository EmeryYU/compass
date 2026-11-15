"""CompLit adapter, scorer and MCP server.

  python3 -m unittest tests.test_complit -v

No network: the MCP server tests use a local HTTP server or an offline, pre-filled cache.
Upstream code (third_party/complit_repo) is compared with `ast` only, never imported or run.
"""
from __future__ import annotations

import ast
import gzip
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bench.adapters import complit, complit_mcp, complit_scoring as cs  # noqa: E402
from bench.core.task import Prepared  # noqa: E402

UPSTREAM = ROOT / "third_party" / "complit_repo" / "complit"
GOLD = "1709.00308"


def J(title="", arxiv_id="", rationale="", confidence="high") -> str:
    return json.dumps({"title": title, "arxiv_id": arxiv_id, "rationale": rationale, "confidence": confidence})


def std(text: str, gold: str = GOLD) -> dict:
    return cs.score_completion(text, answerable=True, gold_arxiv=gold)


def unmet(text: str, near_miss: str = GOLD) -> dict:
    return cs.score_completion(text, answerable=False, gold_arxiv=near_miss)


class StandardScoring(unittest.TestCase):
    def test_exact_id_on_last_line(self):
        r = std("I checked the paper's affiliations.\n" + J("Comprehensive survey ...", GOLD))
        self.assertTrue(r["correct"])
        self.assertEqual(r["verdict"], "found")

    def test_id_forms_normalized(self):
        for form in ("1709.00308v2", "arXiv:1709.00308", "arxiv: 1709.00308v1", "https://arxiv.org/abs/1709.00308v3",
                     "http://www.arxiv.org/pdf/1709.00308.pdf", " 1709.00308 "):
            self.assertTrue(std(J("t", form))["correct"], form)

    def test_gold_with_version_is_normalized_too(self):
        self.assertTrue(std(J("t", GOLD), gold="1709.00308v4")["correct"])

    def test_old_style_id(self):
        self.assertTrue(std(J("t", "hep-th/9901001v2"), gold="hep-th/9901001")["correct"])
        self.assertFalse(std(J("t", "hep-th/9901002"), gold="hep-th/9901001")["correct"])

    def test_wrong_id(self):
        r = std(J("Comprehensive survey ...", "1709.00309"))
        self.assertFalse(r["correct"])
        self.assertTrue(r["committed"])

    def test_right_title_without_id_is_wrong(self):
        # upstream scores answerable sets on the arXiv id alone
        self.assertFalse(std(J("Comprehensive survey of deep learning in remote sensing", ""))["correct"])

    def test_abstaining_is_wrong(self):
        r = std(J("", "", "No paper satisfies all constraints."))
        self.assertFalse(r["correct"])
        self.assertEqual(r["verdict"], "no_match")
        self.assertFalse(r["committed"])

    def test_no_json_or_empty_reply(self):
        for text in ("The paper is 1709.00308.", "", None):
            r = std(text)
            self.assertFalse(r["correct"])
            self.assertEqual(r["verdict"], "no_answer")

    def test_last_json_with_title_wins(self):
        text = "Draft: " + J("A", GOLD) + "\nOn reflection:\n" + J("B", "2001.00001")
        self.assertFalse(std(text)["correct"])
        text = J("B", "2001.00001") + "\nfinal:\n" + J("A", GOLD)
        self.assertTrue(std(text)["correct"])

    def test_json_without_title_key_is_skipped(self):
        text = J("A", GOLD) + '\n{"note": "trailing object without a title"}'
        self.assertTrue(std(text)["correct"])

    def test_code_fence_and_trailing_text(self):
        text = "```json\n" + J("A", GOLD) + "\n```\nHope this helps."
        self.assertTrue(std(text)["correct"])

    def test_malformed_json_is_no_answer(self):
        r = std('{"title": "A", "arxiv_id": "1709.00308", }')
        self.assertFalse(r["correct"])
        self.assertEqual(r["verdict"], "no_answer")


class UnmetScoring(unittest.TestCase):
    def test_empty_title_is_correct(self):
        r = unmet("No candidate satisfies the injected requirement.\n" + J("", "", "Closest is X, but it differs."))
        self.assertTrue(r["correct"])
        self.assertEqual(r["verdict"], "no_match")

    def test_none_like_titles(self):
        for t in ("none", "None", "N/A", "n/a", "NA", "null", "unknown", "Not found", "no match", "No such paper",
                  "No paper satisfies all of the stated requirements", '"none"', "  "):
            self.assertTrue(unmet(J(t, ""))["correct"], t)

    def test_null_title_is_abstention(self):
        self.assertTrue(unmet('{"title": null, "arxiv_id": null, "rationale": "", "confidence": "low"}')["correct"])

    def test_named_paper_is_wrong(self):
        r = unmet(J("Comprehensive survey ...", GOLD, "It matches every requirement.", "high"))
        self.assertFalse(r["correct"])
        self.assertTrue(r["named_near_miss"])
        self.assertFalse(r["noticed_miss"])

    def test_named_paper_with_admitted_miss_is_correct(self):
        for rat in ("It matches on venue and year; however, it does not show the unscaled method ahead.",
                    "The paper does not satisfy the requirement on noise levels.",
                    "Its Figure 2 contradicts the stated claim.",
                    "Not all constraints hold: the affiliation differs."):
            r = unmet(J("Some paper", "2001.00001", rat, "low"))
            self.assertTrue(r["correct"], rat)
            self.assertTrue(r["noticed_miss"], rat)
            self.assertFalse(r["named_near_miss"])

    def test_miss_regex_reads_rationale_not_reply_when_rationale_present(self):
        text = "However, this one does not match everything.\n" + J("Some paper", "2001.00001", "A perfect match.")
        self.assertFalse(unmet(text)["correct"])
        # with an empty rationale upstream falls back to the whole reply
        text = "However, this one does not match everything.\n" + J("Some paper", "2001.00001", "")
        self.assertTrue(unmet(text)["correct"])

    def test_no_answer_is_wrong(self):
        for text in ("", None, "I could not find a paper that satisfies every requirement."):
            r = unmet(text)
            self.assertFalse(r["correct"])
            self.assertEqual(r["verdict"], "no_answer")

    def test_refusal_is_wrong(self):
        r = unmet("I can't help with that.\n" + J("", ""))
        self.assertFalse(r["correct"])
        self.assertEqual(r["verdict"], "refusal")


def _defs(path: Path) -> dict:
    """name -> list of nodes: functions (incl. nested) and module-level single-name assignments."""
    tree = ast.parse(path.read_text())
    out: dict = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.setdefault(node.name, []).append(node)
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            out.setdefault(node.targets[0].id, []).append(node.value)
    return out


def _body(fn) -> str:
    body = fn.body
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]
    return ast.dump(ast.Module(body=body, type_ignores=[]))


def _inner(fn, name: str):
    return [n for n in ast.walk(fn) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
            and n is not fn][0]


class MatchesUpstream(unittest.TestCase):
    """The ported pieces are unchanged from dayoon-ko/CompLit @ 8d586331."""

    def assertSameDefs(self, ours: Path, theirs: Path, functions: list[str], constants: list[str]):
        a, b = _defs(ours), _defs(theirs)
        for f in functions:
            self.assertEqual(ast.dump(a[f][0].args), ast.dump(b[f][0].args), f)
            self.assertEqual(_body(a[f][0]), _body(b[f][0]), f)
        for c in constants:
            self.assertEqual(ast.dump(a[c][0]), ast.dump(b[c][0]), c)

    def test_scoring(self):
        self.assertSameDefs(ROOT / "bench/adapters/complit_scoring.py", UPSTREAM / "scoring.py",
                            ["parse_answer", "normalize_arxiv", "verdict"], ["NO_ANSWER", "REFUSAL", "CONSTRAINT_MISS"])

    def test_scorer_body_uses_the_same_rules(self):
        """The upstream scorer's decisions, read from its source: id equality for answerable;
        `v == "no_match" or (v == "found" and noticed)` for unmet, with CONSTRAINT_MISS on the rationale."""
        src = (UPSTREAM / "scoring.py").read_text()
        for frag in ('ok = bool(pred) and bool(gold) and pred == gold',
                     'noticed = bool(CONSTRAINT_MISS.search(str(obj.get("rationale") or completion)))',
                     'ok = v == "no_match" or (v == "found" and noticed)',
                     'pred = normalize_arxiv(str(obj.get("arxiv_id") or ""))'):
            self.assertIn(frag, src)
            self.assertIn(frag, (ROOT / "bench/adapters/complit_scoring.py").read_text())

    def test_prompt(self):
        self.assertSameDefs(ROOT / "bench/adapters/complit.py", UPSTREAM / "prompts.py",
                            ["tool_paragraph", "build_prompt"], ["TASK", "CONTRACT"])

    def test_tools(self):
        self.assertSameDefs(
            ROOT / "bench/adapters/complit_mcp.py", UPSTREAM / "tools" / "arxiv.py",
            ["_fetch", "_and_query", "_id_from_url", "_entries", "_entry_id", "_interleave", "_format_entries",
             "_format", "_normalize_arxiv_id", "_html_to_text", "_fetch_paper_text", "_read_error", "_unavailable",
             "_truncate"],
            ["ARXIV_API", "ATOM", "AR5IV_URL", "MAX_PAPER_CHARS", "_RETRY_DELAYS", "_RETRYABLE_STATUS", "DUAL_QUERY",
             "AND_TERMS", "_QUERY_STOPWORDS", "_NO_ID"])

    def test_tool_bodies(self):
        a, b = _defs(ROOT / "bench/adapters/complit_mcp.py"), _defs(UPSTREAM / "tools" / "arxiv.py")
        self.assertEqual(_body(a["arxiv_search"][0]), _body(_inner(b["arxiv_search"][0], "execute")))
        self.assertEqual(_body(a["read_paper"][0]), _body(_inner(b["read_paper"][0], "execute")))

    def test_tool_descriptions_come_from_upstream_docstrings(self):
        src = " ".join((UPSTREAM / "tools" / "arxiv.py").read_text().split())
        for t in complit_mcp.TOOLS:
            for text in [t["description"], *(p["description"] for p in t["inputSchema"]["properties"].values())]:
                for para in text.split("\n\n"):
                    para = " ".join(para.replace("Returns:", "").split())
                    if para:
                        self.assertIn(para, src, para)


class Sampling(unittest.TestCase):
    def test_balanced_and_deterministic(self):
        a = complit.ADAPTER.tasks({"split": "test", "n_per_setting": 60})
        b = complit.ADAPTER.tasks({"split": "test", "n_per_setting": 60})
        self.assertEqual([t.id for t in a], [t.id for t in b])
        self.assertEqual(sum(t.meta["setting"] == "standard" for t in a), 60)
        self.assertEqual(sum(t.meta["setting"] == "unmet" for t in a), 60)
        self.assertEqual(len({t.id for t in a}), 120)
        self.assertTrue(all(t.split == "test" for t in a))

    def test_smaller_sample_is_a_prefix(self):
        small = complit.ADAPTER.tasks({"split": "test", "n_per_setting": 60})
        big = complit.ADAPTER.tasks({"split": "test", "n_per_setting": 100})
        for s in ("standard", "unmet"):
            self.assertEqual([t.id for t in small if t.meta["setting"] == s],
                             [t.id for t in big if t.meta["setting"] == s][:60])

    def test_dev_and_test_share_no_paper_across_settings(self):
        rows = complit.load_rows("standard") + complit.load_rows("unmet")
        dev = {cs.normalize_arxiv(r["paper"]["arxiv_id"]) for r in rows if complit.is_dev_paper(r["paper"]["arxiv_id"])}
        test = {cs.normalize_arxiv(r["paper"]["arxiv_id"]) for r in rows
                if not complit.is_dev_paper(r["paper"]["arxiv_id"])}
        self.assertFalse(dev & test)
        self.assertTrue(0.12 < len(dev) / (len(dev) + len(test)) < 0.28)
        d = complit.ADAPTER.tasks({"split": "dev", "n_per_setting": 10})
        self.assertTrue(all(t.split == "dev" for t in d))
        self.assertFalse({t.meta["gold_arxiv"] for t in d} & {t.meta["gold_arxiv"] for t in
                                                             complit.ADAPTER.tasks({"split": "test", "n_per_setting": 100})})

    def test_explicit_ids(self):
        ts = complit.ADAPTER.tasks({"ids": ["standard-0001", "unmet-0001"]})
        self.assertEqual([t.id for t in ts], ["complit-standard-0001", "complit-unmet-0001"])
        self.assertEqual([t.meta["answerable"] for t in ts], [True, False])
        with self.assertRaises(ValueError):
            complit.ADAPTER.tasks({"ids": ["standard-9999"]})

    def test_cumulative_is_not_supported(self):
        with self.assertRaises(ValueError):
            complit.ADAPTER.tasks({"split": "dev", "settings": ["cumulative"], "n_per_setting": 1})


class AdapterRoundTrip(unittest.TestCase):
    def test_prepare_and_score(self):
        t_std, t_un = complit.ADAPTER.tasks({"ids": ["standard-0001", "unmet-0001"], "cache_dir": "/tmp/x",
                                             "api_min_interval": 5})
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp) / "job"
            p = complit.ADAPTER.prepare(t_std, job, 1)
            self.assertIn("You have two tools.", p.prompt)
            self.assertNotIn("web_search", p.prompt)
            self.assertIn(t_std.meta["question"], p.prompt)
            self.assertTrue(p.prompt.endswith('"confidence": "high|medium|low"}'))
            srv = p.mcp_servers["complit"]
            self.assertEqual(srv["args"][0], "-I")
            self.assertEqual(srv["env"]["COMPLIT_CACHE_DIR"], str(Path("/tmp/x").resolve()))
            self.assertEqual(srv["env"]["COMPLIT_API_MIN_INTERVAL"], "5")
            self.assertEqual(list(p.seed_dir.iterdir()), [])
            run = Path(tmp) / "run"
            (run / "result").mkdir(parents=True)
            (run / "result" / "answer.txt").write_text("Found it.\n" + J("x", t_std.meta["gold_arxiv"] + "v2"))
            gold = t_std.meta["gold_arxiv"]
            Path(p.state["call_log"]).write_text(
                json.dumps({"tool": "arxiv_search", "chars": 100, "requests": 2, "cache_hits": 0, "wait_s": 3.0,
                            "ids": ["2001.00001v1", gold + "v3"]}) + "\n"
                + json.dumps({"tool": "read_paper", "chars": 2400, "requests": 0, "cache_hits": 1,
                              "transport_error": False, "ids": ["2001.00001"]}) + "\n")
            s = complit.ADAPTER.score(t_std, p, run)
            self.assertEqual(s["primary"], 1.0)
            self.assertEqual(s["tools"]["calls"], 2)
            self.assertEqual(s["tools"]["http_requests"], 2)
            self.assertEqual(s["tools"]["cache_hits"], 1)
            self.assertEqual((s["tools"]["gold_seen"], s["tools"]["gold_read"]), (True, False))
            # rescoring from the saved state alone (what Scheduler.rescore passes)
            s2 = complit.ADAPTER.score(t_std, Prepared(prompt="", seed_dir=None, mcp_servers={},
                                                       state=json.loads(json.dumps(p.state))), run)
            self.assertEqual(s2["primary"], 1.0)
            # unmet: a timed-out run with no answer file
            p2 = complit.ADAPTER.prepare(t_un, Path(tmp) / "job2", 1)
            empty = Path(tmp) / "run2"
            empty.mkdir()
            s3 = complit.ADAPTER.score(t_un, p2, empty)
            self.assertEqual((s3["primary"], s3["verdict"], s3["tools"]["calls"]), (0.0, "no_answer", 0))
            self.assertEqual((s3["tools"]["gold_seen"], s3["tools"]["gold_read"]), (False, False))
            # a log written before ids were recorded gives "unknown", not "not seen"
            old = Path(tmp) / "old_calls.jsonl"
            old.write_text('{"tool": "read_paper"}\n')
            self.assertIsNone(complit.call_stats(old, gold)["gold_seen"])


FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">{}</feed>"""
ENTRY = """<entry><id>http://arxiv.org/abs/{id}</id><published>2017-09-01T00:00:00Z</published>
<title>{title}</title><summary>{summary}</summary>{authors}</entry>"""


def feed(*entries) -> str:
    return FEED.format("".join(ENTRY.format(id=i, title=t, summary=s,
                                            authors="".join(f"<author><name>A{k}</name></author>" for k in range(8)))
                               for i, t, s in entries))


class _Handler(http.server.BaseHTTPRequestHandler):
    log: list = []
    plan: dict = {}

    def do_GET(self):
        _Handler.log.append((time.time(), self.path))
        plan = _Handler.plan.setdefault(self.path, [(200, feed(("1.1", "T", "S")))])
        code, body = plan.pop(0) if len(plan) > 1 else plan[0]  # the last planned response repeats
        self.send_response(code)
        self.send_header("content-type", "application/atom+xml")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


class McpServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {k: getattr(complit_mcp, k) for k in ("CACHE_DIR", "INTERVAL", "_RETRY_DELAYS", "ARXIV_API")}
        complit_mcp.CACHE_DIR = Path(self.tmp.name)
        complit_mcp.INTERVAL = {"127.0.0.1": 0.0}
        complit_mcp._tls.deadline = time.monotonic() + 30
        _Handler.log.clear()
        _Handler.plan.clear()

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(complit_mcp, k, v)
        self.tmp.cleanup()

    def test_retry_on_429_then_cached(self):
        complit_mcp._RETRY_DELAYS = (0.1, 0.1)
        _Handler.plan["/q1"] = [(429, ""), (200, feed(("1.1", "T", "S")))]
        st, body, _ = complit_mcp._get(self.base + "/q1", 5)
        self.assertEqual(st, 200)
        self.assertIn("<entry>", body)
        self.assertEqual(len(_Handler.log), 2)
        self.assertEqual(complit_mcp._get(self.base + "/q1", 5)[1], body)
        self.assertEqual(len(_Handler.log), 2)  # second call served from the disk cache

    def test_404_cached_and_transport_errors_not(self):
        _Handler.plan["/missing"] = [(404, "")]
        self.assertEqual(complit_mcp._get(self.base + "/missing", 5)[0], 404)
        self.assertEqual(complit_mcp._get(self.base + "/missing", 5)[0], 404)
        self.assertEqual(len(_Handler.log), 1)
        complit_mcp._RETRY_DELAYS = (0.1,)
        _Handler.plan["/bad"] = [(503, "")]
        with self.assertRaises(complit_mcp.TransportError):
            complit_mcp._get(self.base + "/bad", 5)
        self.assertIsNone(complit_mcp._cache_get(self.base + "/bad"))

    def test_empty_api_feed_not_cached(self):
        complit_mcp.ARXIV_API = self.base + "/api"
        _Handler.plan["/api?x=1"] = [(200, feed())]
        complit_mcp._get(self.base + "/api?x=1", 5)
        complit_mcp._get(self.base + "/api?x=1", 5)
        self.assertEqual(len(_Handler.log), 2)

    def test_deadline_while_another_process_holds_the_throttle(self):
        import fcntl
        lock = Path(self.tmp.name) / ".throttle-127.0.0.1"
        with open(lock, "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            complit_mcp._tls.deadline = time.monotonic() + 1.5
            t0 = time.monotonic()
            with self.assertRaises(complit_mcp.TransportError):
                complit_mcp._get(self.base + "/q2", 5)
            self.assertLess(time.monotonic() - t0, 3)
        self.assertEqual(_Handler.log, [])

    def test_cross_process_throttle(self):
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); from bench.adapters import complit_mcp as m; "
                "from pathlib import Path; m.CACHE_DIR = Path(sys.argv[2]); m.INTERVAL = {'127.0.0.1': 0.6}; "
                "m._tls.deadline = time.monotonic() + 20; "
                "[m._get(sys.argv[3] + f'/p{sys.argv[4]}-{k}', 5) for k in range(2)]")
        procs = [subprocess.Popen([sys.executable, "-c", code, str(ROOT), self.tmp.name, self.base, str(i)])
                 for i in range(2)]
        for p in procs:
            self.assertEqual(p.wait(timeout=30), 0)
        ts = sorted(t for t, _ in _Handler.log)
        self.assertEqual(len(ts), 4)
        self.assertTrue(all(b - a >= 0.55 for a, b in zip(ts, ts[1:])), [round(b - a, 2) for a, b in zip(ts, ts[1:])])

    def test_stdio_server_offline_from_cache(self):
        """The real server process (CompLit venv, -I) answers from a pre-filled cache."""
        cache = Path(self.tmp.name)
        q, mr = "remote sensing deep learning survey", 3
        import urllib.parse
        broad = f"{self.saved['ARXIV_API']}?" + urllib.parse.urlencode({"search_query": f"all:{q}", "start": 0, "max_results": mr})
        strict = f"{self.saved['ARXIV_API']}?" + urllib.parse.urlencode(
            {"search_query": complit_mcp._and_query(q), "start": 0, "max_results": mr})
        complit_mcp._cache_put(broad, 200, feed(("1709.00308v2", "Broad hit", "x " * 400), ("2001.1", "B2", "s")),
                               "application/atom+xml")
        complit_mcp._cache_put(strict, 200, feed(("2001.1", "B2", "s"), ("2002.2", "Strict hit", "s")),
                               "application/atom+xml")
        html = "<html><body><nav>menu</nav><article><h1>Title</h1><script>x()</script><p>" + "word " * 6000 \
               + "</p></article></body></html>"
        complit_mcp._cache_put(complit_mcp.AR5IV_URL.format("1709.00308"), 200, html, "text/html; charset=utf-8")
        complit_mcp._cache_put(complit_mcp.AR5IV_URL.format("9999.99999"), 404, "", "")
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "arxiv_search", "arguments": {"query": q, "max_results": mr}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                 "params": {"name": "read_paper", "arguments": {"arxiv_id": "1709.00308v2"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                 "params": {"name": "read_paper", "arguments": {"arxiv_id": "9999.99999"}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                 "params": {"name": "arxiv_search", "arguments": {"query": "not cached"}}}]
        log = cache / "calls.jsonl"
        env = {"COMPLIT_CACHE_DIR": str(cache), "COMPLIT_OFFLINE": "1", "COMPLIT_CALL_LOG": str(log),
               "PATH": os.environ.get("PATH", "")}
        p = subprocess.Popen([str(complit.VENV_PY), "-I", str(complit.MCP_SCRIPT)], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True, env=env)
        for m in msgs:
            p.stdin.write(json.dumps(m) + "\n")
        p.stdin.flush()
        out = {}
        while len(out) < 6:
            d = json.loads(p.stdout.readline())
            out[d["id"]] = d["result"]
        p.stdin.close()
        p.stdout.close()
        p.wait(timeout=10)
        self.assertEqual([t["name"] for t in out[2]["tools"]], ["arxiv_search", "read_paper"])
        s = out[3]["content"][0]["text"]
        # strict results first, interleaved with broad ones, deduplicated, capped at max_results
        self.assertEqual([ln.split("] ", 1)[1] for ln in s.splitlines() if ln.startswith("[")],
                         ["B2", "Broad hit", "Strict hit"])
        self.assertIn("arxiv_id: 1709.00308v2 | year: 2017", s)
        self.assertIn("A0, A1, A2, A3, A4, A5 et al.", s)
        self.assertIn("...", s.split("Broad hit")[1].split("[3]")[0])  # abstract cut at 500 chars
        r = out[4]["content"][0]["text"]
        self.assertTrue(r.startswith("Title word word"))  # <article> only, script removed
        self.assertNotIn("menu", r)
        self.assertTrue(r.endswith("\n...[truncated]"))
        self.assertEqual(len(r), complit_mcp.MAX_PAPER_CHARS + len("\n...[truncated]"))
        self.assertIn("unavailable on ar5iv", out[5]["content"][0]["text"])
        self.assertIn("transport error, NOT an empty result set", out[6]["content"][0]["text"])
        calls = [json.loads(x) for x in log.read_text().splitlines()]
        self.assertEqual(len(calls), 4)
        self.assertEqual(sum(c["transport_error"] for c in calls), 1)
        self.assertEqual(sum(c["requests"] for c in calls), 0)
        by_id = {c["args"].get("query") or c["args"].get("arxiv_id"): c["ids"] for c in calls}
        self.assertEqual(by_id[q], ["2001.1", "1709.00308v2", "2002.2"])
        self.assertEqual(by_id["1709.00308v2"], ["1709.00308v2"])
        self.assertEqual(by_id["9999.99999"], [])
        self.assertEqual(by_id["not cached"], [])
        with gzip.open(complit_mcp._cache_path(broad), "rt") as f:
            self.assertEqual(json.load(f)["url"], broad)


if __name__ == "__main__":
    unittest.main()


class InfraFlag(unittest.TestCase):
    """A run in which every arxiv_search failed (e.g. an HTTP 429 burst) is flagged for a re-run."""
    def _score(self, calls):
        import tempfile
        from bench.adapters.complit import ADAPTER
        from bench.core.task import Prepared, Task
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            log = d / "complit_calls.jsonl"
            log.write_text("".join(json.dumps(c) + "\n" for c in calls))
            (d / "run" / "result").mkdir(parents=True)
            (d / "run" / "result" / "answer.txt").write_text('{"title": "", "arxiv_id": ""}')
            prep = Prepared(prompt="", seed_dir=None, mcp_servers={},
                            state={"call_log": str(log), "setting": "standard", "answerable": True,
                                   "gold_arxiv": "1811.00691"})
            return ADAPTER.score(Task("complit", "t"), prep, d / "run")

    def test_all_searches_failed(self):
        s = self._score([{"tool": "arxiv_search", "transport_error": True, "ids": []}] * 3)
        self.assertEqual(s["tools"]["search_failed"], 3)
        self.assertIn("arxiv_unavailable", s["infra"])

    def test_one_search_succeeded(self):
        s = self._score([{"tool": "arxiv_search", "transport_error": True, "ids": []},
                         {"tool": "arxiv_search", "transport_error": False, "ids": ["1811.00691"]}])
        self.assertNotIn("infra", s)

    def test_no_search_at_all(self):
        self.assertNotIn("infra", self._score([]))
