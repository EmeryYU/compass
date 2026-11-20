"""codex+scroll's MCP server (bench/baselines/scroll_mcp.py), driven over stdio as Codex would.

The task server is bench/smoke/mock_directory_mcp.py. The kernel runs under sandbox-exec, so these
tests need macOS. No network, no model calls.
"""
import ast
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
SRC = PROJECT / "third_party" / "scroll_repo" / "src" / "qwenpaw"
VENV_PY = PROJECT / "third_party" / "baselines_venv" / "bin" / "python"
PY = str(VENV_PY) if VENV_PY.exists() else sys.executable
HAVE_SANDBOX = sys.platform == "darwin" and shutil.which("sandbox-exec") is not None
SESSION, AGENT = "sess-1", "default"


def release_literal(relpath, name):
    """A string constant read straight from the release file (not through the server module)."""
    tree = ast.parse((SRC / relpath).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise KeyError(name)


def populate_history(db_path):
    """Three Msgs written as the model proxy writes them: release serialize + HistoryStore."""
    from bench.baselines import scroll_shim
    scroll_shim.add_to_path()
    from agentscope.message import Msg, TextBlock, ToolCallBlock, ToolResultBlock
    from qwenpaw.agents.context.scroll.history import HistoryStore
    from qwenpaw.agents.context.scroll.serialize import msg_to_entries

    store = HistoryStore(db_path)
    msgs = [
        Msg(name="user", role="user", id="u1", content="Who runs Brightfield Labs?",
            created_at="2026-11-19T10:00:00+00:00"),
        Msg(name="assistant", role="assistant", id="r1", created_at="2026-11-19T10:00:05+00:00", content=[
            TextBlock(text="Searching the directory."),
            ToolCallBlock(id="call_1", name="repl_exec", input={"code": "paw.tools.mcp.directory.get_profile()"}),
            ToolResultBlock(id="call_1", name="repl_exec", state="success",
                            output=[TextBlock(text="profile: Zanzibar Quokka is chief executive")])]),
        Msg(name="assistant", role="assistant", id="r2", created_at="2026-11-19T10:00:09+00:00",
            content=[TextBlock(text="Zanzibar Quokka runs it.\n⟦ ceo lookup | done: Quokka ⟧")]),
    ]
    for msg in msgs:
        for entry in msg_to_entries(msg):
            store.append(session_id=SESSION, entry=entry, agent_id=AGENT,
                         dedup_key=entry.tool_call_id if entry.kind == "tool_result" else msg.id)
    return store  # kept open, as the proxy keeps it while Codex runs


class Server:
    def __init__(self, cfg_path, cwd):
        env = {k: os.environ[k] for k in ("HOME", "PATH", "USER", "LANG", "TMPDIR") if k in os.environ}
        env["PYTHONPATH"] = str(PROJECT)
        self.proc = subprocess.Popen([PY, "-m", "bench.baselines.scroll_mcp", "--config", str(cfg_path)],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     cwd=cwd, env=env)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.next_id = 0

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(json.loads(line))
        self.lines.put(None)

    def rpc(self, method, params=None, timeout=90):
        self.next_id += 1
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": self.next_id, "method": method,
                                           "params": params or {}}) + "\n").encode())
        self.proc.stdin.flush()
        while True:
            msg = self.lines.get(timeout=timeout)
            if msg is None:
                raise RuntimeError("server exited")
            if msg.get("id") == self.next_id:
                return msg

    def call(self, name, **arguments):
        res = self.rpc("tools/call", {"name": name, "arguments": arguments})["result"]
        return res["content"][0]["text"], res["isError"]

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()


@unittest.skipUnless(HAVE_SANDBOX and SRC.is_dir(), "needs macOS sandbox-exec and third_party/scroll_repo")
class ScrollMcpServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="scroll-mcp-test-"))
        cls.ws, cls.state = cls.root / "ws", cls.root / "state"
        cls.ws.mkdir()
        cls.state.mkdir()
        cls.store = populate_history(cls.state / "history.db")
        cfg = {"servers": {"directory": {"command": PY, "args": ["-I", str(PROJECT / "bench/smoke/mock_directory_mcp.py")],
                                         "env": {"SMOKE_TOOL_LOG": str(cls.root / "directory_calls.jsonl")}}},
               "workspace": str(cls.ws), "state_dir": str(cls.state), "history_db": str(cls.state / "history.db"),
               "session_id": SESSION, "agent_id": AGENT}
        (cls.root / "scroll_mcp.json").write_text(json.dumps(cfg))
        cls.server = Server(cls.root / "scroll_mcp.json", cls.ws)
        cls.init = cls.server.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                 "clientInfo": {"name": "test", "version": "0"}})

    @classmethod
    def tearDownClass(cls):
        cls.server.close()
        cls.store.close()
        shutil.rmtree(cls.root, ignore_errors=True)

    def repl(self, code, **kw):
        return self.server.call("repl_exec", code=code, **kw)

    def nested_log(self):
        path = self.state / "nested_calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_initialize(self):
        self.assertIn("result", self.init, self.init)
        self.assertEqual(self.init["result"]["serverInfo"]["name"], "scroll")

    def test_tools_list_is_exactly_the_two_release_tools(self):
        tools = self.server.rpc("tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["repl_exec", "recall_history_python"])
        by_name = {t["name"]: t for t in tools}
        self.assertEqual(by_name["repl_exec"]["description"], release_literal("repl/tool_def.py", "REPL_DESCRIPTION"))
        self.assertEqual(by_name["recall_history_python"]["description"],
                         release_literal("agents/context/scroll/repl.py", "_DOC"))
        self.assertEqual(by_name["repl_exec"]["inputSchema"]["required"], ["code"])
        self.assertEqual(set(by_name["repl_exec"]["inputSchema"]["properties"]), {"code", "display", "reset"})
        self.assertEqual(by_name["recall_history_python"]["inputSchema"],
                         {"type": "object", "properties": {"source": {"type": "string"}}, "required": ["source"]})

    def test_nested_tools_and_variables_persist(self):
        text, err = self.repl("tools = paw.list_tools()\nprint(sorted(t['path'] for t in tools))\n"
                              "found = paw.tools.mcp.directory.search_companies(query='solar')\n"
                              "len(found['results'])")
        self.assertFalse(err, text)
        self.assertIn("['mcp.directory.get_profile', 'mcp.directory.get_registry_dump', "
                      "'mcp.directory.search_companies', 'recall_history']", text)
        self.assertIn("vars: +tools(list,4) +found(dict,3)", text)
        self.assertIn("tool_trace: mcp.directory.search_companies[ok]", text)
        names = json.loads(self.repl("print(json.dumps({t['path']: t['name'] for t in tools}))")[0])
        self.assertEqual(names["mcp.directory.search_companies"], "directory__search_companies")
        text2, err2 = self.repl("found['total'] == len(found['results'])")
        self.assertFalse(err2, text2)
        self.assertEqual(text2, "True")
        log = [r for r in self.nested_log() if r["path"] == "mcp.directory.search_companies"]
        self.assertTrue(log and log[0]["ok"] and log[0]["tool"] == "repl_exec" and log[0]["chars"] > 0, log)
        self.assertIn('"query": "solar"', log[0]["args"])
        self.assertTrue({"ts", "duration_ms", "exec_id"} <= set(log[0]))

    def test_nested_tool_error_is_paw_tool_error(self):
        text, err = self.repl("try:\n    paw.tools.mcp.directory.get_profile(company='No Such Co')\n"
                              "except Exception as e:\n    print(type(e).__name__, e)")
        self.assertFalse(err, text)
        self.assertIn("PawToolError failed: mcp.directory.get_profile: error: no company named 'No Such Co'", text)
        self.assertTrue(any(r["path"] == "mcp.directory.get_profile" and not r["ok"] and r["error_kind"] == "failed"
                            for r in self.nested_log()))

    def test_display_modes(self):
        text, err = self.repl("biglist = list(range(400))\nbiglist")
        self.assertFalse(err)
        self.assertTrue(text.startswith("[summary list len=400 ~"), text)
        text, err = self.repl("biglist", display="full")
        self.assertTrue(text.startswith("[0, 1, 2") and "399]" in text, text)
        self.assertEqual(self.repl("1 + 1", display="none"), ("ok", False))
        text, err = self.repl("1", display="FULL")
        self.assertTrue(err)
        self.assertIn('"kind":"validation_error","code":"invalid_display"', text)

    def test_cell_error(self):
        text, err = self.repl("1/0")
        self.assertTrue(err)
        self.assertTrue(text.startswith('[repl error] {"kind":"runtime_error","code":"ZeroDivisionError"'), text)
        self.assertIn('File "<cell>", line 1', text)

    def test_reset_restores_snapshot(self):
        self.assertFalse(self.repl("kept_value = 41")[1])
        text, err = self.repl("kept_value + 1", reset=True)
        self.assertEqual((text, err), ("42", False))

    def test_sandbox_blocks_writes_outside_allowed_dirs(self):
        probe = PROJECT / ".scroll_mcp_sandbox_probe"
        try:
            text, err = self.repl(f"pathlib.Path({str(probe)!r}).write_text('x')")
            self.assertTrue(err, text)
            self.assertIn("PermissionError", text)
            self.assertFalse(probe.exists())
        finally:
            if probe.exists():
                probe.unlink()
        self.assertFalse(self.repl("workspace_path('note.txt').write_text('hi')", display="none")[1])
        self.assertEqual((self.ws / "note.txt").read_text(), "hi")

    def test_recall_history_python(self):
        text, err = self.server.call("recall_history_python", source=(
            "print(type(ms).__name__)\n"
            "rows = ms.expand(1, 4)\n"
            "print([(r['seq'], r['kind']) for r in rows])\n"
            "hits = ms.search('Quokka')\n"
            "print(sorted((h['turn_start_seq'], h['turn_end_seq'], h['matched_seqs']) for h in hits))"))
        self.assertFalse(err, text)
        lines = text.splitlines()
        self.assertEqual(lines[0], "stdout:")
        self.assertEqual(lines[1], "RoundMemorySpace")
        self.assertEqual(lines[2], "[(1, 'context_msg'), (2, 'model_turn'), (3, 'tool_result'), (4, 'model_turn')]")
        # Each hit expands to its own round; nothing after the user request is excluded.
        self.assertEqual(lines[3], "[(2, 3, [3]), (4, 4, [4])]")
        # `ms` now lives in the shared kernel.
        self.assertEqual(self.repl("type(ms).__name__"), ("'RoundMemorySpace'", False))
        text, err = self.server.call("recall_history_python", source="ms.session_id")
        self.assertEqual((text, err), ("stdout:\n'sess-1'", False))

    def test_paw_tools_blocked_in_recall_cells(self):
        text, err = self.server.call("recall_history_python",
                                     source="paw.tools.mcp.directory.search_companies(query='x')")
        self.assertTrue(err)
        self.assertTrue(text.startswith("RECALL FAILED — the history was NOT read."), text)
        self.assertIn("paw.tools.mcp.directory.search_companies is not available inside recall_history_python "
                      "cells; query via ms directly, or use repl_exec for governed tool calls", text)
        blocked = [r for r in self.nested_log() if r["tool"] == "recall_history_python"]
        self.assertTrue(blocked and not blocked[-1]["ok"], blocked)

    def test_recall_history_forwarded_with_loop_guard(self):
        text, err = self.repl("page = paw.tools.recall_history(op='expand', lo=1, hi=2)\nprint(page.splitlines()[0])\n"
                              "try:\n    paw.tools.recall_history(op='expand', lo=1, hi=2)\n"
                              "except Exception as e:\n    print(str(e)[:60])")
        self.assertFalse(err, text)
        self.assertIn("2 row(s) for expand [1, 2]; recall page:", text)
        self.assertIn("failed: recall_history: RECALL LOOP BLOCKED", text)
        # A new repl_exec call is a new turn for the loop guard.
        text, err = self.repl("paw.tools.recall_history(op='expand', lo=1, hi=2).splitlines()[0]")
        self.assertEqual((text, err), ("'2 row(s) for expand [1, 2]; recall page:'\n"
                                       "tool_trace: recall_history[ok]", False))
        text, err = self.repl("print(paw.tools.recall_history(op='search', query='Quokka'))")
        self.assertIn("turn_seq=2–3", text)
        self.assertIn("turn_seq=4–4", text)
        self.assertTrue(any(r["path"] == "recall_history" and r["ok"] for r in self.nested_log()))


@unittest.skipUnless(SRC.is_dir(), "needs third_party/scroll_repo")
class RoundMemorySpaceTest(unittest.TestCase):
    """The subclass against the release MemorySpace on the same history (in process)."""

    def test_round_turns_and_no_active_floor(self):
        from bench.baselines.scroll_memoryspace import RoundMemorySpace
        from qwenpaw.agents.context.scroll.memoryspace import MemorySpace

        with tempfile.TemporaryDirectory() as d:
            store = populate_history(Path(d) / "history.db")
            kw = {"history_db_path": str(Path(d) / "history.db"), "session_id": SESSION, "agent_id": AGENT}
            release, ours = MemorySpace(**kw), RoundMemorySpace(**kw)
            try:
                self.assertEqual(release.search("Quokka"), [])  # the whole task is the release's active turn
                hits = ours.search("Quokka")
                self.assertEqual(sorted((h["turn_start_seq"], h["turn_end_seq"]) for h in hits), [(2, 3), (4, 4)])
                self.assertEqual(len(ours.expand(1, 4)), 4)
            finally:
                release.close()
                ours.close()
                store.close()


if __name__ == "__main__":
    unittest.main()
