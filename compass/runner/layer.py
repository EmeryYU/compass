"""The COMPASS context-management layer on top of codexrun (bench/codexrun/layer.py).

Modes:
  passthrough  only the model proxy (local compaction with Codex's default prompt); no extra
               tools or instructions. Verifies the seam; also C7's "passthrough" gate.
  base         + the ADAPT-equivalent base (P2): full-result store with a tool relay, the context
               tools (ls/ref/save/declare_objective/budget), developer instructions, the COMPASS
               compaction prompt, hooks (time notices, post-compaction digest, stop logging),
               and an answer view written on timeout. Equals `full --ablate epistemic,budget`.
  full         + C1 epistemic cells (mark/gaps, design in declare_objective, invariant checks,
               annotated answer view, and the structure design at run start: one model call
               through the proxy, compass/epistemic/design.py) + C4 budget-aware finalization
               (budget() with coverage, yield and a recommendation; converge/finalize notices;
               the stop gate).

Ablations (--ablate a,b): epistemic (C1 off), budget (C4 off: no recommendation, notices or stop
gate), stopgate (only the stop gate off), anytime (no answer view at timeout), autodesign (no
structure design at run start: the agent may still declare one, as in the version frozen for E2).

Standalone request management: `--mode passthrough --enable evict,block` runs only the model proxy
with the two request rewrites below. Evicted requests are kept as text files in
<run>/compass/requests_text/ and the block names those files; there is no store, no tool and no
added instruction. One model call per evicted request quotes its standing rules, as in full mode.
`--enable evict,block,index`: the same call also lists the names the request introduces (flags, files,
fields, terms), and the list of earlier requests shows them after each title. Why (EvoCode data13,
RM-48, 2026-11-27): in turn 9 the agent needed a case defined in request 3, re-read requests 6-8, and
could not tell from the title "Deterministic Audit Log" that request 3 was the one.

Opt-in components (--enable a,b): evict (the requests of turns that have ended are replaced in the
window by a pointer to their stored text; compass/runner/evict.py). Off by default, so runs
without the flag are the method as evaluated before.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

from bench.codexrun.layer import Layer

from .proxy import ModelProxy

COMPASS = Path(__file__).resolve().parents[1]
PROMPTS = COMPASS / "prompts"


class CompassLayer(Layer):
    runner = "compass"
    compaction = "local (COMPASS model proxy as provider)"

    def __init__(self, mode: str = "base", login: Path | None = None, ablate: set[str] | None = None,
                 task: str | None = None, model: str | None = None, enable: set[str] | None = None,
                 prompts: list[str] | None = None):
        assert mode in ("passthrough", "base", "full")
        unknown = set(enable or ()) - {"evict", "rules", "block", "index"}
        assert "index" not in set(enable or ()) or "block" in enable, "--enable index needs block"
        assert not unknown, f"unknown --enable component(s): {sorted(unknown)}"
        assert not ({"rules", "block"} & set(enable or ())) or "evict" in enable, "--enable rules/block needs evict"
        assert not {"rules", "block"} <= set(enable or ()), "--enable takes rules or block, not both"
        # Standalone request management: mode passthrough with evict,block. Nothing of COMPASS but the
        # model proxy runs; evicted requests are kept as text files (no store, no tools, no instructions).
        assert mode != "passthrough" or not enable or set(enable) in ({"evict", "block"}, {"evict", "block", "index"}), \
            "mode passthrough takes --enable evict,block[,index] or nothing"
        self.enable = set(enable or ())
        self.prompts = list(prompts or ([task] if task else []))
        self._evict_lock = threading.Lock()
        self._evicted: set[int] = set()
        self._evict_requests = 0
        self._rules: dict[int, list[str]] = {}      # request index -> standing rules kept in its pointer
        self._rules_log: list[dict] = []
        self._defines: dict[int, str] = {}          # request index -> names it introduces (`index`)
        self._rules_failed: dict[int, int] = {}     # request index -> failed extraction calls
        self._current = 0                           # index of the latest request seen in a model request
        self._block_requests = 0
        self._base_url: str | None = None
        self._complete = None                       # tests replace the model call
        self.mode = mode
        self.name = f"compass-{mode}"
        self.login = Path(login or Path.home() / ".codex" / "auth.json").expanduser()
        self.ablate = set(ablate or ()) | ({"epistemic", "budget"} if mode == "base" else set())
        self.proxy: ModelProxy | None = None
        self.state_dir: Path | None = None
        self.run_dir: Path | None = None
        self.task, self.model = task, model
        self.server_names: list[str] = []
        self.design: dict | None = None

    # -- before config --------------------------------------------------------------------
    def transform_servers(self, servers: dict, *, run_dir: Path, workspace: Path) -> dict:
        self.run_dir = run_dir
        self.server_names = sorted(servers)
        self.state_dir = run_dir / "compass"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        (self.state_dir / "config.json").write_text(json.dumps(
            {"mode": self.mode, "ablate": sorted(self.ablate), "enable": sorted(self.enable), "policy": {}},
            indent=1))
        if self.mode == "passthrough":
            return servers
        # Create the store (WAL mode, schema) once, before Codex starts every tool relay at once.
        from compass.store.store import Store
        Store(self.state_dir).db.close()
        from compass.mcp import wiring
        return wiring.wrap_servers(servers, state_dir=self.state_dir, workspace=workspace)

    # -- config ---------------------------------------------------------------------------
    def configure(self, conf: dict, *, home: Path, run_dir: Path, workspace: Path) -> None:
        self.proxy = ModelProxy(run_dir / "requests", self.login,
                                transform=self._transform if (self.mode != "passthrough" or self.enable) else None)
        base_url = self._base_url = self.proxy.start()
        self.model = self.model or conf.get("model")
        conf["model_provider"] = "compass"
        conf.setdefault("model_providers", {})["compass"] = {
            "name": "compass", "base_url": base_url, "env_key": "COMPASS_PROXY_KEY", "wire_api": "responses"}
        if self.mode == "passthrough":
            return
        parts = [(PROMPTS / "instruction.md").read_text()]
        if "epistemic" not in self.ablate:
            parts.append((PROMPTS / "instruction_epistemic.md").read_text())
            if "autodesign" not in self.ablate and self.task and self.state_dir:
                from compass.epistemic import design
                self.design = design.run(self.state_dir, workspace, base_url=base_url,
                                         model=self.model or conf.get("model"), task=self.task,
                                         servers=self.server_names)
                if self.design.get("instructions"):
                    parts.append(self.design["instructions"])
        if "budget" not in self.ablate:
            parts.append((PROMPTS / "instruction_budget.md").read_text())
        conf["developer_instructions"] = "\n".join(parts)
        conf["compact_prompt"] = (PROMPTS / "compact.md").read_text()
        if self.state_dir and conf.get("model_context_window"):  # the post-compaction notice sizes its advice
            cfg_path = self.state_dir / "config.json"
            cfg = json.loads(cfg_path.read_text()) if cfg_path.exists() else {}
            cfg["context_window"] = int(conf["model_context_window"])
            cfg_path.write_text(json.dumps(cfg, indent=1))
        conf["features"]["hooks"] = True
        from compass.hooks import config as hooks_config
        home.mkdir(parents=True, exist_ok=True)
        hooks_config.write_hooks(home, state_dir=self.state_dir, python=sys.executable, ablate=self.ablate)

    def env(self) -> dict:
        return {"COMPASS_PROXY_KEY": "local"}

    def exec_args(self) -> list[str]:
        return [] if self.mode == "passthrough" else ["--dangerously-bypass-hook-trust"]

    def start(self, *, run_dir: Path, workspace: Path, deadline: float) -> None:
        if self.state_dir:
            (self.state_dir / "budget.json").write_text(json.dumps(
                {"started": time.time(), "deadline": deadline, "workspace": str(workspace)}))

    def stop(self) -> None:
        if self.proxy:
            self.proxy.stop()

    def fallback_answer(self, *, run_dir: Path, workspace: Path, status: str) -> str | None:
        if self.mode == "passthrough" or "anytime" in self.ablate:
            return None
        from compass.structures.answer_view import render
        return render(workspace, self.state_dir, annotate="epistemic" not in self.ablate)

    def record(self) -> dict:
        p = self.proxy
        d = self.design
        return {"mode": self.mode, "ablate": sorted(self.ablate), "enable": sorted(self.enable),
                "evict": {"requests_rewritten": self._evict_requests,
                          "requests_evicted": [k + 1 for k in sorted(self._evicted)],
                          **({"rules": {str(k + 1): v for k, v in sorted(self._rules.items())},
                              "rules_calls": self._rules_log,
                              "kept_in_full": [k + 1 for k, n in sorted(self._rules_failed.items())
                                               if k not in self._rules]}
                             if self._wants_rules else {}),
                          **({"requests_with_block": self._block_requests} if "block" in self.enable else {})}
                if "evict" in self.enable else None,
                "proxy_usage": p.usage_total if p else None, "last_quota": p.last_quota if p else None,
                "design": None if d is None else {
                    "ok": d.get("ok"), "latency_s": d.get("latency_s"), "usage": d.get("usage"),
                    "written": d.get("written"), "error": d.get("error"),
                    "requirements": len((d.get("design") or {}).get("requirements") or [])}}

    # -- context hook on every model request ------------------------------------------------
    @property
    def _wants_rules(self) -> bool:
        return bool({"rules", "block"} & self.enable)

    def _transform(self, req: dict, ctx: dict) -> dict | None:
        """Base mode leaves requests unchanged; components that rewrite the working context attach
        here. `evict`: earlier requests of the run are replaced by a pointer to their stored text.
        `rules`: the pointer keeps the sentences of the request that stay in force. `block`: those
        sentences and the list of earlier requests go into one block in every model request, so
        they do not depend on Codex still sending the evicted message."""
        if "evict" not in self.enable or not self.state_dir:
            return None
        from . import evict
        files = self.state_dir / "requests_text" if self.mode == "passthrough" else None
        found, current = evict.locate(req, self.prompts)
        with self._evict_lock:
            if "block" in self.enable:
                if not isinstance(req.get("input"), list):
                    return None
                # Codex may have dropped every earlier request from its history; the turn is still known
                current = self._current = max(self._current, current or 0)
                old = list(range(current))
            else:
                old = sorted({k for _, k in found if k < current}) if found else []
            if not old:
                return None
            fresh = [k for k in old if k not in self._evicted]
            if fresh:                 # store the text before the first request that no longer carries it
                from compass.store.store import Store
                if self._wants_rules:
                    for k in fresh:
                        self._extract_rules(k)
                done = [k for k in fresh if not self._wants_rules or k in self._rules]
                if done and files:
                    files.mkdir(parents=True, exist_ok=True)
                    for k in done:
                        (files / f"r{k + 1}.md").write_text(self.prompts[k])
                    self._evicted.update(done)
                elif done:
                    store = Store(self.state_dir)
                    for k in done:
                        store.put_request(k + 1, self.prompts[k], self._rules.get(k))
                    store.db.close()
                    self._evicted.update(done)
            keep = {k for k in old if k not in self._evicted}
            if "block" in self.enable:
                new_req, _ = evict.evict(req, self.prompts, None, keep, short=True, files=files)
                text = evict.block(self.prompts, current, self._rules, keep, files=files, defines=self._defines)
                if text:
                    new_req = evict.insert_block(new_req or req, text)
                    self._block_requests += 1
            else:
                new_req, _ = evict.evict(req, self.prompts, self._rules, keep)
            if new_req is not None:
                self._evict_requests += 1
        return new_req

    def _extract_rules(self, k: int) -> None:
        """Standing rules of request k, once. A request whose call failed stays in the window in full."""
        from . import standing
        if k in self._rules or self._rules_failed.get(k, 0) >= standing.ATTEMPTS:
            return
        entry: dict = {"request": k + 1, "t": time.time()}
        try:
            res = standing.extract(self.prompts[k], base_url=self._base_url, model=self.model,
                                   complete=self._complete, defines="index" in self.enable)
            self._rules[k] = res["rules"]
            if res.get("defines"):
                self._defines[k] = res["defines"]
            entry.update(ok=True, defines=res.get("defines"), rules=len(res["rules"]), returned=res["returned"], notes=res["notes"],
                         latency_s=res["latency_s"], usage=res["usage"])
        except Exception as e:
            self._rules_failed[k] = self._rules_failed.get(k, 0) + 1
            entry.update(ok=False, error=repr(e)[:500])
        self._rules_log.append(entry)
