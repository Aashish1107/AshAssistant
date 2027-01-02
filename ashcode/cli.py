"""ashcode: the command line and the interactive session."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from . import __version__
from . import providers
from . import theme as themes
from .agent import Agent
from .config import PERMISSION_MODES, Config, load_config, save_user_setting
from .llm import ChatClient, LLMError
from .permissions import Permissions
from .prompts import INIT_PROMPT, load_memory
from .session import Session
from .tools import ToolContext, ToolRegistry, default_tools
from .tools.shell import pick_shell, run_command
from .tools.todo import render_todos
from .term import truncate
from .providers.prices import money
from .ui import C, UI, QuietUI, setup_console

COMMANDS = [
    ("/help", "", "commands and keys"),
    ("/clear", "", "start a new conversation"),
    ("/compact", "[focus]", "summarize the conversation to free context"),
    ("/context", "", "what fills the context window"),
    ("/cost", "", "tokens and money used this session"),
    ("/rewind", "", "go back to an earlier message (also esc esc)"),
    ("/resume", "[id]", "continue a saved conversation"),
    ("/export", "[file]", "save this conversation as Markdown"),
    ("/mode", "[name]", "permissions: default · accept-edits · plan · yolo (also shift+tab)"),
    ("/model", "[id]", "choose the model: the local AI, Claude, OpenAI or a server"),
    ("/models", "", "the models the current provider has"),
    ("/connect", "[claude|openai|server]", "sign in to Claude or OpenAI, or add an OpenAI-compatible server"),
    ("/effort", "[low|medium|high|xhigh|max]", "how hard cloud models think (cost and speed)"),
    ("/rules", "[edit|check] [lang]", "the coding rules given to the model, per language"),
    ("/think", "[on|off|auto]", "the local model's reasoning"),
    ("/theme", "[dark|light|auto]", "colours: dark is black and red, light is white with blue"),
    ("/status", "", "model, server, context and the local AI"),
    ("/config", "", "the settings in use and their files"),
    ("/init", "", "write an ASH.md with this project's commands and layout"),
    ("/memory", "", "the instruction files in use"),
    ("/todos", "", "the current plan"),
    ("/permissions", "", "the allow and deny rules"),
    ("/watch", "<command>", "run a command; wake on errors or when its output changes meaning"),
    ("/index", "", "rebuild the code-search index"),
    ("/rate", "good|bad", "label the last request for training"),
    ("/ai", "<cmd>", "the local AI: status · start · stop · models · doctor · sense · mini"),
    ("/doctor", "", "check the local AI setup"),
    ("/check", "[command]", "run a build or program; errors explained, fixes proposed, clean builds reviewed"),
    ("/review", "[--all]", "review changed code: leaks, overhead, duplicates, guidelines, project style"),
    ("/fix", "[n|1-3|all]", "apply a fix Ash-Check proposed, then rebuild"),
    ("/explain", "<code>", "the long explanation of an Ash-Check code, e.g. /explain C0201"),
    ("/exit", "", "quit (also ctrl+d)"),
]
ALIASES = {"/quit": "/exit", "/usage": "/cost", "/q": "/exit"}
SLASH_COMMANDS = [c[0] for c in COMMANDS] + list(ALIASES)
KEYS_HELP = [
    ("<command>", "lines that look like commands (git status, dir, cmake --build build) run in the shell"),
    ("tab", "flip a line between running it as a command and sending it to AshCode"),
    ("! then enter", "shell mode: every line runs as a command until ! Enter or Esc"),
    ("!<command>", "always run as a command; AshCode sees the output"),
    ("!!<command>", "give the window to the program (vim, python, ssh open this way by themselves)"),
    ("#<note>", "add a note to this project's ASH.md"),
    ("@path", "attach a file (tab completes)"),
    ("shift+tab", "switch permission mode: default → accept edits → plan"),
    ("esc", "interrupt AshCode · close a menu"),
    ("esc esc", "rewind to an earlier message"),
    ("\\ enter, alt+enter", "new line (\"\"\" blocks in the plain UI)"),
    ("↑ ↓", "earlier prompts"),
    ("ctrl+o", "show or hide the model's thinking"),
    ("ctrl+l", "clear the screen"),
    ("ctrl+c twice, ctrl+d", "quit"),
]


def help_text(custom: Optional[Dict[str, Dict[str, str]]] = None) -> str:
    t = themes.current
    rows = [t.style("Commands", "accent", bold=True)]
    for name, args, desc in COMMANDS:
        label = (name + " " + args).strip()
        rows.append(f"  {t.style(label.ljust(24), 'accent2')}{desc}")
    if custom:
        rows += ["", t.style("Your commands", "accent", bold=True)]
        for name, info in sorted(custom.items()):
            rows.append(f"  {t.style((name + ' ' + info.get('args', '')).strip().ljust(24), 'accent2')}"
                        f"{info.get('description', '')}")
    rows += ["", t.style("Keys", "accent", bold=True)]
    for key, desc in KEYS_HELP:
        rows.append(f"  {t.style(key.ljust(24), 'accent2')}{desc}")
    rows.append(t.style("  Your own commands: Markdown files in .ash/commands/ or ~/.ashcode/commands/ "
                        "($ARGUMENTS is replaced).", "dim"))
    return "\n".join(rows)


def load_custom_commands(project_root: Path, home: Path) -> Dict[str, Dict[str, str]]:
    """Markdown prompts as slash commands: ~/.ashcode/commands, then .claude/commands and .ash/commands."""
    builtin = {c[0] for c in COMMANDS} | set(ALIASES)
    found: Dict[str, Dict[str, str]] = {}
    for folder, scope in ((home / "commands", "user"), (project_root / ".claude" / "commands", "project"),
                          (project_root / ".ash" / "commands", "project")):
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*.md")):
            name = "/" + ":".join(path.relative_to(folder).with_suffix("").parts)
            if name in builtin:
                continue
            try:
                text = path.read_text("utf-8", "replace")
            except OSError:
                continue
            body, desc, hint = text, "", ""
            if text.startswith("---"):
                close = text.find("\n---", 3)
                if close > 0:
                    for line in text[3:close].splitlines():
                        key, _, value = line.partition(":")
                        key = key.strip().lower()
                        if key == "description":
                            desc = value.strip().strip("\"'")
                        elif key in ("argument-hint", "args"):
                            hint = value.strip().strip("\"'")
                    body = text[close + 4:].lstrip("\n")
            if not desc:
                desc = next((l.strip("# ").strip() for l in body.splitlines() if l.strip()), "")[:70]
            found[name] = {"body": body, "description": f"{desc} ({scope})", "args": hint, "path": str(path)}
    return found


def expand_command(body: str, args: str) -> str:
    """$ARGUMENTS and $1..$9 in a custom command; arguments are appended if it has neither."""
    parts = args.split()
    text = body.replace("$ARGUMENTS", args)
    for i in range(9, 0, -1):
        text = text.replace(f"${i}", parts[i - 1] if i <= len(parts) else "")
    if args and "$ARGUMENTS" not in body and not re.search(r"\$[1-9]", body):
        text = text.rstrip() + "\n\n" + args
    return text


def _is_local(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0")


# --------------------------------------------------------------------------
# the local AI: make sure a model answers
# --------------------------------------------------------------------------

def ensure_server(config: Config, client: ChatClient, ui: UI) -> bool:
    if client.reachable():
        return True
    base = config["base_url"]
    if not (config.get("auto_start_local_ai") and _is_local(base)):
        ui.error(f"No model server answers at {base}.")
        ui.info("Start one (e.g. `ashai start`), or point AshCode elsewhere with --base-url.")
        return False
    try:
        from ashai.colibri import Colibri, read_setup_config
        from ashai.hardware import detect
        from ashai.memory import build_plan
    except Exception as error:  # pragma: no cover - ashai ships alongside
        ui.error(f"No model server at {base}, and the local AI manager is unavailable: {error}")
        return False
    local = config.get("local_ai") or {}
    cfg = read_setup_config()
    if not cfg or cfg.get("status") != "ready":
        ui.warn(f"No model server answers at {base}, and no local model is installed yet.")
        ui.out("Set up the local AI (colibri + the best open model for this PC) with:\n\n"
               "    ashcode setup        (same as: ashai install)\n\n"
               "Or use any OpenAI-compatible server: ashcode --base-url http://host:port/v1")
        return False
    mgr = Colibri.from_settings(local, out=ui.info)
    from ashai.mini import core_vram_budget
    hw = detect(local.get("models_dir") or None)
    plan = build_plan(local.get("memory_profile", "balanced"), hw, kv_slots=int(local.get("kv_slots", 4) or 1),
                      vram_gb=core_vram_budget(hw.best_vram_gb, config.get("mini") or {}))
    model_name = (cfg.get("model") or {}).get("name") or Path(cfg.get("model_dir", "")).name
    ui.info(f"Starting the local AI: {model_name} on colibri ({plan.describe()})")
    try:
        proc = mgr.start(plan)
    except Exception as error:
        ui.error(f"Could not start colibri: {error}")
        return False
    url = mgr.base_url()
    if url.rstrip("/") != base.rstrip("/"):
        client.base_url = url.rstrip("/")
    ui.spinner.start("Loading the model")
    try:
        ok = mgr.wait_ready(client.base_url, proc, timeout=float(config.get("request_timeout") or 1800))
    except KeyboardInterrupt:
        ok = False
    finally:
        ui.spinner.stop()
    if not ok:
        ui.error("The local AI did not start. Last lines of its log:")
        ui.out(mgr.logs(25))
        return False
    ui.info("Local AI ready.")
    return True


# --------------------------------------------------------------------------
# the session
# --------------------------------------------------------------------------

class App:
    def __init__(self, config: Config, args: argparse.Namespace, ui: UI):
        self.config = config
        self.args = args
        self.ui = ui
        self.client_error: Optional[Exception] = None
        self.client = self._first_client()
        cwd = Path.cwd()
        self.ctx = ToolContext(cwd=cwd, project_root=config.project_root,
                               output_limit=int(config.get("tool_output_limit") or 30000),
                               shell=config.get("shell", "auto"))
        perms = config.get("permissions") or {}
        self.permissions = Permissions(config["permission_mode"], perms.get("allow", []), perms.get("deny", []),
                                       on_always_rule=config.add_allow_rule)
        rlm = config.get("rlm") or {}
        self.sense_settings = dict(config.get("sense") or {})
        self.registry = ToolRegistry(default_tools(python=bool(rlm.get("enabled", True)),
                                                   search=bool(self.sense_settings.get("enabled", True))))
        self.ctx.make_code_index = self.make_code_index
        self._embedder = None
        self.agent: Optional[Agent] = None
        self.session = Session(config.home, config.project_root)
        self.pending_notes: List[str] = []
        self.started = time.monotonic()
        self.started_yolo = config["permission_mode"] == "yolo"
        self.custom = load_custom_commands(config.project_root, config.home)
        self._files: List[str] = []
        self._files_at = -1e9
        self.last_report = None
        self.last_check_command = ""
        self._files_lock = __import__("threading").Lock()

    def _first_client(self):
        """The client for the provider in the settings; the local AI's if it cannot be made yet
        (its package missing, no key): connect() then offers to fix that."""
        provider = providers.normalize(self.config.get("provider") or "local")
        if provider != "local":
            try:
                return providers.make_client(self.config, provider)
            except (providers.sdk.SDKMissing, LLMError) as error:
                self.client_error = error
        return ChatClient(self.config["base_url"], self.config.get("api_key", "local"), self.config.get("model", ""),
                          timeout=float(self.config.get("request_timeout") or 3600))

    # ---- Ash-Sense --------------------------------------------------------
    def embedder(self):
        """The embedding client, starting the local embedding server if it is installed."""
        if self._embedder is not None:
            return self._embedder or None
        from .sense import Embedder
        st = self.sense_settings
        self._embedder = False
        if not st.get("enabled", True):
            return None
        prefix = ""
        try:
            from ashai.sense import Sense
            sense = Sense(st, out=self.ui.info)
            prefix = sense.query_prefix()
            if not sense.running() and st.get("auto_start", True) and sense.server_exe() and sense.model_path():
                self.ui.info("  (starting Ash-Sense, the embedding model, on the CPU)")
                sense.start()
        except Exception:
            pass
        emb = Embedder(st.get("base_url", "http://127.0.0.1:8090/v1"), st.get("model", ""),
                       int(st.get("dims", 256)), prefix)
        if emb.available():
            self._embedder = emb
            return emb
        return None

    def make_code_index(self):
        from .sense import CodeIndex
        return CodeIndex(self.config.project_root, self.embedder())

    def watch(self, command: str) -> None:
        from .sense import Watcher
        command = command.strip().lstrip("!").strip()     # `/watch !npm test` means `/watch npm test`
        watcher = Watcher(self.embedder(), z=float(self.sense_settings.get("watch_z", 3.0)))
        how = "meaning changes and errors" if watcher.embedder else "errors (no embedding model)"
        self.ui.info(f"  watching `{command}`: AshCode wakes on {how}. Ctrl+C stops.")

        def wake(text: str, reason: str) -> None:
            self.ui.warn(f"  ⚡ woke: {reason}")
            self._run_safely(f"I'm running `{command}` and watching its output. A new part of it woke you "
                             f"because {reason}:\n```\n{text[-6000:]}\n```\nIf something is wrong, find the "
                             "cause and fix it; if it is fine, say so in one line.")

        def tick(windows: int, wakes: int) -> None:
            self.ui.set_status(f"watching `{command}`: {windows} output windows read, {wakes} woke AshCode")
        try:
            with self.ui.working(f"Watching {command}"):
                code = watcher.run(command, self.ctx.cwd, wake, tick)
            self.ui.set_status(None)
            self.ui.info(f"\n  `{command}` exited with code {code}; {watcher.wakes}/{watcher.windows} windows woke AshCode")
        except KeyboardInterrupt:
            self.ui.set_status(None)
            self.ui.info(f"\n  stopped watching ({watcher.wakes}/{watcher.windows} windows woke AshCode)")

    def ensure_mini(self) -> None:
        """Start Ash-mini (the sub-call model) when it is enabled, installed and down."""
        mini = self.config.get("mini") or {}
        if not (mini.get("enabled") and mini.get("auto_start", True)) or not _is_local(mini.get("base_url", "")):
            return
        try:
            from ashai.colibri import server_ready
            from ashai.mini import Mini
            if server_ready(mini["base_url"]):
                return
            m = Mini(mini, out=self.ui.info)
            if m.model_dir():
                self.ui.spinner.start("Starting Ash-mini")
                try:
                    m.start(wait=300)
                finally:
                    self.ui.spinner.stop()
        except Exception as error:
            self.ui.warn(f"  (Ash-mini did not start: {error}; sub-calls use Ash-Core)")

    def connect(self) -> bool:
        wanted = providers.normalize(self.config.get("provider") or "local")
        if wanted != "local" and self.client_error is not None:
            if not self._repair_provider(wanted):
                return False
        if getattr(self.client, "provider", "local") == "local":
            if not ensure_server(self.config, self.client, self.ui):
                return False
            self.ensure_mini()
            from .providers import connect as conn
            explicit = bool(getattr(self.args, "base_url", None))   # --base-url on the command line
            if self.client.cloud and not explicit and not conn.privacy_ok(self.ui, self.config, self.client):
                return False
        elif not self._check_cloud():
            return False
        try:
            self.client.resolve_model()
        except LLMError as error:
            self.ui.error(f"Cannot list the server's models: {error}")
            return False
        self.agent = Agent(self.config, self.client, self.registry, self.permissions, self.ui, self.ctx)
        self.agent.on_save = self.save
        traj = self.trajectory_path()
        if traj is not None:
            self.agent.subcall_log = str(traj.with_name(traj.stem + ".subcalls.jsonl"))
        import atexit
        atexit.register(self.agent.close)
        return True

    def _repair_provider(self, wanted: str) -> bool:
        """The settings name a cloud provider that is not ready: install its package or sign in."""
        from .providers import connect as conn
        error = self.client_error
        self.client_error = None
        name = providers.label(wanted)
        if isinstance(error, providers.sdk.SDKMissing):
            self.ui.warn(f"AshCode is set to use {name}, but {error}.")
        else:
            self.ui.warn(f"AshCode is set to use {name}: {error}")
        if not getattr(self.ui, "interactive", True) or not conn.connect(self.ui, self.config, wanted):
            self.ui.info("Use /model to choose another model, or `ashcode --provider local`.")
            return False
        try:
            self.client = providers.make_client(self.config, wanted)
        except (providers.sdk.SDKMissing, LLMError) as again:
            self.ui.error(str(again))
            return False
        return True

    def _check_cloud(self) -> bool:
        from .providers import connect as conn
        if not self.client.reachable(timeout=15):
            try:
                self.client.list_models(timeout=15)
            except LLMError as error:
                self.ui.error(f"{providers.label(self.client.provider)}: {error}")
                if getattr(error, "auth", False) and getattr(self.ui, "interactive", True):
                    if conn.connect(self.ui, self.config, self.client.provider):
                        self.client = providers.make_client(self.config, self.client.provider, self.client.model)
                        return True
                return False
        if getattr(self.ui, "_started", None) is False:
            self._privacy_pending = True     # asked in the live UI once it is up (repl)
            return True
        return conn.privacy_ok(self.ui, self.config, self.client) or self._fall_back_local()

    def _settle_privacy(self) -> None:
        """The live UI is up: the one-time 'send your code to …?' question, if it is due."""
        if not getattr(self, "_privacy_pending", False):
            return
        self._privacy_pending = False
        from .providers import connect as conn
        if conn.privacy_ok(self.ui, self.config, self.client):
            return
        if self._fall_back_local() and self.agent:
            self.agent.set_client(self.client)
        else:
            self.ui.warn("The local AI is not running either. /model chooses a model; /connect adds one.")

    def _fall_back_local(self) -> bool:
        self.ui.info("Staying on this computer: using the local AI.")
        self.client = ChatClient(self.config["base_url"], self.config.get("api_key", "local"), self.config.get("model", ""),
                                 timeout=float(self.config.get("request_timeout") or 3600))
        return ensure_server(self.config, self.client, self.ui)

    def switch_model(self, provider: Optional[str], model: str) -> bool:
        """/model: talk to another model from the next message on; the conversation stays."""
        from .providers import connect as conn
        assert self.agent
        provider = providers.normalize(provider or getattr(self.client, "provider", "local"))
        if provider == "server":
            provider = "local"
        try:
            client = providers.make_client(self.config, provider, model)
        except providers.sdk.SDKMissing:
            if not conn.connect(self.ui, self.config, provider):
                return False
            client = providers.make_client(self.config, provider, model)
        except LLMError as error:
            if not getattr(error, "auth", False) or not conn.connect(self.ui, self.config, provider):
                self.ui.error(f"  {error}")
                return False
            client = providers.make_client(self.config, provider, model)
        if provider == "local":
            if not ensure_server(self.config, client, self.ui):
                return False
        else:
            try:
                ids = [m.get("id") for m in client.list_models(timeout=15)]
            except LLMError as error:
                if getattr(error, "auth", False) and conn.connect(self.ui, self.config, provider):
                    client = providers.make_client(self.config, provider, model)
                    ids = [m.get("id") for m in client.list_models(timeout=15)]
                else:
                    self.ui.error(f"  {error}")
                    return False
            if model and ids and model not in ids:
                self.ui.warn(f"  {providers.label(provider)} does not list {model}; trying it anyway.")
            if not conn.privacy_ok(self.ui, self.config, client):
                return False
        try:
            client.resolve_model()
        except LLMError as error:
            self.ui.error(f"  {error}")
            return False
        was = (getattr(self.client, "provider", "local"), self.client.model)
        self.client = client
        self.agent.set_client(client)
        conn.remember(self.config, provider, client.model)
        where = providers.where(client)
        self.ui.info(f"  model: {client.model} ({providers.label(provider)}" +
                     (f"; your code is sent to {where})" if providers.is_cloud(client) else ")"))
        if provider == "anthropic" and client.model in ("claude-opus-5-6", "claude-fable-5-2", "claude-mythos-5-2"):
            self.ui.info("  (this model needs 30-day data retention on your Anthropic organization; "
                         "under zero data retention use claude-opus-5-5)")
        self.update_footer()
        if was != (getattr(client, "provider", "local"), client.model):
            self.offer_rules_check()
        return True

    def offer_rules_check(self) -> None:
        """A new model: offer the rules check (once per model and rules version)."""
        try:
            from .rules import check as rules_check
            rules_check.offer(self)
        except Exception as error:   # never in the way of switching models
            self.ui.warn(f"  (rules check unavailable: {error})")

    def save(self) -> None:
        if self.agent:
            meta = {"model": self.client.model, "base_url": self.client.base_url, "cwd": str(self.ctx.cwd),
                    "provider": getattr(self.client, "provider", "local")}
            if getattr(self.client, "append_only", False) and self.agent.messages:
                meta["instructions"] = self.agent.instructions()
            self.session.save(self.agent.messages, meta)
            self.record_trajectory()

    def trajectory_path(self) -> Optional[Path]:
        explicit = getattr(self.args, "log_trajectory", None)
        if explicit:
            return Path(explicit)
        st = self.config.get("trajectories") or {}
        if not st.get("enabled"):
            return None
        base = Path(st["dir"]).expanduser() if st.get("dir") else self.config.home / "trajectories"
        return base / f"{self.session.id}.jsonl"

    def record_trajectory(self) -> None:
        """One JSONL line per request, for ashtrain. Local only, and only when enabled."""
        path = self.trajectory_path()
        if path is None or not self.agent or not self.agent.messages:
            return
        record = {"source": "ashcode", "session": self.session.id, "model": self.client.model,
                  "cwd": str(self.ctx.cwd), "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                  "messages": [{"role": "system", "content": self.agent.system_prompt}] + self.agent.messages,
                  "tools": self.registry.schemas(), "usage": dict(self.agent.usage_total),
                  "error": self.agent.last_error, "rating": None, "outcome": None}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def rate(self, verdict: str) -> None:
        path = self.trajectory_path()
        if path is None or not path.exists():
            self.ui.warn("  Nothing recorded to rate. Turn on trajectories.enabled (or pass --log-trajectory).")
            return
        lines = path.read_text(encoding="utf-8").splitlines()
        if not lines:
            return
        last = json.loads(lines[-1])
        last["rating"] = verdict
        lines[-1] = json.dumps(last, ensure_ascii=False)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.ui.info(f"  rated the last request {verdict}; ashtrain keeps the good ones")

    def resume(self, session_id: Optional[str]) -> bool:
        assert self.agent
        sessions = Session.list(self.config.home, self.config.project_root)
        if not sessions:
            self.ui.warn("No saved conversations for this project.")
            return False
        target = session_id or sessions[0]["id"]
        try:
            data = Session.load(self.config.home, self.config.project_root, target)
        except FileNotFoundError as error:
            self.ui.error(str(error))
            return False
        self.agent.messages = data.get("messages", [])
        meta = data.get("meta") or {}
        if meta.get("instructions") and meta.get("provider") == getattr(self.client, "provider", "local"):
            self.agent.freeze_instructions(meta["instructions"])
        self.session = Session(self.config.home, self.config.project_root, data.get("id"))
        self.session.created = data.get("created", self.session.created)
        self.ui.info(f"Resumed {data.get('id')}: {data.get('title', '')[:70]} ({len(self.agent.messages)} messages)")
        return True

    # ---- input expansion -------------------------------------------------
    def expand_mentions(self, text: str) -> str:
        """@path mentions: attach the file's content."""
        attached = []
        for match in re.finditer(r"(?<![\w@])@([\w./\\~:-]+)", text):
            raw = match.group(1).rstrip(".,;:")
            path = self.ctx.resolve(raw)
            if path.is_file():
                try:
                    content = path.read_text("utf-8", "replace")
                except OSError:
                    continue
                if len(content) > 100_000:
                    content = content[:100_000] + "\n...[truncated]"
                attached.append(f'<file path="{self.ctx.display_path(path)}">\n{content}\n</file>')
                self.ctx.note_read(path)
            elif path.is_dir():
                listing = "\n".join(sorted(p.name + ("/" if p.is_dir() else "") for p in path.iterdir())[:200])
                attached.append(f'<directory path="{self.ctx.display_path(path)}">\n{listing}\n</directory>')
        if attached:
            text += "\n\n" + "\n\n".join(attached)
        return text

    def send(self, text: str) -> str:
        assert self.agent
        if self.pending_notes:
            text = "\n\n".join(self.pending_notes) + "\n\n" + text
            self.pending_notes = []
        return self.agent.run(self.expand_mentions(text))

    # ---- commands --------------------------------------------------------
    def shell_shortcut(self, command: str, explicit: bool = False) -> None:
        before = self.ctx.cwd
        from .check.tools import with_csc
        code, output, new_cwd, timed_out = run_command(with_csc(command), self.ctx.cwd, 600, self.ctx.shell)
        if new_cwd:
            self.ctx.cwd = new_cwd
        moved = new_cwd is not None and Path(new_cwd) != Path(before)
        if moved and self.agent:
            self.agent.rebuild_system_prompt()      # "Working directory" in the instructions
        report = self.check_output(command, output, code, explicit)
        checked = report is not None and (report.diagnostics or report.suggestions)
        if not checked or report.phase == "run":
            self.ui.out(output.rstrip("\n"))
        elif output.strip():
            n = len(output.strip().splitlines())
            self.ui.info(f"  ({n} line{'s' if n != 1 else ''} of output; Ash-Check's reading follows)")
        if report is not None and (checked or report.language):
            self.show_report(report)
        elif code:
            self.ui.info(f"[exit code {code}]")
        if moved:
            self.ui.info(f"  now in {self.ctx.cwd}")
        shown = output if len(output) < 8000 else output[:4000] + "\n...\n" + output[-4000:]
        if checked:
            shown = report.summary_for_model() + "\n\nLast lines of the output:\n" + "\n".join(
                output.strip().splitlines()[-40:])
        self.pending_notes.append(f"I ran `{command}` myself (exit code {code}). Output:\n```\n{shown}\n```")

    # ---- Ash-Check --------------------------------------------------------
    def check_settings(self, language: str = ""):
        from .check import review
        from .check.analyze import find_root, project_language
        root = find_root(self.ctx.cwd)
        return root, review.load_settings(root, self.config.get("check") or {}, language or project_language(root))

    def check_output(self, command: str, output: str, code: int, explicit: bool = False):
        """Ash-Check's report for a command the user ran; None when it is not a build or program it knows."""
        try:
            from .check import review
            from .check.analyze import analyze
            from .check.fixes import Context
        except Exception:
            return None
        root, _ = self.check_settings()
        with self.ui.working("Checking"):
            report = analyze(command, output, code, self.ctx.cwd, root)
        root, settings = self.check_settings(report.language)
        if not report.language and not explicit:
            return None
        client = self.client if self.agent else None
        ctx = Context(root, self.ctx.cwd, command)
        if client is not None and report.errors:
            try:
                from .check.ai import model_explain
                with self.ui.working("Explaining"):
                    model_explain(client, ctx, report)
            except KeyboardInterrupt:
                raise
            except Exception:
                pass
        if report.language in ("cpp", "csharp") and report.phase in ("build", "build+run") and not report.failed and \
                settings.get("review", "auto") == "auto":
            with self.ui.working("Reviewing"):
                review.run_review(report, ctx, settings, client=client, ask=self.ui.confirm, out=self.ui.info)
        self.last_report = report
        self.last_check_command = command
        return report

    def show_report(self, report) -> None:
        from .check.render import render_report
        from .term import size
        cols = max(60, min(size()[0] - 1, 110))
        self.ui.out("\n".join(render_report(report, cols)))

    def run_fixes(self, selection: str) -> None:
        from .check.cli import apply_fix, parse_selection
        from .check.fixes import Context, patched_files
        from .tools.files import make_diff
        r = self.last_report
        fixes = r.fixes() if r else []
        if not fixes:
            self.ui.info("  No fixes to apply. Run a build with ! or /check first.")
            return
        chosen = parse_selection(selection or "1", len(fixes))
        if not chosen:
            self.ui.error(f"  /fix 1..{len(fixes)} (or 1-{len(fixes)}, or all)")
            return
        root, _ = self.check_settings()
        ctx = Context(root, self.ctx.cwd, r.command)
        applied = 0
        for n in chosen:
            fix = fixes[n - 1][1]
            patched = patched_files(fix, ctx)
            if not patched:
                self.ui.warn(f"  fix {n} no longer applies (the file changed)")
                continue
            for path, new in patched.items():
                diff = make_diff(ctx.text(path) or "", new, ctx.rel(path))
                self.ui.tool_call(f"edit_file({ctx.rel(path)})")
                self.ui.tool_result(f"fix {n}: {fix.description}", display=diff)
            apply_fix(fix, ctx)
            applied += 1
        if applied and r.command and r.phase in ("build", "build+run", "configure"):
            self.ui.info(f"  rebuilding to check: {r.command}")
            with self.ui.working("Rebuilding"):
                self.shell_shortcut(r.command)

    def check_command(self, rest: str) -> None:
        from .check import review, tools
        root, settings = self.check_settings()
        words = rest.split()
        if words[:1] == ["ignore"]:
            r = self.last_report
            idx = int(words[1]) if len(words) > 1 and words[1].isdigit() else 0
            if not r or not 0 < idx <= len(r.suggestions):
                self.ui.error("  /check ignore <suggestion number from the last check>")
                return
            review.ignore(root, r.suggestions[idx - 1].id)
            self.ui.info(f"  suggestion {idx} will not be shown again")
            return
        if words[:1] == ["doctor"]:
            for name, path in tools.status().items():
                self.ui.out(f"  {'✓' if path else '✗'} {name:<13} {path or 'not installed'}")
            tools.forget_answers()
            for name in [n for n, p in tools.status().items() if not p and n in tools.TOOLS]:
                tools.offer_install(name, self.ui.confirm, self.ui.info, run=self._run_suspended)
            return
        command = rest.strip() or self.last_check_command
        if not command:
            self.ui.error("  /check <build or run command>, e.g. /check cmake --build build or /check dotnet build")
            return
        with self.ui.working("Running " + command[:40]):
            self.shell_shortcut(command, explicit=True)

    def _run_suspended(self, argv: List[str]) -> int:
        import subprocess
        with self.ui.suspend():
            return subprocess.call(argv)

    def review_now(self, rest: str) -> None:
        from .check import review
        from .check.fixes import Context
        from .check.model import Report
        from .check.analyze import find_root, project_language
        language = project_language(find_root(self.ctx.cwd))
        root, settings = self.check_settings(language)
        report = Report(command=self.last_check_command, exit_code=0, language=language, phase="build",
                        cwd=str(self.ctx.cwd))
        with self.ui.working("Reviewing"):
            review.run_review(report, Context(root, self.ctx.cwd, self.last_check_command), settings,
                              client=self.client if self.agent else None, all_findings="--all" in rest,
                              explicit=True, ask=self.ui.confirm, out=self.ui.info)
        self.last_report = report
        self.show_report(report)

    def memory_note(self, note: str) -> None:
        path = self.config.project_root / "ASH.md"
        exists = path.is_file()
        with open(path, "a", encoding="utf-8") as handle:
            if not exists:
                handle.write("# ASH.md\n\nInstructions for AshCode in this project.\n\n")
            handle.write(f"- {note.strip()}\n")
        if self.agent:
            self.agent.rebuild_system_prompt()
        self.ui.info(f"  noted in {path}")

    def slash(self, line: str) -> bool:
        """Handle a /command. Returns False to quit."""
        assert self.agent
        name, _, rest = line.strip().partition(" ")
        rest = rest.strip()
        name = ALIASES.get(name.lower(), name.lower())
        ui = self.ui
        if name == "/exit":
            return False
        if name in self.custom and name not in {c[0] for c in COMMANDS}:
            self._run_safely(expand_command(self.custom[name]["body"], rest))
            return True
        if name == "/help":
            ui.out(help_text(self.custom))
        elif name == "/theme":
            self.set_theme(rest)
        elif name == "/context":
            self.show_context()
        elif name == "/cost":
            self.show_cost()
        elif name == "/rewind":
            self.rewind()
        elif name == "/export":
            self.export(rest)
        elif name == "/config":
            self.show_config()
        elif name == "/check":
            self.check_command(rest)
        elif name == "/review":
            self.review_now(rest)
        elif name == "/fix":
            self.run_fixes(rest)
        elif name == "/explain":
            from .check.catalog import explain
            text = explain(rest) if rest else None
            ui.out(text or "  /explain <code>, e.g. /explain C0201 (codes appear as error[C0201])")
        elif name == "/doctor":
            from ashai.cli import main as ashai_main
            with ui.suspend():
                ashai_main(["doctor"])
        elif name == "/clear":
            self.agent.reset()
            self.session = Session(self.config.home, self.config.project_root)
            ui.clear_screen()
            ui.info("  Started a new conversation.")
        elif name == "/compact":
            with ui.working("Compacting"):
                if self.agent.compact(focus=rest or None):
                    self.save()
        elif name == "/mode":
            if rest:
                if rest not in PERMISSION_MODES:
                    ui.error(f"  modes: {', '.join(PERMISSION_MODES)}")
                else:
                    self.permissions.mode = rest
                    ui.info(f"  permission mode: {rest}")
            else:
                ui.out(f"  permission mode: {self.permissions.mode}  (modes: {', '.join(PERMISSION_MODES)})")
        elif name == "/model":
            if rest:
                provider, model = providers.parse_model_arg(rest)
                self.switch_model(provider, model)
            else:
                from .providers import connect as conn
                choice = conn.pick(ui, self.config, (getattr(self.client, "provider", "local"), self.client.model))
                if choice:
                    self.switch_model(choice[0], choice[1])
        elif name == "/models":
            try:
                models = self.client.list_models()
                ui.out(f"  {providers.label(getattr(self.client, 'provider', 'local'))}:")
                for m in models:
                    mark = "→" if m.get("id") == self.client.model else " "
                    ctx_len = m.get("context_length") or m.get("max_model_len") or ""
                    ui.out(f"  {mark} {m.get('id')}  {('context ' + str(ctx_len)) if ctx_len else ''}")
                ui.out("  /model switches, also to Claude, OpenAI or another server.")
            except LLMError as error:
                ui.error(f"  {error}")
        elif name == "/connect":
            from .providers import connect as conn
            target = rest or ui.choose("Connect", [("Claude (Anthropic API)", "anthropic"), ("OpenAI API", "openai"),
                                                   ("An OpenAI-compatible server", "server"), ("Cancel", None)],
                                       cancel=None)
            if target and providers.normalize(target) in ("server",) or (target or "").startswith("server"):
                added = conn.add_server(ui, self.config)
                if added and ui.confirm(f"Use {added} now?"):
                    self.switch_model(added, "")
            elif target and conn.connect(ui, self.config, target):
                p = providers.normalize(target)
                if ui.confirm(f"Switch to {providers.label(p)} now?"):
                    self.switch_model(p, providers.model_for(self.config, p))
        elif name == "/effort":
            levels = ("low", "medium", "high", "xhigh", "max")
            if rest and rest not in levels + ("default",):
                ui.error("  /effort low | medium | high | xhigh | max | default")
            elif rest:
                self.agent.effort = "" if rest == "default" else rest
                self.config["effort"] = self.agent.effort
                save_user_setting("effort", self.agent.effort)
                ui.info(f"  effort: {self.agent.effort or 'the model default'}" +
                        ("" if providers.is_cloud(self.client) else
                         " (used by Claude and OpenAI models; the local AI uses /think)"))
            else:
                ui.out(f"  effort: {self.agent.effort or 'the model default (medium on Claude Opus 5.6 and Sonnet 5.6)'}\n"
                       "  low is fastest and cheapest; high, xhigh and max think longer on hard problems.")
        elif name == "/rules":
            from .rules import command as rules_command
            rules_command(self, rest)
        elif name == "/think":
            value = {"on": True, "off": False, "auto": None, "": None}.get(rest.lower(), "bad")
            if value == "bad":
                ui.error("  /think on | off | auto")
            else:
                self.agent.thinking = value
                ui.info(f"  thinking: {'model default' if value is None else ('on' if value else 'off')}")
        elif name == "/status":
            self.print_status()
        elif name == "/init":
            self._run_safely(INIT_PROMPT)
            self.agent.rebuild_system_prompt()
        elif name == "/memory":
            found = load_memory(self.config.project_root, self.config.home)
            if not found:
                ui.out("  No instruction files. Create one with /init or add notes with #<note>.")
            for item in found:
                ui.out(C.bold(f"  {item['path']}"))
                ui.out("    " + item["text"].strip().replace("\n", "\n    ")[:3000])
        elif name == "/todos":
            ui.out(render_todos(self.ctx.todos) if self.ctx.todos else "  No todos.")
        elif name == "/resume":
            if rest:
                self.resume(rest)
            else:
                for s in Session.list(self.config.home, self.config.project_root)[:15]:
                    ui.out(f"  {s['id']}  {s['updated'][:16]}  {s['messages']:>3} msgs  {s['title'][:60]}")
                ui.info("  /resume <id> to continue one")
        elif name == "/permissions":
            ui.out(f"  mode: {self.permissions.mode}")
            ui.out("  allow: " + (", ".join(self.permissions.allow) or "(none)"))
            ui.out("  deny:  " + (", ".join(self.permissions.deny) or "(none)"))
            ui.info(f"  saved rules: {self.config.local_settings_path}")
        elif name == "/rate":
            if rest not in ("good", "bad"):
                ui.error("  /rate good | bad")
            else:
                self.rate(rest)
        elif name == "/watch":
            if not rest:
                ui.error("  /watch <command>   e.g. /watch npm run dev")
            else:
                self.watch(rest)
        elif name == "/index":
            index = self.ctx.code_index or self.make_code_index()
            self.ctx.code_index = index
            stats = index.refresh(progress=ui.info)
            mode = "meaning + keywords" if index.embedder else "keywords only (no embedding model)"
            ui.info(f"  indexed {stats['files']} files ({stats['changed']} changed, "
                    f"{stats['embedded']} chunks embedded); search: {mode}")
        elif name == "/ai":
            from ashai.cli import main as ashai_main
            with ui.suspend():
                ashai_main(rest.split() or ["status"])
        else:
            ui.error(f"  unknown command {name}; /help lists them")
        return True

    def print_status(self) -> None:
        assert self.agent
        window = self.agent.detect_context_window()
        used = self.agent.estimate_tokens()
        kind, _ = pick_shell(self.ctx.shell)
        u = self.agent.usage_total
        self.ui.out(f"  model:       {self.client.model} ({providers.label(getattr(self.client, 'provider', 'local'))}) "
                    f"@ {self.client.base_url}")
        self.ui.out(f"  your code:   {'sent to ' + providers.where(self.client) if providers.is_cloud(self.client) else 'stays on this computer'}"
                    + (f"   effort: {self.agent.effort}" if self.agent.effort else ""))
        self.ui.out(f"  context:     ~{used:,} / {window:,} tokens ({used / max(window, 1) * 100:.0f}%)")
        self.ui.out(f"  tokens:      {u['prompt_tokens']:,} read, {u['completion_tokens']:,} written this session"
                    + (f" (about {money(self.agent.cost_total)})" if self.agent.cost_known else ""))
        sc = self.ctx.subcall_usage
        if sc["prompt_tokens"] or sc["completion_tokens"]:
            self.ui.out(f"  sub-calls:   {sc['prompt_tokens']:,} read, {sc['completion_tokens']:,} written (python tool)")
        if self.agent.root_slot is not None:
            self.ui.out(f"  KV slots:    this conversation on slot {self.agent.root_slot}")
        if self.agent.subcalls_on:
            self.ui.out(f"  sub-calls:   answered by {self.agent.subcalls_on}")
        self.ui.out(f"  tool calls:  {self.agent.tool_mode}   permissions: {self.permissions.mode}   shell: {kind}")
        self.ui.out(f"  cwd:         {self.ctx.cwd}")
        self.ui.out(f"  session:     {self.session.id}")
        local = self.config.get("local_ai") or {}
        if _is_local(self.client.base_url):
            self.ui.out(f"  local AI:    colibri, memory profile {local.get('memory_profile', 'balanced')} (/ai status)")

    # ---- the loop --------------------------------------------------------
    # ---- the TUI's view of the app ----------------------------------------
    def wire_ui(self) -> None:
        ui = self.ui
        ui.commands = [(n, a, d) for n, a, d in COMMANDS] + [
            (n, c.get("args", ""), c.get("description", "")) for n, c in sorted(self.custom.items())]
        ui.mode_getter = lambda: self.permissions.mode
        ui.cwd_getter = lambda: str(self.ctx.cwd)
        from . import shellmode
        ui.shell_glyph = shellmode.prompt_glyph(pick_shell(self.ctx.shell)[0])
        ui.classifier = self.classify if self.config.get("shell_detect", True) else None
        ui.interactive_check = lambda text: shellmode.is_interactive(text.lstrip("!").strip())
        ui.on_cycle_mode = self.cycle_mode
        ui.file_source = self.project_files
        ui.usage_source = lambda: (self.agent.usage_total.get("completion_tokens", 0) if self.agent else 0)
        self.update_footer()

    def update_footer(self) -> None:
        if not self.agent:
            return
        try:
            window = self.agent.detect_context_window()
            used = self.agent.estimate_tokens()
            pct = used / max(window, 1) * 100
        except Exception:
            pct = 0.0
        model = self.client.model or "?"
        if len(model) > 30:
            model = model[:29] + "…"
        cloud = providers.is_cloud(self.client)
        cost = f" · {money(self.agent.cost_total)}" if self.agent.cost_known else ""
        self.ui.footer_right = f"{'☁ ' if cloud else ''}{model}{cost} · {pct:.0f}% context"

    def cycle_mode(self) -> str:
        order = ["default", "accept-edits", "plan"] + (["yolo"] if self.started_yolo else [])
        current = self.permissions.mode
        nxt = order[(order.index(current) + 1) % len(order)] if current in order else "default"
        self.permissions.mode = nxt
        return nxt

    def project_files(self) -> List[str]:
        """Paths for @ completion, refreshed in the background every 30 seconds."""
        import threading
        now = time.monotonic()
        if now - self._files_at > 30 and self._files_lock.acquire(blocking=False):
            self._files_at = now

            def scan() -> None:
                from .tools.search import walk_files
                root = self.config.project_root
                found: List[str] = []
                try:
                    for path in walk_files(root):
                        found.append(path.relative_to(root).as_posix())
                        if len(found) >= 20000:
                            break
                except OSError:
                    pass
                found.sort(key=lambda p: (p.count("/"), p))
                self._files = found
                self._files_lock.release()
            threading.Thread(target=scan, daemon=True).start()
        return self._files

    # ---- commands with their own screens -----------------------------------
    def set_theme(self, rest: str) -> None:
        ui = self.ui
        original = themes.current
        arg = rest.split()
        if arg and arg[0] == "paint":
            on = (arg[1] if len(arg) > 1 else ("off" if original.paint else "on")) in ("on", "true", "yes", "1")
            if original.paint and not on:
                sys.stdout.write(themes.Theme.unpaint_sequence())
            original.paint = on
            save_user_setting("paint_background", on)
            sys.stdout.write(original.paint_sequence())
            sys.stdout.flush()
            ui.info(f"  terminal background painting {'on' if on else 'off'}")
            return
        if arg and arg[0] in themes.THEME_NAMES:
            value = arg[0]
        else:
            options = [("Dark · black and red", "dark"), ("Light · white with blue and cyan", "light"),
                       ("Auto · follow the terminal", "auto")]
            current = [v for _, v in options].index(original.setting) if original.setting in themes.THEME_NAMES else 2

            def preview(value: str) -> None:
                themes.use(themes.Theme(name=themes.resolve(value), setting=value, depth=original.depth,
                                        paint=original.paint))
                if original.paint:
                    sys.stdout.write(themes.current.paint_sequence())

            def sample() -> List[str]:
                t = themes.current
                return [t.style("● ", "ok", bold=True) + t.style("Update", bold=True) + t.style("(app.py)", "dim"),
                        t.style("  ⎿  ", "faint") + t.style("Edited app.py (+1 -1)", "dim"),
                        t.style("   12 ", "faint") + t.style(" - ", "error", bg="bg_del") +
                        t.style("return total   ", "text", bg="bg_del"),
                        t.style("   12 ", "faint") + t.style(" + ", "ok", bg="bg_add") +
                        t.style("return round(total, 2)", "text", bg="bg_add"),
                        t.style("› ", "accent", bold=True) + "fix the rounding bug " +
                        t.style("/theme", "accent2") + t.style("  · " + themes.DESCRIPTIONS[t.name], "dim")]
            value = ui.choose("Colour theme", options, sample, selected=current, cancel=None, on_change=preview)
            if value is None:
                themes.use(original)
                if original.paint:
                    sys.stdout.write(original.paint_sequence())
                return
        themes.use(themes.Theme(name=themes.resolve(value), setting=value, depth=original.depth,
                                paint=original.paint))
        if original.paint:
            sys.stdout.write(themes.current.paint_sequence())
        path = save_user_setting("theme", value)
        ui.info(f"  theme: {value} ({themes.DESCRIPTIONS[value]}); saved in {path}")

    def show_context(self) -> None:
        assert self.agent
        t = themes.current
        agent = self.agent
        window = max(1, agent.detect_context_window())
        system = len(agent.system_prompt) / 4
        tools = len(json.dumps(self.registry.schemas())) / 4 if agent.tool_mode == "native" else 0
        total = max(agent.estimate_tokens(), system + tools)
        messages = max(0.0, total - system - tools)
        free = max(0.0, window - total)
        cells = 50
        parts = [("system prompt", system, "accent"), ("tool definitions", tools, "accent2"),
                 ("messages", messages, "deep"), ("free", free, "faint")]
        bar = ""
        for label, n, role in parts:
            k = round(n / window * cells)
            bar += t.style(("░" if label == "free" else "█") * k, role)
        rows = [t.style("Context", "accent", bold=True) + t.style(f"  {int(total):,} of {window:,} tokens "
                                                                f"({total / window * 100:.0f}%)", "dim"), "  " + bar]
        for label, n, role in parts:
            rows.append("  " + t.style("■", role) + f" {label:<18}" + t.style(f"{int(n):>9,} tokens  "
                                                                       f"{n / window * 100:4.1f}%", "dim"))
        threshold = float(self.config.get("compact_threshold") or 0.8)
        if self.config.get("auto_compact", True):
            rows.append(t.style(f"  auto-compact at {threshold * 100:.0f}% ({int(window * threshold):,} tokens); "
                                "/compact does it now", "faint"))
        self.ui.out("\n".join(rows))

    def show_cost(self) -> None:
        assert self.agent
        t = themes.current
        u = self.agent.usage_total
        sc = self.ctx.subcall_usage
        minutes = (time.monotonic() - self.started) / 60
        rows = [t.style("This session", "accent", bold=True),
                f"  read     {u['prompt_tokens']:>12,} tokens",
                f"  written  {u['completion_tokens']:>12,} tokens"]
        if sc["prompt_tokens"] or sc["completion_tokens"]:
            rows.append(f"  sub-calls {sc['prompt_tokens']:>11,} read · {sc['completion_tokens']:,} written")
        rows.append(f"  time     {minutes:>12.1f} minutes")
        if self.agent.cost_known:
            rows.append(f"  cost     {money(self.agent.cost_total):>12}  (an estimate; your bill from "
                        f"{providers.where(self.client)} is the real number)")
        if not providers.is_cloud(self.client):
            rows.append(t.style("  The model runs on this PC: no API charges.", "dim"))
        elif not self.agent.cost_known:
            rows.append(t.style(f"  {providers.where(self.client)} bills these tokens; AshCode does not know this "
                                "model's price (add it under \"prices\" in settings).", "dim"))
        self.ui.out("\n".join(rows))

    def user_turns(self) -> List[tuple]:
        """(index in messages, the text as typed) for each message the user wrote."""
        assert self.agent
        turns = []
        for i, m in enumerate(self.agent.messages):
            content = m.get("content")
            if m.get("role") != "user" or not isinstance(content, str):
                continue
            if content.startswith(("[Request interrupted", "<tool_response", "I'm running `")):
                continue
            turns.append((i, re.split(r"\n\n<(?:file|directory) path=", content)[0]))
        return turns

    def rewind(self) -> None:
        assert self.agent
        turns = self.user_turns()
        if not turns:
            self.ui.info("  Nothing to rewind yet.")
            return
        options = []
        for index, text in reversed(turns[-25:]):
            first = text.strip().splitlines()[0] if text.strip() else "(empty)"
            options.append((truncate(first, 72), index))
        options.append(("Cancel", None))
        choice = self.ui.choose("Rewind the conversation", options,
                                ["Pick a message: the conversation goes back to just before it, and the message",
                                 "returns to the input box to edit. Files on disk are not changed."], cancel=None)
        if choice is None:
            return
        text = next(t for i, t in turns if i == choice)
        dropped = len(self.agent.messages) - choice
        self.agent.messages = self.agent.messages[:choice]
        self.save()
        self.ui.info(f"  rewound: {dropped} message{'s' if dropped != 1 else ''} removed (files on disk unchanged)")
        self.ui.prefill(text)
        self.update_footer()

    def export(self, target: str) -> None:
        assert self.agent
        path = Path(target).expanduser() if target else self.ctx.cwd / f"ashcode-{self.session.id}.md"
        if not path.is_absolute():
            path = self.ctx.cwd / path
        lines = [f"# AshCode conversation {self.session.id}", "",
                 f"{self.client.model} · {time.strftime('%Y-%m-%d %H:%M')} · {self.ctx.cwd}", ""]
        for m in self.agent.messages:
            role, content = m.get("role"), m.get("content") or ""
            if not isinstance(content, str):
                content = json.dumps(content, ensure_ascii=False)
            if role == "user":
                lines += ["## You", "", content, ""]
            elif role == "assistant":
                lines += ["## AshCode", "", content, ""]
                for call in m.get("tool_calls") or []:
                    fn = call.get("function") or {}
                    lines.append(f"- `{fn.get('name')}({truncate(str(fn.get('arguments', '')), 200)})`")
                lines.append("")
            elif role == "tool":
                lines += [f"<details><summary>{m.get('name', 'tool')} result</summary>", "", "```",
                          content[:4000], "```", "</details>", ""]
        try:
            path.write_text("\n".join(lines), encoding="utf-8")
        except OSError as error:
            self.ui.error(f"  could not write {path}: {error}")
            return
        self.ui.info(f"  saved the conversation to {path}")

    def show_config(self) -> None:
        t = themes.current
        rows = [t.style("Settings in use", "accent", bold=True)]
        for key in ("base_url", "model", "permission_mode", "tool_mode", "theme", "paint_background",
                    "show_thinking", "auto_compact", "compact_threshold", "max_turns", "shell"):
            value = self.permissions.mode if key == "permission_mode" else (
                themes.current.setting if key == "theme" else self.config.get(key))
            rows.append(f"  {key:<20}{t.style(str(value), 'accent2')}")
        rows += ["", t.style("Files (later ones win)", "accent", bold=True),
                 f"  user      {self.config.home / 'settings.json'}",
                 f"  project   {self.config.project_root / '.ash' / 'settings.json'}",
                 f"  personal  {self.config.local_settings_path}",
                 t.style("  ASHCODE_* environment variables and command-line flags override them.", "dim")]
        self.ui.out("\n".join(rows))

    def banner(self) -> None:
        window = self.agent.detect_context_window() if self.agent else 0
        host = urlparse(self.client.base_url).netloc or self.client.base_url
        engine = "colibri · " if _is_local(self.client.base_url) else ""
        cwd = str(self.ctx.cwd)
        home = str(Path.home())
        if cwd.startswith(home):
            cwd = "~" + cwd[len(home):]
        server = f"{engine}{host}" + (f" · {window // 1000}k context" if window else "")
        if os.environ.get("ASHCODE_DEMO"):
            server = "built-in demo: scripted answers, no model (the tools are real)"
        if providers.is_cloud(self.client) and not os.environ.get("ASHCODE_DEMO"):
            size = (f"{window / 1_000_000:g}M" if window >= 1_000_000 else f"{window // 1000}k") if window else ""
            server = (f"{providers.label(getattr(self.client, 'provider', 'server'))} · {host}" +
                      (f" · {size} context" if size else "") +
                      f" · your code is sent to {providers.where(self.client)}")
        facts = [("model", self.client.model or "?"), ("server", server),
                 ("folder", cwd), ("mode", self.permissions.mode)]
        tips = []
        if not load_memory(self.config.project_root, self.config.home):
            tips.append("/init writes ASH.md")
        tips += ["/ commands", "@ files", "commands run as typed (tab flips)", "! Enter: shell mode", "esc interrupts"]
        if os.environ.get("ASHCODE_DEMO"):
            tips = ['try "explain cart.py"', '"fix the failing test"', '"write a long answer" + esc'] + tips[-4:]
        rules = self.rules_in_use()
        if rules:
            facts.append(("rules", rules))
        self.ui.welcome(f"AshCode {__version__}", "your coding agent" if providers.is_cloud(self.client)
                        else "your local coding agent", facts, tips)

    def rules_hint(self) -> None:
        """One line when a rules file changed since the current model's last rules check."""
        try:
            from .rules import check as rules_check, fingerprint, for_language
            lang = rules_check._language(self)
            if not lang:
                return
            earlier = rules_check.previous(self.config.home, getattr(self.client, "provider", "local"),
                                           self.client.model, lang)
            now = fingerprint(for_language(lang, self.config.project_root, self.config.home))
            if earlier and earlier[0].get("rules") != now:
                self.ui.info(f"  (the {rules_check.LANG_NAMES.get(lang, lang)} rules changed since {self.client.model}'s "
                             f"last rules check, {earlier[0]['passed']}/{earlier[0]['total']}: /rules check)")
        except Exception:
            pass

    def rules_in_use(self) -> str:
        try:
            from .rules import active
            return ", ".join(r.describe() for r in active(self.config.project_root, self.config.home))
        except Exception:
            return ""

    def repl(self, first: Optional[str] = None, resume: Optional[str] = None,
             pick_theme: bool = False) -> int:
        from .tui import REWIND, TUI
        fancy = isinstance(self.ui, TUI)
        if not fancy:
            self._setup_readline()
        self.wire_ui()
        self.ui.start()
        try:
            self.ui.set_title(f"AshCode · {self.ctx.cwd.name or self.ctx.cwd}")
            if pick_theme:
                self.set_theme("")
            self._settle_privacy()
            self.banner()
            self.rules_hint()
            from .launcher import offer_windows_setup
            offer_windows_setup(self.ui, self.config)
            if resume is not None:
                self._pick_resume(resume)
            self.project_files()
            if first:
                self.ui.echo_user(first)
                self._run_safely(first)
            return self._loop(REWIND)
        finally:
            self.ui.stop()

    def _pick_resume(self, resume: str) -> None:
        if resume:
            self.resume(resume)
            return
        sessions = Session.list(self.config.home, self.config.project_root)[:15]
        if not sessions:
            self.ui.warn("No saved conversations for this project.")
            return
        options = [(f"{s['updated'][:16]}  {s['messages']:>3} msgs  {s['title'][:60]}", s["id"]) for s in sessions]
        choice = self.ui.choose("Resume a conversation", options + [("Start a new one", None)], cancel=None)
        if choice:
            self.resume(choice)

    def _loop(self, rewind_token: str) -> int:
        last_interrupt = 0.0
        while True:
            try:
                line = self.ui.read_line()
            except KeyboardInterrupt:
                now = time.monotonic()
                if now - last_interrupt < 2:
                    self.ui.out("")
                    return 0
                last_interrupt = now
                self.ui.info("\n  (Ctrl+C again to quit)")
                continue
            if line is None:
                return 0
            if line == rewind_token:
                self.rewind()
                continue
            forced_message = line.startswith("\x01")     # looked like a command; you chose to send it
            if forced_message:
                line = line[1:]
            text = line.strip()
            if not text:
                continue
            if text == "!" and not self._fancy():       # plain UI: ! on its own toggles shell mode
                self.ui.set_shell_mode(not getattr(self.ui, "shell_sticky", False))
                self.ui.info("  shell mode " + ("on: every line runs as a command (! again to leave)"
                                                if self.ui.shell_sticky else "off"))
                continue
            route = self.route_line(text, forced_message)
            command = text[1:].strip() if text.startswith("!") else text
            self.ui.echo_user(command.lstrip("!").strip() if route == "command" else line.rstrip(),
                              command=route == "command")
            try:
                if route == "slash":
                    if not self.slash(text):
                        return 0
                elif route == "exit":
                    return 0
                elif route == "help":
                    self.slash("/help")
                elif route == "command":
                    if not self.run_user_command(command):
                        return 0
                elif route == "memory":
                    self.memory_note(text[1:])
                else:
                    self._run_safely(line)
            except KeyboardInterrupt:
                self.ui.end_turn()
                self.ui.warn("  ⎿  Interrupted.")
            self.update_footer()

    def hand_over(self, command: str) -> int:
        """Give the window to a program that needs the keyboard; come back when it exits."""
        from .tools.shell import run_interactive
        from .ui import setup_console
        name = command.split()[0] if command.split() else command
        self.ui.info(f"  {name} has the window now; AshCode comes back when it exits")
        with self.ui.suspend():
            code = run_interactive(command, self.ctx.cwd, self.ctx.shell)
            setup_console()                        # the program may have switched terminal modes off
        self.ui.tool_call(f"bash({command})")
        self.ui.tool_result(f"back in AshCode ({name} exited with code {code})", is_error=code not in (0, 130))
        self.pending_notes.append(f"I ran `{command}` myself, interactively in the terminal (exit code {code}); "
                                  "its screen was not captured.")
        return code

    def _fancy(self) -> bool:
        from .tui import TUI
        return isinstance(self.ui, TUI)

    def classify(self, text: str) -> str:
        from . import shellmode
        cwd = self.ctx.cwd
        words = text.strip().split()
        if words and words[0].lower() in ("csc", "csc.exe"):
            from .check.tools import find_csc
            if find_csc():          # Visual Studio's csc, even outside a Developer Command Prompt
                return "command"
        return shellmode.classify(text, exists=lambda p: (cwd / p).exists())

    def route_line(self, text: str, forced_message: bool = False) -> str:
        """command | slash | memory | exit | help | message. The live screen has already decided
        commands (they arrive starting with !); the plain UI decides here."""
        if forced_message:
            return "message"
        if text.startswith("!"):
            return "command"
        if text.startswith("/") and not text.startswith("//"):
            return "slash"
        if getattr(self.ui, "shell_sticky", False) and not self._fancy():
            return "command"
        if text.startswith("#") and len(text) > 1 and not text.startswith("#!"):
            return "memory"
        low = text.lower()
        if low in ("exit", "quit"):
            return "exit"
        if low == "help":
            return "help"
        if self._fancy() or not self.config.get("shell_detect", True):
            return "message"
        return "command" if self.classify(text) == "command" else "message"

    def run_user_command(self, command: str) -> bool:
        """A command you typed. False to quit AshCode."""
        from . import shellmode
        forced = command.startswith("!")           # !!command: hand the window over, whatever it is
        if forced:
            command = command[1:].strip()
        if command and (forced or shellmode.is_interactive(command)):
            self.hand_over(command)
            return True
        low = command.strip().lower()
        if low in ("cls", "clear"):
            self.ui.clear_screen()
            return True
        if low in ("exit", "quit"):
            if getattr(self.ui, "shell_sticky", False):
                self.ui.set_shell_mode(False)
                return True
            return False
        if not command.strip():
            return True
        with self.ui.working("Running " + command[:40]):
            self.shell_shortcut(command)
        return True

    def _run_safely(self, text: str) -> None:
        try:
            with self.ui.working():
                try:
                    self.send(text)
                except KeyboardInterrupt:
                    self.ui.end_turn()
                    self.ui.warn("  ⎿  Interrupted.")
        except KeyboardInterrupt:   # an interrupt that arrived just as the request finished
            pass
        self.update_footer()

    def _setup_readline(self) -> None:
        try:
            import readline  # noqa: F401  (not on plain Windows Python; input() still works)
        except ImportError:
            return
        import readline as rl
        history = self.config.home / "history"
        try:
            history.parent.mkdir(parents=True, exist_ok=True)
            if history.exists():
                rl.read_history_file(str(history))
            rl.set_history_length(2000)
            import atexit
            atexit.register(lambda: _write_history(rl, history))
        except OSError:
            pass

        def complete(text: str, state: int):
            options = [c for c in SLASH_COMMANDS if c.startswith(text)] if text.startswith("/") else []
            return options[state] if state < len(options) else None

        rl.set_completer(complete)
        rl.set_completer_delims(" \t\n")
        rl.parse_and_bind("tab: complete")


def _stdin_has_input(waiting_ok: bool) -> bool:
    """Is something piped in? (`git diff | ashcode -p "review this"`)

    A stdin that is a pipe nobody writes to (some IDEs, CI runners) must not block
    us, so with a prompt given we only read data that is already there.
    """
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return False
        import stat
        mode = os.fstat(sys.stdin.fileno()).st_mode
        if stat.S_ISREG(mode):
            return True
        if waiting_ok:
            return True
        if os.name == "nt":
            return False
        import select
        ready, _, _ = select.select([sys.stdin], [], [], 0.3)
        return bool(ready)
    except (OSError, ValueError):
        return False


def _write_history(rl, path: Path) -> None:
    try:
        rl.write_history_file(str(path))
    except OSError:
        pass


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="ashcode",
        description="AshCode: a local coding agent in your terminal (Claude Code-style), "
                    "running on a local model through colibri.",
        epilog="Local AI: `ashcode setup` installs colibri and the best model for this PC; "
               "`ashcode ai <cmd>` runs ashai commands (status, start, stop, models, doctor). "
               "No model yet? `ashcode demo` shows AshCode at work with scripted answers.")
    ap.add_argument("prompt", nargs="*", help="a first message (with -p: the whole task)")
    ap.add_argument("-p", "--print", action="store_true", help="run the prompt, print the answer, exit")
    ap.add_argument("-c", "--continue", dest="cont", action="store_true", help="continue the last conversation")
    ap.add_argument("-r", "--resume", nargs="?", const="", metavar="ID", help="resume a saved conversation")
    ap.add_argument("--provider", help="local, claude, openai or server:<name> (default: the last one used)")
    ap.add_argument("--model", help="model id (default: the provider's last one, or the first the server lists)")
    ap.add_argument("--base-url", help="OpenAI-compatible base URL (default http://127.0.0.1:8000/v1)")
    ap.add_argument("--api-key", help="API key, if the server wants one")
    ap.add_argument("--mode", choices=PERMISSION_MODES, help="permission mode")
    ap.add_argument("--yolo", action="store_true", help="same as --mode yolo: never ask")
    ap.add_argument("--tool-mode", choices=("auto", "native", "text"), help="how tools are called")
    ap.add_argument("--max-turns", type=int, help="model calls per message")
    ap.add_argument("--think", dest="thinking", action="store_true", default=None, help="ask the model to reason")
    ap.add_argument("--no-think", dest="thinking", action="store_false", help="ask the model not to reason")
    ap.add_argument("--no-auto-start", action="store_true", help="do not start the local AI by itself")
    ap.add_argument("--output-format", choices=("text", "json"), default="text", help="with -p")
    ap.add_argument("--log-trajectory", metavar="FILE", help="append this run's conversation to FILE (JSONL)")
    ap.add_argument("--theme", choices=themes.THEME_NAMES, help="colours: dark (black and red), light (white and "
                                                                "blue), auto")
    ap.add_argument("--plain", action="store_true", help="the plain line-by-line UI instead of the live one")
    ap.add_argument("--pick", action="store_true", help="ask which project folder to open (AshCode.exe does this)")
    ap.add_argument("--version", action="version", version=f"ashcode {__version__}")
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    setup_console()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "check":
        from .check.cli import main as check_main
        return check_main(argv[1:])
    if argv and argv[0] == "explain":
        from .check.cli import explain_main
        return explain_main(argv[1:])
    if argv and argv[0] in ("demo", "--demo"):
        from .demo import main as demo_main
        return demo_main(argv[1:])
    if argv and argv[0] == "connect":
        return connect_main(argv[1:])
    if argv and argv[0] in ("setup-windows", "remove-windows"):
        from .launcher import setup_windows_main
        return setup_windows_main(["remove"] if argv[0] == "remove-windows" else [])
    if argv and argv[0] in ("ai", "setup", "install", "doctor"):
        from ashai.cli import main as ashai_main
        sub = argv[1:] if argv[0] == "ai" else (["install"] + argv[1:] if argv[0] in ("setup", "install") else argv)
        return ashai_main(sub)
    args = build_parser().parse_args(argv)
    from . import launcher
    launcher.remember_repo()
    if args.pick and not args.print and use_tui(args):
        choice = launcher.choose_project_interactive()
        if choice is None:
            return 0
        if choice == "demo":
            from .demo import main as demo_main
            return demo_main([])
        os.chdir(choice)
    provider = providers.normalize(args.provider) if args.provider else None
    if args.base_url and not provider:
        provider = "local"          # an explicit URL means an OpenAI-compatible server, as before
    if os.environ.get("ASHCODE_DEMO"):
        provider = "local"
    if args.model and not provider:
        guessed, _ = providers.parse_model_arg(args.model)
        provider = guessed
    model_override = args.model
    if provider and provider != "local" and args.model:
        model_override = None       # a cloud model is remembered per provider, below
    overrides: Dict[str, Any] = {
        "provider": provider,
        "model": model_override, "base_url": args.base_url, "api_key": args.api_key,
        "permission_mode": "yolo" if args.yolo else args.mode, "tool_mode": args.tool_mode,
        "max_turns": args.max_turns, "thinking": args.thinking,
    }
    if args.no_auto_start:
        overrides["auto_start_local_ai"] = False
    if os.environ.get("ASHCODE_DEMO"):   # the stand-in model: no side servers, nothing recorded for training
        overrides.update(sense={"enabled": False}, mini={"enabled": False}, trajectories={"enabled": False})
    if args.theme:
        overrides["theme"] = args.theme
    config = load_config(overrides)
    if provider and provider != "local" and args.model:
        section = "servers" if provider.startswith("server:") else "providers"
        key = provider.split(":", 1)[1] if provider.startswith("server:") else provider
        entries = dict(config.get(section) or {})
        entries[key] = dict(entries.get(key) or {}, model=args.model)
        config[section] = entries

    prompt = " ".join(args.prompt).strip()
    if _stdin_has_input(waiting_ok=not prompt):
        piped = sys.stdin.read()
        if piped.strip():
            prompt = (prompt + "\n\n" + piped).strip() if prompt else piped
            args.print = True

    if args.print:
        themes.configure(config.get("theme") or "auto", detect=False)
        ui: UI = QuietUI(quiet=args.output_format == "json") if args.output_format == "json" else UI(
            show_thinking=False, interactive=False)
        if args.output_format != "json":
            ui.quiet = False
        app = App(config, args, ui)
        if not prompt:
            print("error: -p needs a prompt", file=sys.stderr)
            return 2
        if not app.connect():
            return 1
        if args.cont or args.resume is not None:
            app.resume(args.resume or None)
        started = time.monotonic()
        answer = app.send(prompt)
        if args.output_format == "json":
            assert app.agent
            print(json.dumps({"result": answer, "model": app.client.model, "session_id": app.session.id,
                              "seconds": round(time.monotonic() - started, 1),
                              "usage": app.agent.usage_total,
                              **({"cost_usd": round(app.agent.cost_total, 4)} if app.agent.cost_known else {}),
                              "provider": getattr(app.client, "provider", "local"),
                              "subcall_usage": app.ctx.subcall_usage,
                              **({"error": app.agent.last_error} if app.agent.last_error else {})}, indent=2))
        return 1 if app.agent and app.agent.last_error else 0

    fancy = use_tui(args)
    pick_theme = fancy and "theme" not in _user_settings(config) and not os.environ.get("ASHCODE_THEME")
    themes.configure(config.get("theme") or "auto", paint=bool(config.get("paint_background")),
                     detect=sys.stdout.isatty())
    if fancy:
        from .tui import TUI
        ui = TUI(show_thinking=bool(config.get("show_thinking", True)), history_path=config.home / "prompt_history.jsonl")
    else:
        ui = UI(show_thinking=bool(config.get("show_thinking", True)), interactive=True)
    app = App(config, args, ui)
    if not os.environ.get("ASHCODE_DEMO") and (args.pick or launcher.looks_like_project(Path.cwd())):
        launcher.remember_project(Path.cwd())
    try:
        if not app.connect():
            if fancy and (args.pick or os.environ.get("ASHCODE_LAUNCHER")):
                return no_model_menu(ui, argv)
            ui.stop()
            return 1
    except KeyboardInterrupt:
        ui.stop()
        return 130
    resume = None
    if args.cont:
        resume = "\x00latest"
    elif args.resume is not None:
        resume = args.resume
    if resume == "\x00latest":
        app.resume(None)
        resume = None
    return app.repl(prompt or None, resume=resume, pick_theme=pick_theme)


def no_model_menu(ui: UI, argv: List[str]) -> int:
    """Started with a double-click but no model answers: set it up, try the demo, or quit."""
    ui.start()
    choice = ui.choose("No model is running yet", [
        ("Set up the local AI now (downloads an open model; takes a while)", "setup"),
        ("Connect Claude (Anthropic API key or sign-in)", "anthropic"),
        ("Connect OpenAI (API key)", "openai"),
        ("Try AshCode with the demo model (no download)", "demo"), ("Quit", "quit")],
        ["AshCode needs a model to talk to. The local AI (colibri and an open model) is not installed",
         "yet, or it did not start. The messages above say which. Claude and OpenAI run in the cloud:",
         "your code is sent to them and each request is billed to your account."], cancel="quit")
    if choice in ("anthropic", "openai"):
        from .providers import connect as conn
        config = load_config()
        ok = conn.connect(ui, config, choice)
        ui.stop()
        if ok:
            save_user_setting("provider", choice)
            return main([a for a in argv if a != "--pick"] + ["--provider", choice])
        return 1
    ui.stop()
    if choice == "demo":
        from .demo import main as demo_main
        return demo_main([])
    if choice == "setup":
        from ashai.cli import main as ashai_main
        code = ashai_main(["install"])
        if code == 0:
            print("\nThe local AI is ready. Starting AshCode…\n")
            return main([a for a in argv if a != "--pick"])
        try:
            input("\nSetup did not finish. Press Enter to close. ")
        except EOFError:
            pass
        return code
    return 0


def connect_main(argv: List[str]) -> int:
    """`ashcode connect claude|openai|server`: sign in or save a key, outside a session."""
    from .providers import connect as conn
    target = argv[0] if argv else ""
    if target in ("", "-h", "--help"):
        print("usage: ashcode connect claude | openai | server\n\n"
              "Sign in to Claude (browser sign-in or an API key) or OpenAI (an API key), or add an\n"
              "OpenAI-compatible server. Keys go into the system's credential store.")
        return 0 if target else 2
    ui = UI(show_thinking=False, interactive=True)
    config = load_config()
    provider = providers.normalize(target)
    if not conn.connect(ui, config, provider):
        return 1
    if provider in ("anthropic", "openai") and ui.confirm(f"Use {providers.label(provider)} from now on?"):
        save_user_setting("provider", provider)
        print(f"AshCode will start with {providers.label(provider)}. `ashcode --provider local` goes back.")
    return 0


def use_tui(args: argparse.Namespace) -> bool:
    """The full-screen-style UI needs a real terminal on both ends."""
    if getattr(args, "plain", False) or os.environ.get("ASHCODE_PLAIN_UI") or os.environ.get("TERM") == "dumb":
        return False
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def _user_settings(config: Config) -> Dict[str, Any]:
    try:
        return json.loads((config.home / "settings.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}
