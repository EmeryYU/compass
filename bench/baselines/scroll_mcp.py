"""Scroll's CodeAct tools as one stdio MCP server for Codex 0.159 (the `scroll` server of codex+scroll).

Scroll (Lin et al. 2026) in its default CodeAct "repl-only" routing gives the model exactly two tools,
`repl_exec` and `recall_history_python`; every other tool is reached from inside a cell as
`paw.tools.<path>(...)`. This server reproduces that on Codex. It runs the release's own code
(third_party/scroll_repo @ 3db60c5, imported unmodified through scroll_shim):

- `repl_exec` is the release closure `repl/tool_def.make_repl_exec_tool(governor)`: display
  validation, the kernel manager calls, `reset=True`, `render_observation` and `_budget_note`.
- The kernel is the release's `python -m qwenpaw.repl.exec_server`, driven by the release
  `repl/kernel_manager.KernelManager` (init, exec, nested tool_call/tool_result, exec_result, the
  120 s budget, soft interrupt + 5 s grace, detached background cell and `kernel_busy`, snapshot
  restore on every (re)start, idle reap). Only its launcher is replaced (`PortKernelManager`), see
  "Sandbox" below.
- Nested calls go through the release `repl/governance_bridge.GovernanceBridge` (spec building with
  `sanitize_name`, `mcp.<server>.<tool>` paths, EXCLUDED_TOOLS, the collision error,
  `_convert_content`, the `kind|detail` error envelope) over `ForwardingToolkit`, a stand-in for the
  AgentScope Toolkit QwenPaw forwards in repl-only routing (runtime/builder.py:514-525). It holds:
  * each task MCP tool as the release `drivers/adapters/agentscope_tool.DriverCapabilityTool` built
    by the release `drivers/handlers/mcp._mcp_tool_to_capability` (toolkit name
    `<server>__<tool>`), whose results pass through the release `_tool_chunk_from_driver_result`
    (text blocks, base64 media, structuredContent appended as one more text block). This server is
    the MCP client of every task server (initialize, notifications/initialized, tools/list,
    tools/call), as Codex would have been;
  * `recall_history`, the release `agents/context/scroll/recall_tool.make_recall_history` (50,000 B
    pages, a RecallLoopGuard that starts a new turn at every `repl_exec` call).
  QwenPaw's forwarding toolkit also holds its builtin tools and `recall_history_python`; neither is
  forwarded (Codex runs no QwenPaw builtins, and `recall_history_python` called from a cell would
  block on the kernel lock its own cell holds until that cell times out).
- `recall_history_python` is the release closure `agents/context/scroll/repl.make_recall_history_python`
  on its kernel path: the cell runs in the same kernel, `paw.tools` is blocked by the release
  `_BlockedBridge`, 300 s budget, `_format_kernel_observation`, `truncate_text_output`.
- Turn semantics (the ADAPT paper's adaptation): every model round is a finished turn. Both recall
  tools use `scroll_memoryspace.RoundMemorySpace`; the two release closures are pointed at it by
  replacing one closure cell each (`_open_ms` in recall_tool.py:811-821, and in the recall cell
  preamble of repl.py:151-171 the one import line, the rest of the preamble text unchanged).

Sandbox. The release has no unsandboxed kernel; its Seatbelt mode runs the kernel under
`sandbox-exec` with a strict deny-default profile tied to a QwenPaw install. Here the kernel runs
under `sandbox-exec -p PROFILE` with a simpler profile: everything is allowed except file writes,
which are allowed only under the workspace, state_dir, history.db's directory (SQLite must be able
to create the WAL -shm file to read the database), /private/tmp, /private/var/folders and /dev
(`seatbelt_profile`). The kernel's environment is the release's own (`_repl_sandbox_config`: PATH
empty, TMPDIR under the workspace, QWENPAW_REPL_WORKSPACE, ...) plus PYTHONPATH = shim root +
project root. Without sandbox-exec the server exits with an error.

Launch (Codex config): command = the baselines venv python,
args = ["-m", "bench.baselines.scroll_mcp", "--config", <json>], PYTHONPATH = project root. The JSON:
{"servers": {name: {command, args, env?, cwd?, startup_timeout_sec?, tool_timeout_sec?}},
 "workspace": dir, "state_dir": dir, "history_db": path, "session_id": str, "agent_id": str|null}.
`initialize` is answered after every task server is up and the sandbox preflight passed, so give
this server a startup_timeout_sec at least the slowest task server's. Each nested call is logged to
<state_dir>/nested_calls.jsonl; this server's log is <state_dir>/scroll_mcp.log, task servers'
stderr <state_dir>/mcp_servers/<name>.stderr.log. The kernel writes, as in the release,
<workspace>/.qwenpaw-repl/ (snapshots, tmp, telemetry) and <workspace>/out/ (spills, media).
"""
from __future__ import annotations

import __future__ as _future
import argparse
import ast
import asyncio
import contextvars
import inspect
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import types
import typing
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable

from bench.baselines import scroll_shim

scroll_shim.add_to_path()

# The release's modules (unmodified, through the shim) and the shim's AgentScope stand-ins.
from agentscope.message import DataBlock, TextBlock, ToolResultState, _Block  # noqa: E402
from agentscope.tool import ToolChunk  # noqa: E402
from qwenpaw.agents.context.scroll import recall_tool as release_recall  # noqa: E402
from qwenpaw.agents.context.scroll import repl as release_recall_python  # noqa: E402
from qwenpaw.drivers import capabilities as release_capabilities  # noqa: E402
from qwenpaw.drivers import constants as release_driver_constants  # noqa: E402
from qwenpaw.repl import errors as release_errors  # noqa: E402
from qwenpaw.repl import kernel_manager as km  # noqa: E402
from qwenpaw.repl import tool_def  # noqa: E402
from qwenpaw.repl.governance_bridge import ToolForwardingError  # noqa: E402
from qwenpaw.sandbox import MountSpec, SandboxMode  # noqa: E402

from bench.baselines.scroll_memoryspace import RoundMemorySpace  # noqa: E402

logger = logging.getLogger("scroll_mcp")

PROJECT = scroll_shim.PROJECT
SERVER_NAME = "scroll"
PROTOCOL_VERSION = "2025-06-18"

# Release defaults that reach these tools (numbers, not prose):
RECALL_PAGE_MAX_BYTES = 50_000  # trc.pruning_recent_msg_max_bytes (config/config.py:1065), the recall page
RECALL_PYTHON_TIMEOUT_S = 300  # scroll_config.repl_timeout_s (config/config.py:1138)
PREFLIGHT_TIMEOUT_S = 15  # as kernel_manager._probe_repl_runtime

# Codex 0.159's MCP client: environment variables it passes to a stdio server besides the server's
# own `env` (rmcp-client DEFAULT_ENV_VARS on unix), and its default timeouts.
CODEX_MCP_ENV_VARS = ("HOME", "LOGNAME", "PATH", "SHELL", "USER", "__CF_USER_TEXT_ENCODING", "LANG", "LC_ALL",
                      "TERM", "TMPDIR", "TZ")
CODEX_STARTUP_TIMEOUT_S = 10.0
CODEX_TOOL_TIMEOUT_S = 60.0

# The single line of the release recall preamble (scroll/repl.py:156-158) that names the class `ms` is.
RELEASE_MS_IMPORT = "from qwenpaw.agents.context.scroll.memoryspace import (\n    MemorySpace as _MS,\n)\n"
PORT_MS_IMPORT = "from bench.baselines.scroll_memoryspace import (\n    RoundMemorySpace as _MS,\n)\n"


# --- release helpers that live in modules which do not import cleanly ----------------------------

def _node_name(node: ast.AST) -> str | None:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return node.name
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return node.target.id
    return None


def release_defs(relpath: str, names: Iterable[str], namespace: dict, *, method_of: str | None = None) -> dict:
    """Exec the exact source of top-level definitions (or one class's methods) of a release file.

    The file's other imports are not run; `namespace` supplies the names those definitions use. The
    nodes keep their line numbers, so tracebacks point into the release file.
    """
    path = scroll_shim.SRC / relpath
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    body = tree.body
    if method_of is not None:
        body = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == method_of).body
    wanted = list(names)
    nodes = [n for n in body if _node_name(n) in wanted]
    missing = set(wanted) - {_node_name(n) for n in nodes}
    if missing:
        raise RuntimeError(f"scroll_mcp: {sorted(missing)} not found in release {relpath}")
    if method_of is not None:
        for n in nodes:
            n.decorator_list = []  # @staticmethod: exec as a plain function
    code = compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec",
                   flags=_future.annotations.compiler_flag, dont_inherit=True)
    exec(code, namespace)  # noqa: S102 - the pinned release's own source
    return {n: namespace[n] for n in wanted}


class Base64Source(_Block):
    """AgentScope's base64 media source (the shim's agentscope.message has no such block)."""
    type = "base64"


_MCP_HANDLER = release_defs(
    "drivers/handlers/mcp.py",
    ["_mcp_tool_to_capability", "_TOOL_NAME_SAFE_CHARS", "_TOOL_NAME_ALLOWED", "_sanitize_tool_name",
     "_sanitize_tool_namespace", "_tool_namespace_from_display_name"],
    {"re": re, "Any": Any, "CapabilityExposure": release_capabilities.CapabilityExposure,
     "DriverCapability": release_capabilities.DriverCapability,
     "format_capability_id": release_capabilities.format_capability_id,
     "PROTOCOL_MCP": release_driver_constants.PROTOCOL_MCP,
     "CAPABILITY_KIND_TOOL": release_driver_constants.CAPABILITY_KIND_TOOL,
     "DRIVER_OPERATION_INVOKE": release_driver_constants.DRIVER_OPERATION_INVOKE})
mcp_tool_to_capability = _MCP_HANDLER["_mcp_tool_to_capability"]

_ADAPTER = release_defs(
    "drivers/adapters/agentscope_tool.py",
    ["_text_block", "_stringify", "_blocks_from_mcp_content", "_blocks_from_value",
     "_tool_chunk_from_driver_result", "DriverCapabilityTool"],
    {"json": json, "Any": Any, "logger": logging.getLogger("qwenpaw.drivers.adapters.agentscope_tool"),
     "TextBlock": TextBlock, "DataBlock": DataBlock, "Base64Source": Base64Source, "ToolChunk": ToolChunk,
     "ToolResultState": ToolResultState, "ToolBase": object,
     "DriverCapability": release_capabilities.DriverCapability,
     "DriverInvocation": release_capabilities.DriverInvocation,
     "DriverInvocationResult": release_capabilities.DriverInvocationResult})
DriverCapabilityTool = _ADAPTER["DriverCapabilityTool"]

sanitize_seatbelt_path = release_defs("sandbox/macos_sandbox.py", ["_sanitize_seatbelt_path"], {},
                                      method_of="MacOSSandbox")["_sanitize_seatbelt_path"]


def _closure_cell(fn: Any, name: str) -> Any:
    """The cell through which release closure `fn` reads its free variable `name`."""
    try:
        index = fn.__code__.co_freevars.index(name)
    except ValueError:
        raise RuntimeError(f"scroll_mcp: release {fn.__qualname__} no longer closes over {name!r}") from None
    return fn.__closure__[index]


# --- the two recall tools, on RoundMemorySpace ---------------------------------------------------

def make_round_recall_history(*, history_db_path: str, session_id: str, agent_id: str | None,
                              loop_guard: Any, page_max_bytes: int = RECALL_PAGE_MAX_BYTES) -> Any:
    """The release `recall_history`, opening RoundMemorySpace instead of MemorySpace."""
    fn = release_recall.make_recall_history(history_db_path=history_db_path, session_id=session_id,
                                            agent_id=agent_id, loop_guard=loop_guard,
                                            page_max_bytes=page_max_bytes)
    run = _closure_cell(fn, "_run").cell_contents
    cell = _closure_cell(run, "_open_ms")

    def _open_ms() -> Any:  # recall_tool.py:811-821 with the subclass
        return RoundMemorySpace(history_db_path=history_db_path, session_id=session_id, agent_id=agent_id)

    cell.cell_contents = _open_ms
    return fn


def make_round_recall_history_python(*, history_db_path: str, session_id: str, agent_id: str | None,
                                     scratch_root: str, governor: Any,
                                     timeout_s: int = RECALL_PYTHON_TIMEOUT_S) -> Any:
    """The release `recall_history_python` whose cell preamble builds `ms` as a RoundMemorySpace."""
    fn = release_recall_python.make_recall_history_python(
        history_db_path=history_db_path, session_id=session_id, agent_id=agent_id, scratch_root=scratch_root,
        timeout_s=timeout_s, allow_unsandboxed=False, governor=governor)
    run_kernel = _closure_cell(fn, "_run_kernel").cell_contents
    cell = _closure_cell(run_kernel, "_kernel_preamble")
    release_preamble = cell.cell_contents

    def _kernel_preamble() -> str:
        text = release_preamble()
        if text.count(RELEASE_MS_IMPORT) != 1:
            raise RuntimeError("scroll_mcp: the release recall preamble changed; cannot point it at RoundMemorySpace")
        return text.replace(RELEASE_MS_IMPORT, PORT_MS_IMPORT)

    cell.cell_contents = _kernel_preamble
    return fn


def split_google_docstring(doc: str) -> tuple[str, dict[str, str]]:
    """Description (text before `Args:`) and per-argument descriptions of a Google-style docstring.

    How AgentScope 2.0's FunctionTool turns the `recall_history` docstring into its JSON schema is not
    inspectable here (AgentScope is not installed); this follows docstring_parser's Google style:
    `name (type): text`, continuation lines stripped and joined with newlines.
    """
    head, sep, rest = doc.partition("\nArgs:\n")
    args: dict[str, list[str]] = {}
    current = None
    for line in rest.splitlines() if sep else []:
        m = re.match(r"^\s{4}(\w+) \(([^)]*)\): (.*)$", line)
        if m:
            current = m.group(1)
            args[current] = [m.group(3).strip()]
        elif current is not None and line.strip():
            args[current].append(line.strip())
    return head.strip(), {k: "\n".join(v) for k, v in args.items()}


def _json_type(tp: Any) -> dict:
    simple = {str: "string", int: "integer", float: "number", bool: "boolean", list: "array", dict: "object"}
    if tp in simple:
        return {"type": simple[tp]}
    if typing.get_origin(tp) in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(tp) if a is not type(None)]
        if len(args) == 1:
            return _json_type(args[0])
        return {"anyOf": [_json_type(a) for a in args]}
    return {}


def function_tool_schema(fn: Any, doc: str) -> tuple[str, dict]:
    """(description, parameters) for a release tool function, from its signature and docstring."""
    description, arg_docs = split_google_docstring(doc)
    hints = typing.get_type_hints(fn)
    properties: dict[str, dict] = {}
    required: list[str] = []
    for name, param in inspect.signature(fn).parameters.items():
        prop = _json_type(hints.get(name, Any))
        if param.default is inspect.Parameter.empty:
            required.append(name)
        else:
            prop["default"] = param.default
        if name in arg_docs:
            prop["description"] = arg_docs[name]
        properties[name] = prop
    return description, {"type": "object", "properties": properties, "required": required}


class FunctionToolStandIn:
    """A release tool function as the AgentScope FunctionTool QwenPaw registers (name, schema, call)."""

    def __init__(self, name: str, fn: Any, doc: str) -> None:
        self.name = name
        self._fn = fn
        self.description, self.input_schema = function_tool_schema(fn, doc)

    async def __call__(self, **kwargs: Any) -> Any:
        return await self._fn(**kwargs)


# --- MCP client for the task servers -------------------------------------------------------------

class McpError(Exception):
    """A JSON-RPC error answer from a task server (its message is the exception text, as in the MCP SDK)."""


class McpObject:
    """Attribute view of one MCP JSON object, standing in for the MCP SDK's pydantic models.

    The release adapter reads MCP results with getattr (`text`, `data`, `mimeType`, `resource`,
    `isError`, `structuredContent`) and stringifies other items with `model_dump_json(indent=2)`.
    """

    def __init__(self, raw: dict, nested: dict[str, Any] | None = None) -> None:
        self.__dict__["_raw"] = dict(raw)
        for key, value in raw.items():
            if nested and key in nested:
                value = nested[key](value)
            self.__dict__[key] = value

    def model_dump_json(self, indent: int | None = None, **_: Any) -> str:
        return json.dumps(self._raw, indent=indent, ensure_ascii=False)

    def __repr__(self) -> str:
        return f"McpObject({self._raw!r})"


def _content_item(raw: Any) -> Any:
    if not isinstance(raw, dict):
        return raw
    return McpObject(raw, {"resource": lambda r: McpObject(r) if isinstance(r, dict) else r})


def call_tool_result(raw: dict) -> McpObject:
    """A CallToolResult: `content` items wrapped, `structuredContent` left a plain dict, isError default False."""
    raw = dict(raw or {})
    raw.setdefault("content", [])
    raw.setdefault("isError", False)
    return McpObject(raw, {"content": lambda items: [_content_item(i) for i in (items or [])]})


def codex_env(extra: dict | None) -> dict[str, str]:
    """The environment Codex 0.159 gives a stdio MCP server: its default variables plus `env`."""
    env = {k: os.environ[k] for k in CODEX_MCP_ENV_VARS if k in os.environ}
    env.update({str(k): str(v) for k, v in (extra or {}).items()})
    return env


class TaskServer:
    """One task MCP server: a child process this server talks to as an MCP client."""

    def __init__(self, name: str, spec: dict, *, workspace: Path, log_dir: Path) -> None:
        self.name = name
        self.spec = dict(spec)
        self.workspace = workspace
        self.log_dir = log_dir
        self.startup_timeout = float(spec.get("startup_timeout_sec") or CODEX_STARTUP_TIMEOUT_S)
        self.tool_timeout = float(spec.get("tool_timeout_sec") or CODEX_TOOL_TIMEOUT_S)
        self.proc: asyncio.subprocess.Process | None = None
        self.tools: list[dict] = []
        self._next_id = 1
        self._pending: dict[Any, asyncio.Future] = {}
        self._write_lock = asyncio.Lock()
        self._reader: asyncio.Task | None = None
        self._stderr = None
        self._exit_detail = ""

    async def start(self) -> None:
        try:
            await asyncio.wait_for(self._start(), timeout=self.startup_timeout)
        except asyncio.TimeoutError:
            raise TimeoutError(f"no answer to initialize/tools/list within startup_timeout_sec="
                               f"{self.startup_timeout:g}") from None

    async def _start(self) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._stderr = open(self.log_dir / f"{self.name}.stderr.log", "ab")  # noqa: SIM115
        cwd = self.spec.get("cwd") or str(self.workspace)
        self.proc = await asyncio.create_subprocess_exec(
            str(self.spec["command"]), *[str(a) for a in self.spec.get("args") or []],
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=self._stderr,
            cwd=cwd, env=codex_env(self.spec.get("env")), limit=64 * 1024 * 1024)
        self._reader = asyncio.create_task(self._read_loop(), name=f"mcp-{self.name}-reader")
        await self.request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                          "clientInfo": {"name": "scroll-mcp", "version": "0.1"}})
        await self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        cursor = None
        while True:
            result = await self.request("tools/list", {"cursor": cursor} if cursor else {})
            self.tools.extend(t for t in result.get("tools") or [] if isinstance(t, dict))
            cursor = result.get("nextCursor")
            if not cursor:
                break

    async def _send(self, message: dict) -> None:
        if self.proc is None or self.proc.stdin is None or self.proc.returncode is not None:
            raise McpError(f"MCP server {self.name!r} is not running{self._exit_detail}")
        async with self._write_lock:
            self.proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
            await self.proc.stdin.drain()

    async def request(self, method: str, params: dict, timeout: float | None = None) -> dict:
        mid = self._next_id
        self._next_id += 1
        future = asyncio.get_running_loop().create_future()
        self._pending[mid] = future
        try:
            await self._send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
            try:
                message = await asyncio.wait_for(future, timeout=timeout)
            except asyncio.TimeoutError:
                try:
                    await self._send({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                      "params": {"requestId": mid, "reason": "timeout"}})
                except (McpError, OSError):
                    pass
                raise TimeoutError(f"MCP server {self.name!r}: {method} timed out after {timeout:g}s") from None
        finally:
            self._pending.pop(mid, None)
        error = message.get("error")
        if error is not None:
            raise McpError(str(error.get("message") if isinstance(error, dict) else error))
        result = message.get("result")
        return result if isinstance(result, dict) else {}

    async def _read_loop(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        while True:
            try:
                line = await self.proc.stdout.readline()
            except (ValueError, asyncio.LimitOverrunError) as exc:
                logger.error("MCP server %s: unreadable output: %s", self.name, exc)
                break
            if not line:
                break
            try:
                message = json.loads(line)
            except ValueError:
                logger.warning("MCP server %s: non-JSON line on stdout: %r", self.name, line[:200])
                continue
            if not isinstance(message, dict):
                continue
            if "method" in message:  # a server request or notification
                if "id" in message:
                    answer = ({"result": {}} if message["method"] == "ping" else
                              {"error": {"code": -32601, "message": f"method not found: {message['method']}"}})
                    try:
                        await self._send({"jsonrpc": "2.0", "id": message["id"], **answer})
                    except (McpError, OSError):
                        break
                continue
            future = self._pending.get(message.get("id"))
            if future is not None and not future.done():
                future.set_result(message)
        rc = await self.proc.wait()
        self._exit_detail = f" (exited, code {rc})"
        for future in list(self._pending.values()):
            if not future.done():
                future.set_exception(McpError(f"MCP server {self.name!r} exited (code {rc})"))

    async def call_tool(self, name: str, arguments: dict) -> dict:
        return await self.request("tools/call", {"name": name, "arguments": arguments}, timeout=self.tool_timeout)

    async def invoke_capability(self, invocation: Any) -> Any:
        """The DriverInvoker of a DriverCapabilityTool (drivers/handlers/mcp.py:157-231, minus policy)."""
        result_type = release_capabilities.DriverInvocationResult
        try:
            _protocol, _driver, _kind, _action, tool_name = release_capabilities.parse_capability_id(
                invocation.capability_id)
        except ValueError as exc:
            return result_type(ok=False, error_type="invalid_capability_id", message=str(exc))
        try:
            value = await self.call_tool(tool_name, dict(invocation.payload or {}))
        except Exception as exc:  # noqa: BLE001 - reported to the cell, as the release does
            logger.warning("MCP capability invocation failed for %s.%s: %s", self.name, tool_name, exc)
            return result_type(ok=False, error_type="execution_error", message=str(exc),
                               metadata={"driver_name": self.name, "tool_name": tool_name})
        return result_type(ok=True, value=call_tool_result(value))

    def driver_tools(self) -> list[Any]:
        """This server's tools as the release's DriverCapabilityTool objects."""
        return [DriverCapabilityTool(mcp_tool_to_capability(self.name, McpObject(tool)), self.invoke_capability, {})
                for tool in self.tools]

    async def close(self) -> None:
        proc = self.proc
        if proc is not None and proc.returncode is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
                await asyncio.wait_for(proc.wait(), timeout=2)
            except (asyncio.TimeoutError, OSError):
                for stop in (proc.terminate, proc.kill):
                    try:
                        stop()
                        await asyncio.wait_for(proc.wait(), timeout=2)
                        break
                    except (asyncio.TimeoutError, ProcessLookupError):
                        continue
        if self._reader is not None:
            self._reader.cancel()
        if self._stderr is not None:
            self._stderr.close()


class ForwardingToolkit:
    """The AgentScope Toolkit surface GovernanceBridge uses: tool_groups, get_tool_schemas, call_tool.

    In QwenPaw's repl-only routing this is the agent's full toolkit, kept for `paw.tools`
    (runtime/builder.py:514-525). Here it holds `recall_history` and the task MCP tools.
    """

    def __init__(self, tools: list[Any]) -> None:
        self._tools = list(tools)
        self._by_name = {t.name: t for t in self._tools}
        self.tool_groups = [SimpleNamespace(name="basic", tools=self._tools)]

    async def get_tool_schemas(self, _groups: Any = None) -> list[dict]:
        return [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                  "parameters": dict(t.input_schema)}} for t in self._tools]

    async def call_tool(self, tool_call: Any, _agent_state: Any = None):
        tool = self._by_name.get(tool_call.name)
        try:
            if tool is None:
                raise LookupError(f"tool {tool_call.name!r} is not registered")
            raw = tool_call.input
            args = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
            chunk = await tool(**args)
        except Exception as exc:  # noqa: BLE001 - AgentScope returns tool failures as error chunks
            chunk = ToolChunk(content=[TextBlock(type="text", text=f"{type(exc).__name__}: {exc}")],
                              state=ToolResultState.ERROR)
        yield chunk


# --- kernel launcher (the one host-side replacement) ---------------------------------------------

def seatbelt_profile(writable: Iterable[str | Path]) -> str:
    """Allow everything except file writes outside `writable` (canonical paths, as Seatbelt needs)."""
    paths = list(dict.fromkeys(os.path.realpath(str(p)) for p in writable))
    rules = "\n".join(f'    (subpath "{sanitize_seatbelt_path(p)}")' for p in paths)
    return f"(version 1)\n(allow default)\n(deny file-write*)\n(allow file-write*\n{rules})\n"


_TOP_TOOL: contextvars.ContextVar[str] = contextvars.ContextVar("scroll_mcp_top_tool", default="")


class _LoggedBridge:
    """Wraps a kernel bridge (GovernanceBridge, or the release's _BlockedBridge in recall cells) to log calls."""

    def __init__(self, inner: Any, port: "ScrollMCPServer") -> None:
        self._inner = inner
        self._port = port

    @property
    def specs(self) -> list[dict]:
        return self._inner.specs

    def is_read_only(self, exposed_path: str) -> bool:
        check = getattr(self._inner, "is_read_only", None)
        return bool(check(exposed_path)) if callable(check) else False

    async def dispatch(self, exposed_path: str, args: dict, *, kernel_task_id: str) -> Any:
        started = time.monotonic()
        value: Any = None
        error: BaseException | None = None
        try:
            value = await self._inner.dispatch(exposed_path, args, kernel_task_id=kernel_task_id)
            return value
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._port.log_nested(path=exposed_path, args=args, value=value, error=error,
                                  duration_s=time.monotonic() - started, exec_id=kernel_task_id)


class PortKernelManager(km.KernelManager):
    """The release KernelManager with the port's launcher, and nested-call logging."""

    def __init__(self, *, port: "ScrollMCPServer", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._port = port

    def _launch_argv(self, governor: Any, workspace: Path, temporary: Path) -> tuple[list[str], dict[str, str]]:
        return self._port.kernel_command(governor, workspace, temporary, ["-m", "qwenpaw.repl.exec_server"])

    async def execute(self, handle: Any, code: str, bridge: Any, **kwargs: Any) -> Any:
        return await super().execute(handle, code, _LoggedBridge(bridge, self._port), **kwargs)


def port_repl_sandbox_available(governor: Any, *, preflight: bool = False) -> tuple[bool, str]:
    """Replaces kernel_manager.repl_sandbox_available: the gate for the port's Seatbelt launcher."""
    port = getattr(governor, "scroll_port", None)
    if port is None:
        return False, "resource governor is unavailable"
    return port.sandbox_status(preflight=preflight)


# --- the MCP server ------------------------------------------------------------------------------

@dataclass
class PortConfig:
    servers: dict
    workspace: Path
    state_dir: Path
    history_db: Path
    session_id: str
    agent_id: str | None

    @classmethod
    def load(cls, path: str | Path) -> "PortConfig":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        missing = [k for k in ("workspace", "state_dir", "history_db", "session_id") if not raw.get(k)]
        if missing:
            raise SystemExit(f"scroll_mcp: config {path} lacks {missing}")
        return cls(servers=dict(raw.get("servers") or {}), workspace=Path(raw["workspace"]).expanduser().resolve(),
                   state_dir=Path(raw["state_dir"]).expanduser().resolve(),
                   history_db=Path(raw["history_db"]).expanduser().resolve(),
                   session_id=str(raw["session_id"]), agent_id=raw.get("agent_id"))


TOOL_SCHEMAS = {
    # repl/tool_def.py:283-287: repl_exec(code: str, display: str = "summary", reset: bool = False)
    "repl_exec": {"type": "object", "properties": {"code": {"type": "string"},
                                                   "display": {"type": "string", "default": "summary"},
                                                   "reset": {"type": "boolean", "default": False}},
                  "required": ["code"]},
    # agents/context/scroll/repl.py:251-254 (sandbox_config is injected by QwenPaw, not shown to the model)
    "recall_history_python": {"type": "object", "properties": {"source": {"type": "string"}},
                              "required": ["source"]},
}


def list_tools() -> list[dict]:
    return [{"name": "repl_exec", "description": tool_def.REPL_DESCRIPTION, "inputSchema": TOOL_SCHEMAS["repl_exec"]},
            {"name": "recall_history_python", "description": release_recall_python._DOC,
             "inputSchema": TOOL_SCHEMAS["recall_history_python"]}]


def chunk_to_mcp(chunk: Any) -> dict:
    """ToolChunk -> CallToolResult: one text block, isError unless the state is success."""
    text = "\n".join(str(getattr(b, "text", "")) for b in getattr(chunk, "content", []) or []
                     if getattr(b, "type", None) == "text")
    state = getattr(getattr(chunk, "state", None), "value", getattr(chunk, "state", None))
    return {"content": [{"type": "text", "text": text}], "isError": state != "success"}


def _error_result(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": True}


class ScrollMCPServer:
    def __init__(self, cfg: PortConfig, protocol_out: Any = None) -> None:
        self.cfg = cfg
        self.out = protocol_out if protocol_out is not None else sys.stdout.buffer
        self._out_lock = threading.Lock()
        cfg.state_dir.mkdir(parents=True, exist_ok=True)
        self.nested_log = cfg.state_dir / "nested_calls.jsonl"
        self.scratch_root = cfg.state_dir / ".scroll"  # QwenPaw: <agent workspace>/.scroll
        self.scratch_root.mkdir(parents=True, exist_ok=True)
        self.sandbox_exec = shutil.which("sandbox-exec")
        self.governor = SimpleNamespace(
            sandbox_globally_enabled=True,
            sandbox_capability=SimpleNamespace(mode=SandboxMode.SEATBELT, reason="seatbelt (scroll_mcp profile)"),
            coding_project_dir=str(cfg.workspace), workspace_dir=str(cfg.workspace),
            # As agents/context/__init__.py:218-233 registers them (the port's profile does not use mounts).
            _repl_extra_mounts=[MountSpec(path=str(cfg.history_db.parent), writable=False),
                                MountSpec(path=str(self.scratch_root), writable=True)],
            scroll_port=self)
        self.manager = PortKernelManager(port=self)
        # The release modules look both up at call time (kernel_manager.get_or_start, scroll/repl.py:179-191).
        km.repl_sandbox_available = port_repl_sandbox_available
        km._DEFAULT_MANAGER = self.manager  # pylint: disable=protected-access
        self.loop_guard = release_recall.RecallLoopGuard()
        history = str(cfg.history_db)
        self.recall_history = make_round_recall_history(history_db_path=history, session_id=cfg.session_id,
                                                        agent_id=cfg.agent_id, loop_guard=self.loop_guard)
        self.recall_history_python = make_round_recall_history_python(
            history_db_path=history, session_id=cfg.session_id, agent_id=cfg.agent_id,
            scratch_root=str(self.scratch_root), governor=self.governor)
        self.repl_exec = tool_def.make_repl_exec_tool(self.governor)
        self.task_servers = [TaskServer(name, spec, workspace=cfg.workspace, log_dir=cfg.state_dir / "mcp_servers")
                             for name, spec in cfg.servers.items()]
        self.toolkit: ForwardingToolkit | None = None
        self._preflight: tuple[bool, str] | None = None
        self._start_task: asyncio.Task | None = None
        self._inbox: asyncio.Queue | None = None
        self._tasks: set[asyncio.Task] = set()

    # sandbox ---------------------------------------------------------------------------------------
    def writable_paths(self) -> list[str]:
        # history.db's directory as well: a WAL database can be opened mode=ro only if the reader may
        # create its -shm file, which it must when no writer (the model proxy) holds the file open.
        return [str(self.cfg.workspace), str(self.cfg.state_dir), str(self.cfg.history_db.parent),
                "/private/tmp", "/private/var/folders", "/dev"]

    def kernel_command(self, governor: Any, workspace: Path, temporary: Path,
                       python_args: list[str]) -> tuple[list[str], dict[str, str]]:
        if self.sandbox_exec is None:
            raise km.KernelUnavailableError("sandbox-exec not found; the Scroll kernel runs only under Seatbelt")
        config = km._repl_sandbox_config(governor, workspace, temporary)  # the release's kernel environment
        env = dict(config.env_vars)
        env["PYTHONPATH"] = os.pathsep.join([str(scroll_shim.SHIM), str(PROJECT)])
        python = str(Path(sys.executable).absolute())  # as _launch_argv: keep the venv launcher path
        profile = seatbelt_profile([workspace, *self.writable_paths()[1:]])
        return [self.sandbox_exec, "-p", profile, python, *python_args], env

    def sandbox_status(self, *, preflight: bool) -> tuple[bool, str]:
        if self.sandbox_exec is None:
            return False, "sandbox-exec not found; the Scroll kernel runs only under macOS Seatbelt"
        if not preflight:
            return True, "seatbelt (scroll_mcp profile)"
        if self._preflight is None:
            self._preflight = self._run_preflight()
        return self._preflight

    def _run_preflight(self) -> tuple[bool, str]:
        """As kernel_manager._probe_repl_runtime: start the sandboxed Python once and import the kernel."""
        workspace = self.cfg.workspace
        workspace.mkdir(parents=True, exist_ok=True)
        argv, env = self.kernel_command(self.governor, workspace, self.cfg.state_dir,
                                        ["-c", "import qwenpaw.repl.exec_server, bench.baselines.scroll_memoryspace"])
        try:
            res = subprocess.run(argv, cwd=workspace, env=env, capture_output=True, text=True,  # noqa: S603
                                 timeout=PREFLIGHT_TIMEOUT_S, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"sandboxed Python preflight failed: {exc}"
        if res.returncode == 0:
            return True, "seatbelt sandboxed Python preflight passed"
        detail = (res.stderr or res.stdout).strip()[-500:] or f"process exited with rc={res.returncode}"
        return False, f"sandboxed Python preflight failed: {detail}"

    # logging -----------------------------------------------------------------------------------------
    def log_nested(self, *, path: str, args: Any, value: Any, error: BaseException | None, duration_s: float,
                   exec_id: str) -> None:
        if error is None:
            kind, chars = "", len(value) if isinstance(value, str) else len(
                json.dumps(value, ensure_ascii=False, default=str))
        else:
            if isinstance(error, ToolForwardingError):
                token, sep, detail = str(error).partition("|")
                kind = release_errors.classify_tool_error(token if sep else "failed", detail if sep else str(error))["kind"]
            else:
                kind = "cancelled" if isinstance(error, asyncio.CancelledError) else "failed"
            chars = len(str(error))
        try:
            args_text = json.dumps(args, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            args_text = repr(args)
        record = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "tool": _TOP_TOOL.get(),
                  "path": path, "args": args_text if len(args_text) <= 500 else args_text[:500] + "…",
                  "ok": error is None, "error_kind": kind, "chars": chars,
                  "duration_ms": round(duration_s * 1000, 1), "exec_id": exec_id}
        try:
            with self.nested_log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            logger.warning("could not write %s", self.nested_log, exc_info=True)

    # startup -----------------------------------------------------------------------------------------
    async def _start(self) -> None:
        ok, reason = await asyncio.to_thread(self.sandbox_status, preflight=True)
        if not ok:
            raise RuntimeError(f"CodeAct REPL unavailable (fail-closed): {reason}")
        results = await asyncio.gather(*(s.start() for s in self.task_servers), return_exceptions=True)
        failed = [f"{s.name}: {type(r).__name__}: {r}" for s, r in zip(self.task_servers, results)
                  if isinstance(r, BaseException)]
        if failed:
            raise RuntimeError("task MCP server(s) failed to start: " + "; ".join(failed))
        recall = FunctionToolStandIn("recall_history", self.recall_history, release_recall._DOC)
        self.toolkit = ForwardingToolkit([recall, *[t for s in self.task_servers for t in s.driver_tools()]])
        model_toolkit = SimpleNamespace(tool_groups=[SimpleNamespace(tools=[SimpleNamespace(
            name="repl_exec", _func=self.repl_exec)])])
        agent_state = SimpleNamespace(tool_context=SimpleNamespace(activated_groups=None))
        tool_def.bind_repl_exec_runtime(model_toolkit, agent_state, forwarding_toolkit=self.toolkit,
                                        request_context={"session_id": self.cfg.session_id})
        logger.info("ready: %d forwarded tools", len(self.toolkit.tool_groups[0].tools))

    async def ready(self) -> None:
        if self._start_task is None:
            self._start_task = asyncio.create_task(self._start(), name="scroll-mcp-start")
        await asyncio.shield(self._start_task)

    # protocol ----------------------------------------------------------------------------------------
    def send(self, message: dict) -> None:
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        with self._out_lock:
            self.out.write(data)
            self.out.flush()

    async def call(self, name: str, args: dict) -> dict:
        await self.ready()
        try:
            if name == "repl_exec":
                _TOP_TOOL.set("repl_exec")
                # The RecallLoopGuard's turn is one repl_exec call (each model round is a turn).
                self.loop_guard.begin_turn(f"repl_exec-{uuid.uuid4().hex}")
                chunk = await self.repl_exec(**args)
            elif name == "recall_history_python":
                _TOP_TOOL.set("recall_history_python")
                args = {k: v for k, v in args.items() if k != "sandbox_config"}
                chunk = await self.recall_history_python(**args)
            else:
                return _error_result(f"unknown tool {name!r}; this server has repl_exec and recall_history_python")
        except Exception as exc:  # noqa: BLE001 - a tool failure is a tool result
            logger.exception("%s failed", name)
            return _error_result(f"{type(exc).__name__}: {exc}")
        return chunk_to_mcp(chunk)

    async def handle(self, message: dict) -> None:
        mid, method = message.get("id"), message.get("method")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        try:
            if method == "initialize":
                await self.ready()
                result = {"protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                          "capabilities": {"tools": {"listChanged": False}},
                          "serverInfo": {"name": SERVER_NAME, "version": scroll_shim.SCROLL_COMMIT[:7]}}
            elif method == "tools/list":
                result = {"tools": list_tools()}
            elif method == "tools/call":
                args = params.get("arguments")
                result = await self.call(str(params.get("name") or ""), args if isinstance(args, dict) else {})
            elif method == "ping":
                result = {}
            else:
                self.send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}})
                return
        except Exception as exc:  # noqa: BLE001
            logger.exception("%s failed", method)
            self.send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": f"scroll: {exc}"}})
            if method == "initialize" and self._inbox is not None:
                self._inbox.put_nowait(None)  # cannot serve without the task servers or the sandbox
            return
        self.send({"jsonrpc": "2.0", "id": mid, "result": result})

    def _read_stdin(self, loop: asyncio.AbstractEventLoop, fd: int) -> None:
        # Raw reads (no BufferedReader lock held), so interpreter shutdown never waits on this thread.
        buf = bytearray()
        try:
            while True:
                chunk = os.read(fd, 1 << 16)
                if not chunk:
                    break
                start = len(buf)
                buf += chunk
                while (end := buf.find(b"\n", start)) >= 0:
                    loop.call_soon_threadsafe(self._inbox.put_nowait, bytes(buf[:end]))
                    del buf[:end + 1]
                    start = 0
            if buf.strip():
                loop.call_soon_threadsafe(self._inbox.put_nowait, bytes(buf))
            loop.call_soon_threadsafe(self._inbox.put_nowait, None)
        except (OSError, RuntimeError):  # stdin gone, or the loop already closed
            return

    async def run(self, stdin_fd: int | None = None) -> int:
        loop = asyncio.get_running_loop()
        self._inbox = asyncio.Queue()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, self._inbox.put_nowait, None)
            except (NotImplementedError, RuntimeError):
                pass
        threading.Thread(target=self._read_stdin, args=(loop, sys.stdin.fileno() if stdin_fd is None else stdin_fd),
                         daemon=True).start()
        self._start_task = asyncio.create_task(self._start(), name="scroll-mcp-start")  # task servers start now
        try:
            while True:
                line = await self._inbox.get()
                if line is None:
                    break
                try:
                    message = json.loads(line)
                except ValueError:
                    logger.warning("non-JSON line on stdin: %r", line[:200])
                    continue
                if not isinstance(message, dict) or "method" not in message or message.get("id") is None:
                    continue  # notifications (initialized, cancelled) and stray responses
                task = asyncio.create_task(self.handle(message))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
        finally:
            await self.close()
        return 0

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        if self._start_task is not None and not self._start_task.done():
            self._start_task.cancel()
        try:
            await asyncio.wait_for(self.manager.close_all(), timeout=10)
        except Exception:  # noqa: BLE001
            logger.warning("kernel shutdown failed", exc_info=True)
        await asyncio.gather(*(s.close() for s in self.task_servers), return_exceptions=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m bench.baselines.scroll_mcp", description=__doc__.split("\n")[0])
    ap.add_argument("--config", required=True, help="JSON file: servers, workspace, state_dir, history_db, "
                                                    "session_id, agent_id")
    a = ap.parse_args(argv)
    cfg = PortConfig.load(a.config)
    if sys.platform != "darwin" or shutil.which("sandbox-exec") is None:
        print("scroll_mcp: macOS sandbox-exec is required: Scroll's CodeAct kernel has no unsandboxed mode "
              "(the release runs it under Seatbelt or Bubblewrap only)", file=sys.stderr)
        return 2
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    # The protocol keeps a private copy of stdout; anything else printed to fd 1 goes to stderr.
    protocol_out = os.fdopen(os.dup(1), "wb", buffering=0)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    logging.basicConfig(filename=str(cfg.state_dir / "scroll_mcp.log"), level=logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    server = ScrollMCPServer(cfg, protocol_out)
    return asyncio.run(server.run())


if __name__ == "__main__":
    raise SystemExit(main())
