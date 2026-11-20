"""codex+CLM: Context Language Models (Shao et al., 2026, arXiv:2609.37725) on production Codex.

The integration follows the ADAPT paper (App. C.2): the released, untrained CLM harness
(facebookresearch/context-language-models @ 3c89408, `clm/clm_harness`) manages the working
context of the official Codex 0.159, which supplies the task instructions, the model calls, the
tools and the sandbox. A localhost proxy between Codex and the model does what CLM's agent loop
(clm_agent/harness.py) does around each model call:

1. Read back the context file. CLM mirrors the editable context (every turn after the pinned
   prefix, one `[[CTX_TURN i role=...]]` block per message) to LIVE_CTX_MAIN.txt before each
   command. If the model's last command changed the file, CLM's own edit gate and parse-back
   (`ContextEnv._apply_edit`, the "fit" gate by default) decide whether the edit becomes the new
   context. An accepted edit turns the edited turns into plain role+text messages, as in CLM.
2. Append the round Codex just finished: the assistant's message and tool call, then the tool
   output, which CLM truncates to its observation limit (40,000 characters here, Codex's 10K-token
   cap at four characters per token), caps to the room left, and follows with CLM's context
   readout and edit receipt.
3. Run CLM's budget controller (`utils/budget.py`, as released): a 48K-token budget (enforced
   limit 48,000 - 2,048), nudges at 25%, 50% and 75%, the adaptive urgent nudge, rollback of the
   newest turns with a pinned ledger (up to 50 times), then one final turn, then stop.
4. Send the resulting context in place of Codex's history, and mirror it to the file again.

The pinned prefix is Codex's own: its tool list, developer messages (Codex's base prompt plus
CLM's "Managing your context" instructions), the environment context and the task. Reasoning
items are not part of CLM's context: its mirror holds only what the model can read and edit.
Codex's own compaction is turned off (CLM manages the context), and code-only mode is off, so the
shell tool CLM's protocol relies on is a top-level tool.

Token counts use CLM's own counter: tiktoken's o200k_base, which the release expects (run under
third_party/baselines_venv), calibrated after every call to the provider's reported input tokens.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from bench.codexrun.layer import Layer

from . import items as I
from .proxy import SYNTHETIC, BaselineProxy

PROJECT = Path(__file__).resolve().parents[2]
CLM_ROOT = PROJECT / "third_party" / "clm_repo" / "clm"
CLM_COMMIT = "3c89408be27d34e9e8d14eade365a8d440b041e9"

# Settings. The budget-controller values are the release defaults (ClmAgent.__init__); only the
# budget and the observation limit are set, as the ADAPT paper describes.
OBSERVATION_MAX_CHARS = 40_000
OBS_HEAD_TAIL = 20_000
NUDGE_RATIOS = [0.25, 0.5, 0.75]
RESERVE_TOKENS = 2048
MAX_RETRY_ON_LIMIT = 50
RETRY_EDIT_MARGIN = 2048
PROTECT = 2                      # system (Codex's prefix) + the task, as in CLM
NO_COMPACTION = 1_000_000_000    # Codex's own auto-compaction never triggers
STOP_TEXT = ("[CLM] The context is still over its token budget after the final turn, so the "
             "session has ended.")


def _clm(require_tiktoken: bool = True):
    """CLM's released modules, imported from the pinned clone (stdlib only, no Harbor)."""
    if not (CLM_ROOT / "clm_harness").is_dir():
        raise SystemExit(f"codex+clm: CLM release not found at {CLM_ROOT}")
    if str(CLM_ROOT) not in sys.path:
        sys.path.insert(0, str(CLM_ROOT))
    # tiktoken's o200k_base vocabulary, cached once so runs never download it.
    os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(PROJECT / "third_party" / "tiktoken_cache"))
    from clm_harness.context_env import edit_gate  # noqa: F401  (imported by env)
    from clm_harness.context_env.env import ContextEnv
    from clm_harness.context_env.paths import Paths
    from clm_harness.context_utils.context_string import render_editable
    from clm_harness.utils import tokens as tk
    from clm_harness.utils.budget import BudgetController
    if require_tiktoken and tk.get_encoder() is None:  # CLM would silently fall back to 4 chars/token
        raise SystemExit("codex+clm: tiktoken is not available; run with third_party/baselines_venv/bin/python")
    return SimpleNamespace(ContextEnv=ContextEnv, Paths=Paths, render_editable=render_editable, tk=tk,
                           BudgetController=BudgetController)


def _yaml_block(text: str, key: str) -> str:
    """A `key: |` block scalar from CLM's prompts.yaml (no PyYAML: the harness is stdlib only)."""
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if ln.strip().startswith(f"{key}: |"):
            indent = len(ln) - len(ln.lstrip()) + 2
            block = []
            for nxt in lines[i + 1:]:
                if nxt.strip() and len(nxt) - len(nxt.lstrip()) < indent:
                    break
                block.append(nxt[indent:] if nxt.strip() else "")
            return "\n".join(block).rstrip("\n") + "\n"
    raise KeyError(key)


def _prompts() -> str:
    return (CLM_ROOT / "clm_harness" / "clm_agent" / "prompts.yaml").read_text()


def clm_instructions(ctx_file: str, budget_str: str) -> str:
    """The "## Managing your context" section of CLM's system prompt (clm_agent/prompts.yaml),
    verbatim except for the file's path and the budget. The rest of that prompt (one bash
    command per turn, the THOUGHT section, the submit command) belongs to CLM's own agent loop;
    here Codex's prompt and tools take its place."""
    tmpl = _yaml_block(_prompts(), "system_template")
    start = tmpl.index("## Managing your context")
    end = tmpl.index("{{finish_instructions}}")
    section = tmpl[start:end].rstrip()
    return section.replace("{{context_budget}}", budget_str).replace("/tmp/.live_ctx/LIVE_CTX_MAIN.txt", ctx_file)


class ClmManager:
    """CLM's context loop, driven by Codex's requests instead of its own LM calls."""

    def __init__(self, ctx_dir: Path, *, budget_tokens: int, log=None, require_tiktoken: bool = True):
        self.c = _clm(require_tiktoken)
        self.ctx_dir = Path(ctx_dir)
        self.ctx_dir.mkdir(parents=True, exist_ok=True)
        self.ctx_file = str(self.ctx_dir / "LIVE_CTX_MAIN.txt")
        hint = (
            f"Compact {self.ctx_file} by locating stale regions with code (match a turn by its "
            "[[CTX_TURN i ...]] header or a block by short start/end anchors) and replacing "
            "them with summaries — do not retype the text you remove. Compact settled spans; "
            "keep anything you have not finished using."
        )
        self.budget = self.c.BudgetController(
            budget_tokens, reserve_tokens=RESERVE_TOKENS, nudge_ratios=NUDGE_RATIOS,
            persistent_nudge_ratio="adaptive", persistent_nudge_obs_mult=2.0,
            max_num_retry_on_limit=MAX_RETRY_ON_LIMIT, retry_edit_margin_tokens=RETRY_EDIT_MARGIN,
            protect_prefix=PROTECT, compaction_hint=hint)
        ns = SimpleNamespace(_CTX_DIR=str(self.ctx_dir), _CTX_FILE=self.ctx_file, _STATE_DIR=str(self.ctx_dir))
        self.env = self.c.ContextEnv(
            paths=self.c.Paths(ns), budget=self.budget, protect=PROTECT, persistent_bash=False,
            observation_max_chars=OBSERVATION_MAX_CHARS,
            obs_cfg={"head_chars": OBS_HEAD_TAIL, "tail_chars": OBS_HEAD_TAIL,
                     "too_long_hint": _yaml_block(_prompts(), "too_long_hint")},
            allow_edit_growth=True, context_budget_tokens=budget_tokens)
        self.protect = PROTECT
        self.msgs: list[dict] = []
        self.seen: Counter = Counter()
        self.rendered: str | None = None
        self.ledger_index: int | None = None
        self.rolled_back_cmds: list[str] = []
        self.stopped = False
        self.lock = threading.Lock()
        self.sent: dict[int, list[dict]] = {}
        self.events: list[dict] = []
        self.log = log

    # -- CLM messages <-> Responses items ---------------------------------------------------
    @staticmethod
    def _assistant(items: list[dict]) -> dict:
        texts = [I.content_text(it.get("content")) for it in items if I.is_assistant_message(it)]
        calls = [{"id": it.get("call_id"), "type": "function",
                  "function": {"name": I.call_name(it), "arguments": I.call_args(it)}}
                 for it in items if I.is_call(it)]
        m = {"role": "assistant", "content": "\n".join(t for t in texts if t), "_items": items}
        if calls:
            m["tool_calls"] = calls
        return m

    def to_input(self) -> list[dict]:
        out: list[dict] = []
        for i, m in enumerate(self.msgs):
            its = m.get("_items")
            if i < PROTECT and its is not None:
                out.extend(its)
            elif its is not None and m["role"] == "tool":
                out.extend(I.with_output_text(it, m["content"]) for it in its)
            elif its is not None:
                out.extend(its)
            elif m["role"] == "assistant":
                out.append(I.assistant_message(m.get("content") or ""))
            else:
                out.append(I.user_message(m.get("content") or ""))
        return I.sanitize_pairs(out)

    # -- the per-request loop ---------------------------------------------------------------
    def transform(self, req: dict, ctx: dict) -> dict | None:
        inp = req.get("input")
        if not isinstance(inp, list):
            return None
        with self.lock:
            if self.stopped:
                return {SYNTHETIC: STOP_TEXT, "model": req.get("model")}
            fresh, self.seen = I.new_items(inp, self.seen)
            if not self.msgs:
                self._init_prefix(fresh)
            else:
                self._absorb(fresh)
            dec = self.budget.evaluate(self.msgs)
            self.msgs.extend(dec.messages)
            ev = {"n": ctx.get("n"), "tokens": dec.token_count, "action": dec.action, **(dec.log or {})}
            if dec.action == "rollback":
                dropped, after = self.budget.rollback_to_margin(self.msgs, protect=self.protect)
                self._note_rollback(dropped, after)
                ev.update(rolled_back=len(dropped), tokens_after=after)
            if dec.action == "stop":
                self.stopped = True
                self.events.append(ev)
                return {SYNTHETIC: STOP_TEXT, "model": req.get("model")}
            self.events.append(ev)
            new_input = self.to_input()
            self.sent[ctx.get("n")] = [dict(m) for m in self.msgs]
            self.rendered = self.c.render_editable(self.msgs, protect=self.protect)
            Path(self.ctx_file).write_text(self.rendered, encoding="utf-8")
        out = dict(req)
        out["input"] = new_input
        return out

    def on_response(self, n: int, req: dict | None, status: int, usage: dict | None) -> None:
        with self.lock:
            sent = self.sent.pop(n, None)
            if sent and usage and usage.get("input_tokens"):
                self.budget.calibrate({"usage": {"prompt_tokens": int(usage["input_tokens"])}}, sent)

    def _init_prefix(self, items: list[dict]) -> None:
        """The first request is Codex's prefix: everything up to and including the task."""
        task_i = max((i for i, it in enumerate(items) if it.get("type") == "message" and it.get("role") == "user"
                      and not I.content_text(it.get("content")).lstrip().startswith("<")), default=len(items) - 1)
        head, task, rest = items[:task_i], items[task_i:task_i + 1], items[task_i + 1:]
        self.msgs = [{"role": "system", "content": "\n".join(I.item_text(it) for it in head), "_items": head},
                     {"role": "user", "content": "\n".join(I.item_text(it) for it in task), "_items": task}]
        self._absorb(rest)

    def _absorb(self, fresh: list[dict]) -> None:
        """CLM's ContextEnv.step, after the command ran: reconcile the mirror, then append the
        assistant turn and the readout-annotated tool result."""
        note, changed = self._reconcile(fresh)
        pending: list[dict] = []
        for it in fresh:
            if I.is_assistant_message(it) or I.is_call(it):
                pending.append(it)
                continue
            if pending:
                self.msgs.append(self._assistant(pending))
                pending = []
            if I.is_output(it):
                content = self._tool_content(it, note)
                note = ""
                self.msgs.append({"role": "tool", "tool_call_id": it.get("call_id"), "content": content,
                                  "_items": [it]})
            else:
                self.msgs.append({"role": "user", "content": I.item_text(it), "_items": [it]})
        if pending:
            self.msgs.append(self._assistant(pending))

    def _reconcile(self, fresh: list[dict]) -> tuple[str, bool]:
        if self.rendered is None:
            return "", False
        try:
            read_back = Path(self.ctx_file).read_text(encoding="utf-8", errors="replace")
        except OSError:
            read_back = None
        before = self.c.tk.count_tokens(self.msgs)[0]
        limit = self.budget.strict_target or 0
        if read_back is not None and read_back.strip() != self.rendered.strip():
            edit_rec = {"edit": "none", "before": before, "after": before,
                        "prefix": self.c.tk.count_tokens(self.msgs[:self.protect])[0]}
            self.env.protect = self.protect
            note, changed = self.env._apply_edit(self.msgs, self.rendered, read_back, before, limit, edit_rec)
            self.events.append({"edit": "applied" if changed else "rejected", **edit_rec})
            if changed and self.ledger_index is not None:
                self.ledger_index = None if self.ledger_index >= len(self.msgs) else self.ledger_index
            return note, changed
        cmds = " ".join(I.call_args(it) for it in fresh if I.is_call(it))
        if "LIVE_CTX_MAIN" in cmds or str(self.ctx_dir) in cmds:
            outs = " ".join(I.output_text(it) for it in fresh if I.is_output(it))
            m = re.search(r"(?:Exit code|exit_code)[:=]\s*(-?\d+)", outs)
            rc = int(m.group(1)) if m else 0
            if rc != 0:
                return (f"\n[LIVE_CTX_MAIN.txt: NO change — your command exited "
                        f"{rc} (see error above), so nothing was compacted "
                        f"(still ~{before} tokens).]"), False
            return (f"\n[LIVE_CTX_MAIN.txt: NO change — your edit matched nothing, so "
                    f"context is still ~{before} tokens. Match text you have already "
                    f"seen, or target the real turn headers, which look like "
                    f"`[[CTX_TURN 12 role=assistant]]` (turn index first, then role).]"), False
        return "", False

    def _tool_content(self, it: dict, note: str) -> str:
        output = I.output_text(it).rstrip()
        block = self.env.truncate_observation(output) if output else "(no output)"
        shown = list(self.msgs)
        block = self.budget.cap_newest_output(shown, block)
        tokens_now = self.budget.count(shown + [{"role": "tool", "content": block}])
        limit = self.budget.strict_target or 0
        over = "" if tokens_now <= limit else f" — OVER; compact {self.ctx_file} now"
        return block + f"\n[context: ~{tokens_now}/{limit} tokens{over}]" + note

    def _note_rollback(self, dropped: list[dict], after: int) -> None:
        """ClmAgent._note_rollback: a ledger pinned after the protected prefix names the
        commands whose output overflowed, so the model does not re-run them."""
        for m in dropped:
            for tc in m.get("tool_calls") or []:
                raw = (tc.get("function") or {}).get("arguments") or ""
                try:
                    cmd = json.loads(raw).get("command", "") if raw.strip().startswith("{") else raw
                except (ValueError, AttributeError):
                    cmd = raw
                if isinstance(cmd, list):
                    cmd = " ".join(map(str, cmd))
                cmd = " ".join(str(cmd).split())[:70]
                if cmd and cmd not in self.rolled_back_cmds:
                    self.rolled_back_cmds.append(cmd)
        del self.rolled_back_cmds[:-5]
        content = self.budget.rollback_message(len(dropped), after, self.rolled_back_cmds)
        if self.ledger_index is None or self.ledger_index >= len(self.msgs) or \
                self.msgs[self.ledger_index].get("_ledger") is not True:
            self.ledger_index = self.protect
            self.msgs.insert(self.protect, {"role": "user", "content": content, "_ledger": True})
            self.protect += 1
            self.budget.protect_prefix = self.protect
            self.env.protect = self.protect
        else:
            self.msgs[self.ledger_index]["content"] = content

    def stats(self) -> dict:
        b, e = self.budget, self.env
        return {"n_nudges": b.n_nudges, "n_retry_on_limit": b.n_retry_on_limit,
                "n_turns_rolled_back": b.n_turns_rolled_back, "budget_finalized": b.finalized,
                "stopped_over_budget": self.stopped, "tok_ratio": round(b.tok_ratio, 4),
                "n_ctx_syncs": e.n_ctx_syncs, "n_ctx_syncs_real": e.n_ctx_syncs_real,
                "n_ctx_grew": e.n_ctx_grew, "n_ctx_rejected": e.n_ctx_rejected,
                "final_tokens": b.count(self.msgs) if self.msgs else 0, "turns": len(self.msgs)}


class ClmLayer(Layer):
    name = "codex+clm"
    runner = "codexrun+clm"
    compaction = "CLM (model-edited context file, CLM budget controller); Codex compaction off"

    def __init__(self, login: Path | None = None):
        self.login = Path(login or Path.home() / ".codex" / "auth.json").expanduser()
        self.proxy: BaselineProxy | None = None
        self.mgr: ClmManager | None = None
        self.run_dir: Path | None = None

    def configure(self, conf: dict, *, home: Path, run_dir: Path, workspace: Path) -> None:
        self.run_dir = run_dir
        budget = int(conf["model_context_window"])
        # A path without spaces outside the workspace (the project path has spaces), unique per run.
        ctx_dir = Path("/tmp") / f"clm-{re.sub(r'[^A-Za-z0-9_.-]', '_', run_dir.name)}"
        self.mgr = ClmManager(ctx_dir, budget_tokens=budget)
        self.proxy = BaselineProxy(run_dir / "requests", self.login, transform=self.mgr.transform,
                                   on_response=self.mgr.on_response)
        base_url = self.proxy.start()
        conf["model_provider"] = "baseline"
        conf.setdefault("model_providers", {})["baseline"] = {
            "name": "baseline", "base_url": base_url, "env_key": "BASELINE_PROXY_KEY", "wire_api": "responses"}
        conf["model_auto_compact_token_limit"] = NO_COMPACTION
        conf.setdefault("sandbox_workspace_write", {})["writable_roots"] = [str(ctx_dir)]
        strict = self.mgr.budget.strict_target
        conf["developer_instructions"] = clm_instructions(self.mgr.ctx_file, f"{strict} tokens")

    def env(self) -> dict:
        return {"BASELINE_PROXY_KEY": "local"}

    def stop(self) -> None:
        if self.proxy:
            self.proxy.stop()
        if self.mgr and self.run_dir:
            out = self.run_dir / "clm"
            out.mkdir(exist_ok=True)
            f = Path(self.mgr.ctx_file)
            if f.exists():
                shutil.copy2(f, out / "LIVE_CTX_MAIN.final.txt")
            (out / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in self.mgr.events))
            (out / "final_context.json").write_text(json.dumps(
                [{k: v for k, v in m.items() if k != "_items"} for m in self.mgr.msgs], indent=1, default=str))
            shutil.rmtree(self.mgr.ctx_dir, ignore_errors=True)
            try:
                self.mgr.env.host_mirror.unlink(missing_ok=True)
            except OSError:
                pass

    def record(self) -> dict:
        p = self.proxy
        return {"method": "clm", "release": f"facebookresearch/context-language-models@{CLM_COMMIT}",
                "settings": {"budget_tokens": self.mgr.budget.budget if self.mgr else None,
                             "reserve_tokens": RESERVE_TOKENS, "nudge_ratios": NUDGE_RATIOS,
                             "persistent_nudge": "adaptive", "max_num_retry_on_limit": MAX_RETRY_ON_LIMIT,
                             "observation_max_chars": OBSERVATION_MAX_CHARS, "edit_gate": "fit",
                             "token_counter": "tiktoken:o200k_base, calibrated to provider input tokens"},
                "stats": self.mgr.stats() if self.mgr else None,
                "proxy_usage": p.usage_total if p else None, "synthetic_final": p.n_synthetic if p else 0,
                "last_quota": p.last_quota if p else None}
