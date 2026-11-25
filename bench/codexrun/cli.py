"""codexrun: one task on production Codex (the official Codex CLI 0.159.0, unmodified).

  python3 -m bench.codexrun run --model gpt-6-luna --context-window 48000 \
      --prompt "…" --seed my_task/ --mcp-servers tools.json --wall-clock-s 3600 --runs-root runs

Flags follow `ours run` where they mean the same thing, so the two runners are interchangeable
in the benchmark harness. The run folder has the same layout and run.json/trace/ schema.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config as cfgmod
from . import driver, record
from .layer import Layer

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent.parent
DEFAULT_CODEX = PROJECT / "vendor" / "codex-0.159.0" / "aarch64-apple-darwin" / "bin" / "codex"
# codex-rs/models-manager/models.json at tag rust-v0.159.0: the model list Codex 0.159 ships with.
BUNDLED_MODELS = PROJECT / "vendor" / "codex-0.159.0" / "models.json"
EXPECTED_VERSION = "codex-cli 0.159.0"
HARNESS_NAME = "codex-production"
MAX_CONTINUES = 3
FINALIZE_MESSAGE = ("Time is up for this task. Give your final answer now, in the format the task asks for, "
                    "from what you have. State plainly anything that is missing; do not start new work.")
# Equal-budget control `codex+recheck` (E2_REPORT.md, E2g): after the task's turns, the same fixed message
# is sent again and again until the run has used a target number of input tokens.
RECHECK_MESSAGE = ("Before you finish, check your work again. Go through every requirement in the original task "
                   "one by one, and verify each against the actual files, data or system state you produced, not "
                   "your memory of them. Fix anything that is wrong, missing or incomplete. Then give your final "
                   "answer in the form the task asks for.")
RECHECK_MIN_LEFT_S = 300  # no new re-check turn with less than this much wall clock left


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def catalog_sha256(path: Path) -> str:
    """Hash of the catalog's content (canonical JSON), comparable across runners: the same for
    codexrun and `ours` exactly when Codex was handed identical model info."""
    canon = json.dumps(json.loads(Path(path).read_text()), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def source_digest() -> str:
    h = hashlib.sha256()
    for p in sorted(HERE.glob("*.py")):
        h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()[:16]


def parse(argv):
    ap = argparse.ArgumentParser(prog="codexrun")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run one task")
    r.add_argument("--model", required=True)
    r.add_argument("--context-window", type=int, required=True, help="tokens")
    r.add_argument("--reasoning-effort", default="medium")
    r.add_argument("--lane", choices=["subscription"], default="subscription")
    r.add_argument("--prompt", required=True, help="the task, as the user's message")
    r.add_argument("--follow-up", action="append", default=[],
                   help="a later user message in the same session (repeatable)")
    r.add_argument("--task", default="task", help="the task id, which starts the run id")
    r.add_argument("--seed", type=Path, help="a directory copied into the workspace")
    r.add_argument("--mcp-servers", type=Path, help="JSON {name: {command, args, env, ...}}")
    r.add_argument("--wall-clock-s", type=float, default=3600.0)
    r.add_argument("--runs-root", type=Path, default=Path("runs"))
    r.add_argument("--model-info", type=Path,
                   help="model info passed as model_catalog_json (default: model_info/<model>.json from "
                        "`ours fetch-model`, which matches what stock `ours` uses); also accepts Codex's "
                        "bundled list, vendor/codex-0.159.0/models.json")
    r.add_argument("--codex-bin", type=Path, default=DEFAULT_CODEX)
    r.add_argument("--codex-login", type=Path, default=Path.home() / ".codex" / "auth.json")
    r.add_argument("--no-relay", action="store_true", help="do not log full MCP results")
    r.add_argument("--no-continue", action="store_true",
                   help="do not resume with 'continue' when a turn ends with a question")
    r.add_argument("--enable-multi-agent", action="store_true", help="fairness control codex+multiagent")
    r.add_argument("--no-code-only", action="store_true", help="optional baseline codex-nocode")
    r.add_argument("--no-pin", action="store_true",
                   help="pass the model info unpinned (default: pin it exactly as the ADAPT runner does)")
    r.add_argument("--snapshot-every-s", type=float, default=30.0)
    r.add_argument("--timeout-grace-s", type=float, default=0.0,
                   help="anytime shell: after a timeout, resume once for up to this long and ask for the final answer")
    r.add_argument("--recheck-target-input-tokens", type=int, default=0,
                   help="equal-budget control: after the task's turns, resume with RECHECK_MESSAGE until the run "
                        "has used this many input tokens (0: off)")
    r.add_argument("--recheck-max", type=int, default=8, help="at most this many re-check turns")
    f = sub.add_parser("fetch-model-info",
                       help="freeze the model info that the official Codex itself fetches for this login")
    f.add_argument("slug")
    f.add_argument("--out", type=Path, required=True)
    f.add_argument("--codex-bin", type=Path, default=DEFAULT_CODEX)
    f.add_argument("--codex-login", type=Path, default=Path.home() / ".codex" / "auth.json")
    return ap.parse_args(argv)


def fetch_model_info(a) -> int:
    """Production model info = what Codex 0.159 caches after fetching /models in a fresh
    CODEX_HOME with this ChatGPT login (it can differ from `ours fetch-model`, e.g. shell_type)."""
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        os.symlink(a.codex_login.expanduser(), home / "auth.json")
        (home / "config.toml").write_text('cli_auth_credentials_store = "file"\ncheck_for_update_on_startup = false\n')
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CODEX_", "OPENAI_"))}
        env["CODEX_HOME"] = str(home)
        subprocess.run([str(a.codex_bin), "debug", "models"], env=env, capture_output=True, timeout=120)
        cache = json.loads((home / "models_cache.json").read_text())
    info = next((m for m in cache["models"] if m.get("slug") == a.slug), None)
    if info is None:
        raise SystemExit(f"codexrun: {a.slug} not in the fetched model list")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps({"source": {"how": "fetched by the official Codex CLI itself (codex debug models, "
                                                   "fresh CODEX_HOME, ChatGPT login)",
                                            "client_version": cache.get("client_version"),
                                            "fetched_at": cache.get("fetched_at"), "etag": cache.get("etag")},
                                 "model_info": info}, indent=1))
    print(f"wrote {a.out}")
    return 0


def LOGIN_SHELL() -> bool:
    """CODEXRUN_LOGIN_SHELL=0 (set by an adapter through Prepared.env) runs shell commands without
    the user's login profile. Default: Codex's own default, a login shell."""
    return os.environ.get("CODEXRUN_LOGIN_SHELL", "1") != "0"


def run(a, layer: Layer | None = None) -> int:
    layer = layer or Layer()
    codex = a.codex_bin.resolve()
    version = os.popen(f'"{codex}" --version').read().strip()
    if version != EXPECTED_VERSION:
        raise SystemExit(f"codexrun: {codex} reports {version!r}, expected {EXPECTED_VERSION!r}")
    # Default: model_info/<model>.json, the backend-served info (`ours fetch-model`). Stock `ours`
    # run without --model-info-dir uses the backend-served entry too, so, pinned the same way, the
    # catalogs are byte-identical. run.json records the catalog's sha256 to catch backend drift.
    model_info = a.model_info or (PROJECT / "model_info" / f"{a.model}.json")
    if not model_info.exists():
        raise SystemExit(f"codexrun: no model info at {model_info}; run "
                         f"`ours fetch-model {a.model} --out {model_info}`")

    started = time.time()
    run_id = f"{a.task}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{secrets.token_hex(2)}"
    rd = (a.runs_root / run_id).resolve()
    ws, harness, trace_dir, result = rd / "workspace", rd / "harness", rd / "trace", rd / "result"
    for d in (ws, harness, trace_dir, result):
        d.mkdir(parents=True, exist_ok=True)
    if a.seed:
        shutil.copytree(a.seed, ws, dirs_exist_ok=True)

    servers = json.loads(a.mcp_servers.read_text()) if a.mcp_servers else {}
    servers = layer.transform_servers(servers, run_dir=rd, workspace=ws)
    relay = None if a.no_relay else [sys.executable, "-I", str(HERE / "mcp_log_relay.py")]
    home = harness / "codex_home"
    catalog = cfgmod.model_catalog(model_info, slug=a.model, context_window=a.context_window, pin=not a.no_pin,
                                   no_code_only=a.no_code_only)
    conf = cfgmod.build_config(model=a.model, reasoning_effort=a.reasoning_effort,
                               context_window=a.context_window, catalog_path=home / "model_catalog.json",
                               workspace=ws, mcp_servers=servers, relay_cmd=relay,
                               relay_log_dir=harness / "mcp_log", enable_multi_agent=a.enable_multi_agent,
                               login_shell=LOGIN_SHELL())
    layer.configure(conf, home=home, run_dir=rd, workspace=ws)
    cfgmod.prepare_codex_home(home, login=a.codex_login.expanduser(), config=conf, catalog=catalog)

    env = {k: v for k, v in os.environ.items() if not k.startswith(("CODEX_", "OPENAI_"))}
    env.update(CODEX_HOME=str(home), CODEX_MANAGED_BY_NPM="1")
    # The workspace has no .git of its own, so git would climb to whatever repository encloses the
    # project (here, the whole ~/Desktop, which is a repository). Stop discovery at the run folder:
    # `git status` in the workspace then reports "not a git repository" instead of reaching
    # someone's unrelated files. The workspace snapshots use an explicit GIT_DIR and are unaffected.
    env.update(GIT_CEILING_DIRECTORIES=str(rd))
    env.update(layer.env())
    common = ["--json", "--skip-git-repo-check", "-o", str(harness / "last_message.txt"), *layer.exec_args()]
    deadline = started + a.wall_clock_s
    events, err = harness / "exec.jsonl", harness / "exec.err"

    snap = driver.Snapshotter(ws, rd / "workspace.git", a.snapshot_every_s)
    snap.start()
    invocations, status, detail = [], "error", None
    layer.start(run_dir=rd, workspace=ws, deadline=deadline)
    try:
        inv = driver.run_invocation([str(codex), "exec", *common, "-C", str(ws), a.prompt], env=env, cwd=ws,
                                    deadline=deadline, events_path=events, err_path=err)
        invocations.append(("prompt", inv))
        status, detail = driver.classify(inv, err)
        queue = list(a.follow_up)
        continues = rechecks = 0
        while status == "completed" and inv.thread_id:
            if not a.no_continue and continues < MAX_CONTINUES and driver.ends_with_question(inv.last_message):
                msg, kind = "continue", "continue"
                continues += 1
            elif queue:
                msg, kind = queue.pop(0), "follow_up"
            elif (a.recheck_target_input_tokens > 0 and rechecks < a.recheck_max
                  and deadline - time.time() > RECHECK_MIN_LEFT_S
                  and record.input_tokens_so_far(home) < a.recheck_target_input_tokens):
                msg, kind = RECHECK_MESSAGE, "recheck"
                rechecks += 1
            else:
                break
            snap.commit(f"before {kind}")
            inv = driver.run_invocation([str(codex), "exec", "resume", *common, inv.thread_id, msg], env=env,
                                        cwd=ws, deadline=deadline, events_path=events, err_path=err)
            invocations.append((kind, inv))
            status, detail = driver.classify(inv, err)
    except KeyboardInterrupt:
        status, detail = "error", "interrupted"
    finally:
        if status == "timeout" and a.timeout_grace_s > 0 and invocations and invocations[-1][1].thread_id:
            try:
                g = driver.run_invocation([str(codex), "exec", "resume", *common, invocations[-1][1].thread_id,
                                           FINALIZE_MESSAGE], env=env, cwd=ws, deadline=time.time() + a.timeout_grace_s,
                                          events_path=events, err_path=err)
                invocations.append(("timeout_grace", g))
            except Exception as e:  # the grace turn is best effort
                detail = f"timeout; grace turn failed: {e!r}"
        layer.stop()
        snap.stop()

    stats = record.convert(home, trace_dir, layer.name)
    answer = stats.get("last_agent_message") or next((i.last_message for _, i in reversed(invocations)
                                                      if i.last_message), None)
    lm = harness / "last_message.txt"
    if lm.exists() and lm.read_text().strip() and status == "completed":
        answer = lm.read_text()
    answer_source = "final_message" if status == "completed" else ("last_message_before_stop" if answer else None)
    if status == "timeout" and invocations and invocations[-1][0] == "timeout_grace" and invocations[-1][1].last_message:
        answer, answer_source = invocations[-1][1].last_message, "timeout_grace"
    if status != "completed" and answer_source != "timeout_grace":
        fb = layer.fallback_answer(run_dir=rd, workspace=ws, status=status)
        if fb:
            answer, answer_source = fb, "layer_fallback"
    if answer is not None:
        (result / "answer.txt").write_text(answer)

    ended = time.time()
    run_json = {
        "run_id": run_id, "task": a.task, "model": a.model, "lane": a.lane,
        "settings": {"model": a.model, "context_window": a.context_window,
                     "reasoning_effort": a.reasoning_effort, "lane": a.lane,
                     "wall_clock_s": a.wall_clock_s, "runs_root": str(a.runs_root),
                     "multi_agent": a.enable_multi_agent, "code_only": not a.no_code_only,
                     "continue_on_question": not a.no_continue, "timeout_grace_s": a.timeout_grace_s,
                     **({"recheck_target_input_tokens": a.recheck_target_input_tokens,
                         "recheck_max": a.recheck_max} if a.recheck_target_input_tokens else {}),
                     "login_shell": LOGIN_SHELL()},
        "code": {"runner": layer.runner, "source_sha256_16": source_digest()},
        "mcp_servers": list(servers),
        "inputs": {"seed": str(a.seed) if a.seed else None},
        "user_messages": stats["user_messages"],
        "output_schema": None,
        "harness": {"name": layer.name, "version": version,
                    "settings": {"codex_bin": str(codex), "codex_sha256": sha256(codex),
                                 "login": str(a.codex_login), "model_info": str(model_info),
                                 "model_info_sha256": sha256(model_info),
                                 "model_catalog_sha256": catalog_sha256(home / "model_catalog.json"),
                                 "store_load": True,
                                 "compaction": layer.compaction,
                                 "mcp_log_relay": relay is not None}},
        "token_counter": "provider-reported (rollout token_usage_record)",
        "started": iso(started), "status": "ended", "ended": iso(ended),
        "wall_clock_used_s": round(ended - started, 3),
        "exit_reason": status, "exit_detail": detail,
        "answer_source": answer_source,
        "layer": layer.record(),
        "usage": stats["usage"],
        "trace": {"user_messages": stats["user_messages"], "steps": stats["steps"], "calls": stats["calls"]},
        "compactions": stats["compactions"],
        "invocations": [{"kind": k, "thread_id": i.thread_id, "exit_code": i.exit_code,
                         "timed_out": i.timed_out, "turn_completed": i.turn_completed,
                         "turn_failed": i.turn_failed, "errors": i.errors[:20],
                         "started": iso(i.started), "ended": iso(i.ended),
                         "exec_usage_cumulative": i.usage} for k, i in invocations],
    }
    (rd / "run.json").write_text(json.dumps(run_json, indent=1))
    (harness / "per_request_usage.json").write_text(json.dumps(stats["per_request"], indent=1))
    print(f"{status}   {rd / 'run.json'}")
    return 0 if status == "completed" else 1


def main(argv=None) -> int:
    a = parse(argv if argv is not None else sys.argv[1:])
    return fetch_model_info(a) if a.cmd == "fetch-model-info" else run(a)
