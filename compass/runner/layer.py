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

Request management is opt-in. `--enable evict,block` archives older requests and sends their
standing rules with each model request. In passthrough mode the archive uses text files instead
of the store. Add `index` to include the names each archived request introduced.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

from bench.codexrun.layer import Layer

from . import evict, standing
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
        enabled = set(enable or ())
        unknown = enabled - {"evict", "rules", "block", "index"}
        assert "index" not in enabled or "block" in enabled, "--enable index needs block"
        assert not unknown, f"unknown --enable component(s): {sorted(unknown)}"
        assert not ({"rules", "block"} & enabled) or "evict" in enabled, "--enable rules/block needs evict"
        assert not {"rules", "block"} <= enabled, "--enable takes rules or block, not both"
        if mode == "passthrough" and enabled:
            assert enabled - {"index"} == {"evict", "block"}, "mode passthrough takes --enable evict,block[,index] or nothing"
        self.enable = enabled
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
                "evict": self._eviction_record(),
                "proxy_usage": p.usage_total if p else None, "last_quota": p.last_quota if p else None,
                "design": None if d is None else {
                    "ok": d.get("ok"), "latency_s": d.get("latency_s"), "usage": d.get("usage"),
                    "written": d.get("written"), "error": d.get("error"),
                    "requirements": len((d.get("design") or {}).get("requirements") or [])}}

    def _eviction_record(self) -> dict | None:
        if "evict" not in self.enable:
            return None
        record = {
            "requests_rewritten": self._evict_requests,
            "requests_evicted": [index + 1 for index in sorted(self._evicted)],
        }
        if self._wants_rules:
            record["rules"] = {str(index + 1): rules for index, rules in sorted(self._rules.items())}
            record["rules_calls"] = self._rules_log
            record["kept_in_full"] = [index + 1 for index in sorted(self._rules_failed) if index not in self._rules]
        if "block" in self.enable:
            record["requests_with_block"] = self._block_requests
        return record

    @property
    def _wants_rules(self) -> bool:
        return bool({"rules", "block"} & self.enable)

    def _transform(self, req: dict, ctx: dict) -> dict | None:
        """Archive completed requests before replacing them in the model input."""
        if "evict" not in self.enable or not self.state_dir:
            return None
        files = self.state_dir / "requests_text" if self.mode == "passthrough" else None
        located = evict.locate(req, self.prompts)
        messages, current = located
        use_block = "block" in self.enable
        with self._evict_lock:
            if use_block:
                if not isinstance(req.get("input"), list):
                    return None
                # Compaction can drop earlier prompts, so keep the latest turn seen by the proxy.
                self._current = max(self._current, current or 0)
                completed = range(self._current)
            else:
                completed = sorted({index for _, index in messages if index < current}) if current is not None else []
            if not completed:
                return None

            self._archive_requests([index for index in completed if index not in self._evicted], files)
            keep = set(completed) - self._evicted
            new_req, _ = evict.evict(req, self.prompts, self._rules, keep, short=use_block, files=files, located=located)
            if use_block:
                text = evict.block(self.prompts, self._current, self._rules, keep, files=files, defines=self._defines)
                if text:
                    new_req = evict.insert_block(new_req or req, text)
                    self._block_requests += 1
            if new_req is not None:
                self._evict_requests += 1
        return new_req

    def _archive_requests(self, indices: list[int], files: Path | None) -> None:
        if self._wants_rules:
            for index in indices:
                self._extract_rules(index)
            indices = [index for index in indices if index in self._rules]
        if not indices:
            return

        if files is not None:
            files.mkdir(parents=True, exist_ok=True)
            for index in indices:
                (files / evict.request_filename(index)).write_text(self.prompts[index])
        else:
            from compass.store.store import Store
            store = Store(self.state_dir)
            try:
                for index in indices:
                    store.put_request(index + 1, self.prompts[index], self._rules.get(index))
            finally:
                store.db.close()
        self._evicted.update(indices)

    def _extract_rules(self, k: int) -> None:
        """Retry once on a later model request. The archive waits for a successful result."""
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
