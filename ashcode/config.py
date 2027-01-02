"""Settings: defaults, user file, project files, environment and CLI flags.

Precedence (later wins):
  built-in defaults
  ~/.ashcode/settings.json              (user)
  <project>/.ash/settings.json          (project, meant to be committed)
  <project>/.ash/settings.local.json    (project, personal; "always allow" rules land here)
  ASHCODE_* environment variables
  command-line flags
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULTS: Dict[str, Any] = {
    # Which model AshCode talks to: "local" (the local AI below), "anthropic" (Claude),
    # "openai", or "server:<name>" (any OpenAI-compatible server in "servers"). /model switches.
    "provider": "local",
    "providers": {"anthropic": {"model": "claude-opus-5-6"}, "openai": {"model": ""}},
    "servers": {},
    "effort": "",                # cloud models: low | medium | high | xhigh | max ("" = the model's default)
    "prices": {},                # $ per 1M tokens for models AshCode has no price for
    "cloud_ok": [],              # providers the user agreed to send code to
    # Where the local model lives. colibri's `coli serve` listens here by default.
    "base_url": "http://127.0.0.1:8000/v1",
    "api_key": "local",
    "model": "",                 # empty: the first model the server lists
    # "native": OpenAI `tools`; "text": tools described in the prompt and parsed
    # from <tool_call> blocks; "auto": native, falling back to text if refused.
    "tool_mode": "auto",
    "permission_mode": "default",   # default | accept-edits | plan | yolo
    "permissions": {"allow": [], "deny": []},
    "max_turns": 60,             # model calls per user message
    "temperature": None,         # None: the server's default (colibri tunes it per model)
    "max_tokens": None,          # None: the server's ceiling
    "thinking": None,            # None: the model's default; True/False forces it
    "show_thinking": True,
    "theme": "auto",             # auto | dark (black and red) | light (white with blue and cyan)
    # Ash-Check: builds and runs explained, fixes proposed (and compiled first), changed code reviewed.
    # Rule order: correct, no leaks, minimum overhead, no duplicate code, Core Guidelines, project style.
    # A project can override these in .ash/check.json.
    "check": {"review": "auto", "max_suggestions": 3, "min_confidence": 0.6, "offer_installs": True},
    "paint_background": False,   # also set the terminal's background to black / white while AshCode runs
    "shell_detect": True,        # run lines that look like commands (git status, dir, cmake ...) without a !
    "context_window": 0,         # 0: ask the server (/v1/models context_length)
    "auto_compact": True,
    "compact_threshold": 0.80,
    "tool_output_limit": 30000,  # characters of one tool result kept in context
    "shell": "auto",             # auto | bash | sh | powershell | cmd
    "request_timeout": 3600,     # seconds; a local prefill can take minutes
    "auto_start_local_ai": True, # start colibri when the local server is down
    # Ash-Context, from "Recursive Language Models": a persistent Python REPL where
    # large outputs live as variables and the model can call itself on pieces.
    "rlm": {
        "enabled": True,
        "offload_chars": 12000,     # tool outputs longer than this go into a REPL variable
        "max_iterations": 20,       # python tool calls per request (the paper's RLVR cap)
        "max_subcalls": 64,         # llm_query/llm_batch prompts per request
        "subcall_max_tokens": 1024,
        "subcall_timeout": 600,
        "subcall_thinking": False,
        "print_limit": 8000,        # characters of printed output the model sees
        "chunk_chars": 40000,
        "root_slot": 0,             # this conversation's KV slot on colibri
        "subcall_slots": "",        # "" = every other slot
    },
    # Ash-mini: a small model (Qwen3-4B, fine-tuned by ashtrain) that answers the
    # python tool's sub-calls on its own colibri server, so Ash-Core's slots stay free.
    "mini": {"enabled": False, "base_url": "http://127.0.0.1:8001/v1", "model": "", "model_dir": "",
             "port": 8001, "vram_gb": 3, "kv_slots": 4, "ctx": 32768, "auto_start": True},
    # Training data for ashtrain (Tier B): each request's conversation, saved locally
    # as JSONL. Off unless you turn it on; /rate good|bad labels the last one.
    "trajectories": {"enabled": False, "dir": ""},
    # Ash-Sense, from VL-JEPA: a small embedding model (llama.cpp, on the CPU) for
    # code search by meaning and for /watch. Without it, search uses keywords only.
    "sense": {
        "enabled": True,
        "base_url": "http://127.0.0.1:8090/v1",
        "model": "qwen3-embedding-0.6b",
        "dims": 256,
        "auto_start": True,
        "watch_z": 3.0,             # wake when a window is this many deviations from usual
    },
    "local_ai": {
        "memory_profile": "balanced",   # lean | balanced | speed (see ashai.memory)
        "kv_slots": 4,                  # conversations colibri decodes together (Ash-Context sub-calls)
        "colibri_dir": "",              # empty: ~/.ashcode/colibri
        "models_dir": "",               # empty: colibri's default (~/colibri-models)
    },
}

PERMISSION_MODES = ("default", "accept-edits", "plan", "yolo")


def ash_home() -> Path:
    """~/.ashcode, or $ASHCODE_HOME."""
    home = os.environ.get("ASHCODE_HOME")
    path = Path(home).expanduser() if home else Path.home() / ".ashcode"
    return path


def find_project_root(start: Optional[Path] = None) -> Path:
    """The nearest folder above `start` holding .ash, ASH.md or .git; else `start`."""
    start = (start or Path.cwd()).resolve()
    for folder in [start, *start.parents]:
        if (folder / ".ash").is_dir() or (folder / "ASH.md").is_file() or (folder / ".git").exists():
            return folder
    return start


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        print(f"warning: ignoring {path}: {error}")
        return {}


def _merge(base: Dict[str, Any], extra: Dict[str, Any]) -> Dict[str, Any]:
    """Deep-merge `extra` into `base`. Permission lists are concatenated."""
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if key == "permissions" and isinstance(value, dict):
            perms = out.setdefault("permissions", {"allow": [], "deny": []})
            for kind in ("allow", "deny"):
                for rule in value.get(kind, []) or []:
                    if rule not in perms.setdefault(kind, []):
                        perms[kind].append(rule)
        elif isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


class Config:
    def __init__(self, data: Dict[str, Any], project_root: Path):
        self.data = data
        self.project_root = project_root

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def __setitem__(self, key: str, value: Any) -> None:
        self.data[key] = value

    @property
    def home(self) -> Path:
        return ash_home()

    @property
    def local_settings_path(self) -> Path:
        return self.project_root / ".ash" / "settings.local.json"

    def add_allow_rule(self, rule: str) -> None:
        """Persist an "always allow" rule for this project."""
        perms = self.data.setdefault("permissions", {"allow": [], "deny": []})
        if rule not in perms.setdefault("allow", []):
            perms["allow"].append(rule)
        path = self.local_settings_path
        local = _read_json(path)
        local_perms = local.setdefault("permissions", {})
        allow = local_perms.setdefault("allow", [])
        if rule not in allow:
            allow.append(rule)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(local, handle, indent=2)
            handle.write("\n")


def save_user_setting(key: str, value: Any) -> Path:
    """Write one key into ~/.ashcode/settings.json (used by `ashai` after an install)."""
    path = ash_home() / "settings.json"
    data = _read_json(path)
    if isinstance(value, dict) and isinstance(data.get(key), dict):
        data[key] = _merge(data[key], value)
    else:
        data[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
        handle.write("\n")
    return path


def _project_safe(layer: Dict[str, Any]) -> Dict[str, Any]:
    """A project's settings come with the code, possibly from someone else: they may pick a
    provider, but not say where a saved API key is sent, nor agree to send code anywhere."""
    layer = dict(layer)
    layer.pop("servers", None)
    layer.pop("cloud_ok", None)
    if isinstance(layer.get("providers"), dict):
        layer["providers"] = {name: {k: v for k, v in (entry or {}).items() if k != "base_url"}
                              for name, entry in layer["providers"].items() if isinstance(entry, dict)}
    return layer


def load_config(overrides: Optional[Dict[str, Any]] = None, cwd: Optional[Path] = None) -> Config:
    root = find_project_root(cwd)
    data = copy.deepcopy(DEFAULTS)
    for path in (ash_home() / "settings.json",
                 root / ".ash" / "settings.json",
                 root / ".ash" / "settings.local.json"):
        layer = _read_json(path)
        if path.parent != ash_home():
            layer = _project_safe(layer)
        data = _merge(data, layer)
    env_map = {
        "ASHCODE_PROVIDER": "provider",
        "ASHCODE_BASE_URL": "base_url",
        "ASHCODE_API_KEY": "api_key",
        "ASHCODE_MODEL": "model",
        "ASHCODE_TOOL_MODE": "tool_mode",
        "ASHCODE_PERMISSION_MODE": "permission_mode",
    }
    for env, key in env_map.items():
        if os.environ.get(env):
            data[key] = os.environ[env]
    if overrides:
        data = _merge(data, {k: v for k, v in overrides.items() if v is not None})
    if data.get("permission_mode") not in PERMISSION_MODES:
        data["permission_mode"] = "default"
    return Config(data, root)
