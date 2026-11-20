"""Scroll's MemorySpace with the ADAPT paper's turn semantics: every model round is a turn.

The release (third_party/scroll_repo @ 3db60c5, src/qwenpaw/agents/context/scroll/memoryspace.py)
defines a turn as a real user message plus everything up to the next one. On Codex a task is one
user instruction followed by many model rounds, so under the release definition the whole task is
one turn: `search` would exclude all of it (it is the "active turn") and every hit would expand to
the whole task. The ADAPT paper's adaptation counts each model round as a finished turn, so this
subclass changes exactly two methods and nothing else:

1. `_compute_active_turn_floor` returns None: search never excludes the current task
   (replaces memoryspace.py:629-654, the MAX(seq) scan of the latest real user row).
2. `_real_user_conditions` also accepts `kind = 'model_turn'` rows as turn boundaries, so a hit
   expands to its own round (the model_turn row and the tool results that follow it, up to the next
   round or user message) rather than to the whole task (replaces memoryspace.py:1107-1123; the
   release's conditions are kept verbatim inside the new disjunction). Its two callers,
   `_turn_start_seqs` (:1125, "b." prefix) and `_load_turn` (:1165), join the returned conditions
   with AND, so one parenthesized OR clause changes the boundary and nothing else.

Used by the recall cell preamble of `recall_history_python` (the kernel imports this module) and
by the structured `recall_history` tool forwarded into the kernel (see scroll_mcp.py). Standard
library only on top of the release module, so a sandboxed kernel can import it.
"""
from __future__ import annotations

try:
    from qwenpaw.agents.context.scroll.memoryspace import MemorySpace
except ImportError:  # not on sys.path yet (host side): build the shim and retry
    from bench.baselines import scroll_shim

    scroll_shim.add_to_path()
    from qwenpaw.agents.context.scroll.memoryspace import MemorySpace


class RoundMemorySpace(MemorySpace):
    """MemorySpace in which each model round (`kind='model_turn'` row) starts a turn."""

    def _compute_active_turn_floor(self) -> int | None:
        # Release memoryspace.py:629-654 returns MAX(seq) of this session's real user rows, and
        # `search` then drops every row at or after it (`_active_turn_exclusion`, :656). With one
        # instruction per task that is the whole task, so here there is no active-turn floor.
        return None

    @staticmethod
    def _real_user_conditions(prefix: str = "") -> tuple[list[str], list]:
        # Release memoryspace.py:1107-1123: a turn boundary is a role='user' row that is not a
        # tagged continuation stub. Here a model_turn row is a boundary as well.
        conditions, params = MemorySpace._real_user_conditions(prefix)
        return [f"(({' AND '.join(conditions)}) OR {prefix}kind = 'model_turn')"], params


__all__ = ["RoundMemorySpace"]
