"""Per-run CODEX_HOME for the production-Codex baseline.

The config is Codex's defaults plus only the experiment controls that every method shares
(ADAPT paper §3.3 and App. C.2): model, reasoning effort, the working-context budget, the
sandbox, built-in web search off, and optional features unrelated to context management off.

Deliberately absent: model_provider (so the built-in OpenAI provider is used and compaction
stays remote, as shipped), compact_prompt, developer_instructions, hooks.

The feature-off list mirrors the one the ADAPT runner (`ours`) writes for its own Codex
sessions, so ADAPT and production Codex differ only in context management.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

# Optional features unrelated to context management, off for every method.
FEATURES_OFF = [
    "memories", "plugins", "apps", "tool_suggest", "multi_agent", "multi_agent_v2", "hooks",
    "goals", "guardian_approval", "image_generation", "unbounded_connection_retries",
    "skill_search", "browser_use", "computer_use",
]


def toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v)  # a JSON string is a valid TOML basic string
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    raise TypeError(f"unsupported TOML value: {v!r}")


def toml_key(k: str) -> str:
    return k if k.replace("_", "").replace("-", "").isalnum() else json.dumps(k)


def dump_toml(doc: dict) -> str:
    """Minimal TOML writer: scalars and lists at each level, nested dicts as [tables]."""
    lines: list[str] = []

    def emit(table: dict, path: list[str]):
        scalars = {k: v for k, v in table.items() if not isinstance(v, dict)}
        tables = {k: v for k, v in table.items() if isinstance(v, dict)}
        if path and (scalars or not tables):
            lines.append("")
            lines.append("[" + ".".join(toml_key(p) for p in path) + "]")
        for k, v in scalars.items():
            lines.append(f"{toml_key(k)} = {toml_value(v)}")
        for k, v in tables.items():
            emit(v, path + [k])

    emit(doc, [])
    return "\n".join(lines).lstrip("\n") + "\n"


def pin_model_info(info: dict, context_window: int) -> dict:
    """The same pinning the ADAPT runner (`ours`) applies to every model-info entry it hands
    Codex: context and max window set to the working budget, experimental tools cleared, and
    client-gating fields dropped. Applying it here makes the catalog byte-identical to ADAPT's."""
    info = json.loads(json.dumps(info))
    info["context_window"] = context_window
    info["max_context_window"] = context_window
    info["experimental_supported_tools"] = []
    for k in ("auto_compact_token_limit", "minimal_client_version", "prefer_websockets", "availability_nux"):
        info.pop(k, None)
    return info


def load_model_info(path: Path, slug: str) -> dict:
    """Accepts Codex's bundled list ({"models": [...]}, e.g. vendor/codex-0.159.0/models.json),
    a file from `ours fetch-model` ({"model_info": {...}}), or a bare model-info object."""
    raw = json.loads(Path(path).read_text())
    if isinstance(raw.get("models"), list):
        info = next((m for m in raw["models"] if m.get("slug") == slug), None)
        if info is None:
            raise SystemExit(f"codexrun: {slug} is not in {path}")
        return info
    info = raw.get("model_info", raw)
    if info.get("slug") != slug:
        raise SystemExit(f"codexrun: {path} holds the model info of {info.get('slug')}, not {slug}")
    return info


def model_catalog(model_info_path: Path, *, slug: str, context_window: int, pin: bool = True,
                  no_code_only: bool = False) -> dict:
    """{"models": [info]} for Codex's model_catalog_json."""
    info = load_model_info(model_info_path, slug)
    if pin:
        info = pin_model_info(info, context_window)
    if no_code_only:
        # Codex without code-only mode (the ADAPT paper's control): task tools are called directly
        # and their outputs enter the transcript. Codex 0.159's non-code-mode setting is the one its
        # bundled gpt-5.5 entry has (tool_mode null). With the search tool on, Codex would hide the
        # MCP tools behind `tool_search`, which gpt-6-luna does not call correctly outside code
        # mode (smoke run, 2026-11-20), so it is off: every task tool is a direct function.
        info = dict(info, tool_mode=None, supports_search_tool=False)
    return {"models": [info]}


def git_root(path: Path) -> Path | None:
    try:
        out = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else None


def build_config(*, model: str, reasoning_effort: str, context_window: int, catalog_path: Path,
                 workspace: Path, mcp_servers: dict, relay_cmd: list[str] | None,
                 relay_log_dir: Path | None, enable_multi_agent: bool = False, login_shell: bool = True) -> dict:
    features = {f: False for f in FEATURES_OFF}
    if enable_multi_agent:  # `codex+multiagent` fairness control
        features["multi_agent"] = True
    trusted = {str(workspace)}
    root = git_root(workspace)
    if root:
        trusted.add(str(root))
    cfg: dict = {
        "model": model,
        "model_reasoning_effort": reasoning_effort,
        "model_catalog_json": str(catalog_path),
        "model_context_window": context_window,
        "sandbox_mode": "workspace-write",
        "approval_policy": "never",
        "cli_auth_credentials_store": "file",
        "project_doc_max_bytes": 0,
        "project_root_markers": [],
        "web_search": "disabled",
        "include_apps_instructions": False,
        "include_collaboration_mode_instructions": False,
        "check_for_update_on_startup": False,
        "features": features,
        "agents": {"enabled": enable_multi_agent},
        "memories": {"generate_memories": False, "use_memories": False},
        "skills": {"include_instructions": False, "bundled": {"enabled": False}},
        "tools": {"experimental_request_user_input": {"enabled": False}},
        "analytics": {"enabled": False},
        "feedback": {"enabled": False},
        "otel": {"metrics_exporter": "none"},
        "mcp_servers": {},
        "projects": {p: {"trust_level": "trusted"} for p in sorted(trusted)},
    }
    if not login_shell:
        # Commands run as `bash -c`, not `bash -lc`: the user's login profile cannot reorder the PATH
        # a benchmark's tool runtime put first (DataSpace's official Codex harness does the same).
        cfg["allow_login_shell"] = False
    for name, spec in mcp_servers.items():
        command, args = spec["command"], list(spec.get("args", []))
        if relay_cmd is not None:  # transparent logging relay; the agent sees the same tools
            args = relay_cmd[1:] + [str(relay_log_dir / name), "--", command] + args
            command = relay_cmd[0]
        server: dict = {"command": command, "args": args, "enabled": True, "required": True,
                        "default_tools_approval_mode": "approve"}
        for k in ("startup_timeout_sec", "tool_timeout_sec", "cwd"):
            if k in spec:
                server[k] = spec[k]
        if spec.get("env"):
            server["env"] = {k: str(v) for k, v in spec["env"].items()}
        cfg["mcp_servers"][name] = server
    return cfg


def prepare_codex_home(home: Path, *, login: Path, config: dict, catalog: dict) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "model_catalog.json").write_text(json.dumps(catalog))
    (home / "config.toml").write_text(dump_toml(config))
    auth = home / "auth.json"
    if not auth.exists():
        if not login.exists():
            raise SystemExit(f"codexrun: no ChatGPT login at {login}; run `codex login` first")
        os.symlink(login, auth)  # one file, so token refreshes are shared across runs
