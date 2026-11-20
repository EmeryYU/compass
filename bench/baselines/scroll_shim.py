"""Scroll's released modules, importable without AgentScope or the rest of QwenPaw.

`ensure()` builds third_party/scroll_shim/ (out of git): a package tree whose Scroll and CodeAct
modules are symlinks to the pinned release (third_party/scroll_repo @ 3db60c5), unmodified, plus
small stand-ins for the few AgentScope 2.0 and QwenPaw names they import:

- `agentscope.message` (Msg, UserMsg, SystemMsg and the content blocks, with attribute access and
  `model_dump`), `agentscope.model.FinishedReason`, `agentscope.tool.ToolChunk`;
- `qwenpaw.constant` (the constants these modules read, with the release's values);
- `qwenpaw.utils.io_utils.run_sync_io` (the release's version needs PyYAML for unrelated code);
- `qwenpaw.agents.memory.base_memory_manager.BaseMemoryManager.message_without_auto_memory_search`
  (identity: CodeAct mode runs without a memory manager);
- empty package `__init__` files, so importing a leaf does not pull in QwenPaw's application.

Every other module is the release's own file.
"""
from __future__ import annotations

import os
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
SCROLL_REPO = PROJECT / "third_party" / "scroll_repo"
SCROLL_COMMIT = "3db60c5975187fc7c549e16573567a7cd21fd51f"
SRC = SCROLL_REPO / "src" / "qwenpaw"
SHIM = PROJECT / "third_party" / "scroll_shim"

# Release files used as they are (paths under src/qwenpaw/).
REAL = [
    "agents/context/types.py",
    "agents/context/scroll/__init__.py",
    "agents/context/scroll/_as_internals.py",
    "agents/context/scroll/manager.py",
    "agents/context/scroll/eviction_index.py",
    "agents/context/scroll/continuation_summary.py",
    "agents/context/scroll/history.py",
    "agents/context/scroll/memoryspace.py",
    "agents/context/scroll/prompt.py",
    "agents/context/scroll/serialize.py",
    "agents/context/scroll/recall_tool.py",
    "agents/utils/tool_message_utils.py",
    "agents/tools/utils.py",
    "utils/tool_call_extra.py",
    "runtime/tool_registry.py",
    "repl/protocol.py",
    "repl/errors.py",
    "repl/output_policy.py",
    "repl/daemon.py",
    "repl/persistence.py",
    "repl/proxy_runtime.py",
    "repl/backend.py",
    "repl/exec_server.py",
    "repl/prompt.py",
]

PACKAGES = ["agentscope", "qwenpaw", "qwenpaw/agents", "qwenpaw/agents/context", "qwenpaw/agents/utils",
            "qwenpaw/agents/tools", "qwenpaw/agents/memory", "qwenpaw/utils", "qwenpaw/runtime", "qwenpaw/repl"]

# Host side of the CodeAct REPL and the recall tool, for the Scroll MCP server (scroll_mcp.py).
# They import cleanly with the stand-in `qwenpaw.sandbox` below (the release's own
# sandbox/config.py dataclasses); the MCP server replaces only the Seatbelt launcher.
REAL += [
    "repl/governance_bridge.py",
    "repl/kernel_manager.py",
    "repl/tool_def.py",
    "agents/context/scroll/repl.py",
    "sandbox/config.py",
    "config/context.py",
    "drivers/capabilities.py",
    "drivers/constants.py",
]
PACKAGES += ["qwenpaw/config", "qwenpaw/drivers"]

AGENTSCOPE_MESSAGE = '''"""Stand-in for the part of AgentScope 2.0's message API that Scroll's modules use."""
from __future__ import annotations

import copy
import uuid
from datetime import datetime
from enum import Enum


class ToolResultState(str, Enum):
    SUCCESS = "success"
    ERROR = "error"
    DENIED = "denied"
    INTERRUPTED = "interrupted"


class _Block:
    type = ""

    def __init__(self, **kw):
        if "type" not in kw:
            kw["type"] = type(self).type
        self.__dict__.update(kw)

    def get(self, key, default=None):
        return self.__dict__.get(key, default)

    def __getitem__(self, key):
        return self.__dict__[key]

    def model_dump(self, mode="python", **_):
        def dump(v):
            if isinstance(v, _Block):
                return v.model_dump(mode=mode)
            if isinstance(v, Enum):
                return v.value
            if isinstance(v, list):
                return [dump(x) for x in v]
            if isinstance(v, dict):
                return {k: dump(x) for k, x in v.items()}
            return v
        return {k: dump(v) for k, v in self.__dict__.items() if not k.startswith("_")}

    def __repr__(self):
        return f"{type(self).__name__}({self.model_dump()!r})"


class TextBlock(_Block):
    type = "text"


class ThinkingBlock(_Block):
    type = "thinking"


class ToolCallBlock(_Block):
    type = "tool_call"


class ToolUseBlock(ToolCallBlock):
    pass


class ToolResultBlock(_Block):
    type = "tool_result"


class DataBlock(_Block):
    type = "data"


class HintBlock(_Block):
    type = "hint"


class Msg:
    def __init__(self, name="", content=None, role="user", metadata=None, id=None, created_at=None, **kw):
        self.id = id or uuid.uuid4().hex
        self.name = name
        self.role = role
        if isinstance(content, str):
            content = [TextBlock(type="text", text=content)]
        self.content = list(content or [])
        self.metadata = dict(metadata or {})
        self.created_at = created_at or datetime.now().isoformat()
        self.__dict__.update(kw)

    def get_text_content(self, separator="\\n"):
        parts = [b.text for b in self.content if getattr(b, "type", None) == "text" and getattr(b, "text", None)]
        return separator.join(parts) if parts else None

    def get_content_blocks(self, block_type=None):
        return [b for b in self.content if block_type is None or getattr(b, "type", None) == block_type]

    def __deepcopy__(self, memo):
        new = Msg.__new__(Msg)
        new.__dict__.update({k: copy.deepcopy(v, memo) for k, v in self.__dict__.items()})
        return new


def UserMsg(name="user", content=None, metadata=None, **kw):
    return Msg(name=name, content=content, role="user", metadata=metadata, **kw)


def SystemMsg(name="system", content=None, metadata=None, **kw):
    return Msg(name=name, content=content, role="system", metadata=metadata, **kw)


def AssistantMsg(name="assistant", content=None, metadata=None, **kw):
    return Msg(name=name, content=content, role="assistant", metadata=metadata, **kw)
'''

AGENTSCOPE_MODEL = '''from enum import Enum


class FinishedReason(str, Enum):
    STOP = "stop"
    LENGTH = "length"
    TOOL_CALLS = "tool_calls"
    INTERRUPTED = "interrupted"
    ERROR = "error"
'''

AGENTSCOPE_TOOL = '''class ToolChunk:
    def __init__(self, content=None, state=None, metadata=None, is_last=True, **kw):
        self.content = list(content or [])
        self.state = state
        self.metadata = dict(metadata or {})
        self.is_last = is_last
        self.__dict__.update(kw)
'''

# The values in the release's qwenpaw/constant.py (checked by tests/test_baselines_scroll.py).
QWENPAW_CONSTANT = '''QWENPAW_MESSAGE_TAG_KEY = "qwenpaw_tag"
SCROLL_MEMORY_MESSAGE_TAG = "scroll_memory"
SYNTHETIC_USER_MESSAGE_TAGS = frozenset({"auto_continue", "loop_continuation", "rubric_evaluation"})
TRUNCATION_NOTICE_MARKER = "<<<TRUNCATED>>>"
'''

IO_UTILS = '''import asyncio


async def run_sync_io(func, *args, **kwargs):
    return await asyncio.to_thread(func, *args, **kwargs)
'''

BASE_MEMORY_MANAGER = '''class BaseMemoryManager:
    @staticmethod
    def message_without_auto_memory_search(msg):
        return msg
'''

STANDINS = {
    "agentscope/message.py": AGENTSCOPE_MESSAGE,
    "agentscope/model.py": AGENTSCOPE_MODEL,
    "agentscope/tool.py": AGENTSCOPE_TOOL,
    "qwenpaw/constant.py": QWENPAW_CONSTANT,
    "qwenpaw/utils/io_utils.py": IO_UTILS,
    "qwenpaw/agents/memory/base_memory_manager.py": BASE_MEMORY_MANAGER,
}

# `qwenpaw.sandbox` re-exports only the three names repl/kernel_manager.py imports, from the
# release's own sandbox/config.py; the real package __init__ imports every platform backend.
SANDBOX_INIT = '''"""Stand-in for qwenpaw.sandbox: the names repl/kernel_manager.py imports, from the release's config.py."""
from .config import MountSpec, SandboxConfig, SandboxMode
'''
STANDINS["qwenpaw/sandbox/__init__.py"] = SANDBOX_INIT


def ensure() -> Path:
    """Build (or refresh) the tree and return its root, the directory to put on sys.path."""
    if not SRC.is_dir():
        raise SystemExit(f"codex+scroll: Scroll release not found at {SCROLL_REPO}")
    for pkg in PACKAGES + sorted({"qwenpaw/" + str(Path(p).parent) for p in REAL}):
        d = SHIM / pkg
        d.mkdir(parents=True, exist_ok=True)
        init = d / "__init__.py"
        if not init.exists() and f"{pkg}/__init__.py" not in REAL:
            init.write_text("")
    for rel in REAL:
        dst = SHIM / ("qwenpaw/" + rel)
        if dst.is_symlink() or dst.exists():
            if dst.is_symlink() and os.readlink(dst) == str(SRC / rel):
                continue
            dst.unlink()
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.symlink_to(SRC / rel)
    for rel, text in STANDINS.items():
        p = SHIM / rel
        if not p.exists() or p.read_text() != text:
            p.write_text(text)
    return SHIM


def add_to_path() -> Path:
    import sys
    root = ensure()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    return root
