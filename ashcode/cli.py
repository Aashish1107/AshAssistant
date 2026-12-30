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
from .agent import Agent
from .config import PERMISSION_MODES, Config, load_config
from .llm import ChatClient, LLMError
from .permissions import Permissions
from .prompts import INIT_PROMPT, load_memory
from .session import Session
from .tools import ToolContext, ToolRegistry, default_tools
from .tools.shell import pick_shell, run_command
from .tools.todo import render_todos
from .ui import BANNER, C, UI, QuietUI, setup_console

HELP = """Commands:
  /help                 this help
  /clear                start a new conversation
  /compact [focus]      summarize the conversation to free context
  /mode [name]          permission mode: default | accept-edits | plan | yolo
  /model [id]           show or switch the model (/models lists them)
  /think [on|off|auto]  the model's reasoning
  /status               model, server, context use, local AI
  /init                 write an ASH.md with this project's commands and layout
  /memory               show the instruction files in use
  /todos                the current plan
  /resume [id]          list saved conversations or resume one
  /permissions          the allow/deny rules
  /watch <command>      run a command; AshCode wakes only when its output changes meaning or errors
  /index                (re)build the code-search index
  /rate good|bad        label the last request for training (with trajectories on)
  /ai <cmd>             the local AI: /ai status | start | stop | models | doctor | sense
  /exit                 quit (also Ctrl+D)

Shortcuts:
  !<command>            run a shell command yourself; its output is shared with AshCode
  #<note>               add a note to this project's ASH.md
  @path/to/file         include a file's content in your message
  \\ at the end of a line continues the message; \"\"\" starts and ends a multi-line block
  Ctrl+C                interrupt AshCode (twice at the prompt to quit)"""

SLASH_COMMANDS = ["/help", "/clear", "/compact", "/mode", "/model", "/models", "/think", "/status",
                  "/init", "/memory", "/todos", "/resume", "/permissions", "/ai", "/exit", "/quit", "/watch", "/index", "/rate",
                  "/context", "/usage"]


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
        self.client = ChatClient(config["base_url"], config.get("api_key", "local"), config.get("model", ""),
                                 timeout=float(config.get("request_timeout") or 3600))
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
        watcher = Watcher(self.embedder(), z=float(self.sense_settings.get("watch_z", 3.0)))
        how = "meaning changes and errors" if watcher.embedder else "errors (no embedding model)"
        self.ui.info(f"  watching `{command}`: AshCode wakes on {how}. Ctrl+C stops.")

        def wake(text: str, reason: str) -> None:
            self.ui.warn(f"  ⚡ woke: {reason}")
            self._run_safely(f"I'm running `{command}` and watching its output. A new part of it woke you "
                             f"because {reason}:\n```\n{text[-6000:]}\n```\nIf something is wrong, find the "
                             "cause and fix it; if it is fine, say so in one line.")

        def tick(windows: int, wakes: int) -> None:
            if self.ui.interactive and not self.ui.quiet:
                sys.stdout.write(C.dim(f"\r  {windows} output windows read, {wakes} woke AshCode") + "\033[K")
                sys.stdout.flush()
        try:
            code = watcher.run(command, self.ctx.cwd, wake, tick)
            self.ui.info(f"\n  `{command}` exited with code {code}; {watcher.wakes}/{watcher.windows} windows woke AshCode")
        except KeyboardInterrupt:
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
        if not ensure_server(self.config, self.client, self.ui):
            return False
        self.ensure_mini()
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

    def save(self) -> None:
        if self.agent:
            self.session.save(self.agent.messages, {"model": self.client.model, "base_url": self.client.base_url,
                                                     "cwd": str(self.ctx.cwd)})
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
    def shell_shortcut(self, command: str) -> None:
        code, output, new_cwd, timed_out = run_command(command, self.ctx.cwd, 600, self.ctx.shell)
        if new_cwd:
            self.ctx.cwd = new_cwd
        self.ui.out(output)
        if code:
            self.ui.info(f"[exit code {code}]")
        shown = output if len(output) < 8000 else output[:4000] + "\n...\n" + output[-4000:]
        self.pending_notes.append(f"I ran `{command}` myself (exit code {code}). Output:\n```\n{shown}\n```")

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
        name = name.lower()
        ui = self.ui
        if name in ("/exit", "/quit"):
            return False
        if name == "/help":
            ui.out(HELP)
        elif name == "/clear":
            self.agent.reset()
            self.session = Session(self.config.home, self.config.project_root)
            ui.info("  Started a new conversation.")
        elif name == "/compact":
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
        elif name in ("/model", "/models"):
            if rest and name == "/model":
                self.client.model = rest
                self.agent.rebuild_system_prompt()
                ui.info(f"  model: {rest}")
            else:
                try:
                    models = self.client.list_models()
                    for m in models:
                        mark = "→" if m.get("id") == self.client.model else " "
                        ctx_len = m.get("context_length") or m.get("max_model_len") or ""
                        ui.out(f"  {mark} {m.get('id')}  {('context ' + str(ctx_len)) if ctx_len else ''}")
                except LLMError as error:
                    ui.error(f"  {error}")
        elif name == "/think":
            value = {"on": True, "off": False, "auto": None, "": None}.get(rest.lower(), "bad")
            if value == "bad":
                ui.error("  /think on | off | auto")
            else:
                self.agent.thinking = value
                ui.info(f"  thinking: {'model default' if value is None else ('on' if value else 'off')}")
        elif name in ("/status", "/context", "/usage"):
            self.print_status()
        elif name == "/init":
            self.send(INIT_PROMPT)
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
        self.ui.out(f"  model:       {self.client.model} @ {self.client.base_url}")
        self.ui.out(f"  context:     ~{used:,} / {window:,} tokens ({used / max(window, 1) * 100:.0f}%)")
        self.ui.out(f"  tokens:      {u['prompt_tokens']:,} read, {u['completion_tokens']:,} written this session")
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
    def read_input(self) -> Optional[str]:
        prompt = C.bold("> ") if C.on else "> "
        try:
            line = input(prompt)
        except EOFError:
            return None
        if line.strip() == '"""':
            lines = []
            while True:
                try:
                    more = input("… ")
                except EOFError:
                    break
                if more.strip() == '"""':
                    break
                lines.append(more)
            return "\n".join(lines)
        while line.endswith("\\"):
            try:
                line = line[:-1] + "\n" + input("… ")
            except EOFError:
                break
        return line

    def banner(self) -> None:
        ui = self.ui
        ui.out(C.orange(BANNER.rstrip("\n")))
        ui.out(f"  {C.bold('AshCode')} v{__version__} · your local coding agent")
        ui.out(C.dim(f"  model {self.client.model} · {self.client.base_url} · context "
                     f"{self.agent.detect_context_window() if self.agent else '?'} tokens"))
        ui.out(C.dim(f"  {self.ctx.cwd} · permissions: {self.permissions.mode} · /help for commands"))
        if not load_memory(self.config.project_root, self.config.home):
            ui.out(C.dim("  tip: /init writes an ASH.md so AshCode knows this project's commands"))
        ui.out("")

    def repl(self, first: Optional[str] = None) -> int:
        self._setup_readline()
        self.banner()
        last_interrupt = 0.0
        if first:
            self.ui.out(C.bold("> ") + first)
            self._run_safely(first)
        while True:
            try:
                line = self.read_input()
            except KeyboardInterrupt:
                now = time.monotonic()
                if now - last_interrupt < 2:
                    self.ui.out("")
                    return 0
                last_interrupt = now
                self.ui.info("\n  (Ctrl+C again to quit)")
                continue
            if line is None:
                self.ui.out("")
                return 0
            text = line.strip()
            if not text:
                continue
            if text.startswith("/") and not text.startswith("//"):
                if not self.slash(text):
                    return 0
                continue
            if text.startswith("!"):
                try:
                    self.shell_shortcut(text[1:].strip())
                except KeyboardInterrupt:
                    self.ui.warn("  interrupted")
                continue
            if text.startswith("#") and len(text) > 1 and not text.startswith("#!"):
                self.memory_note(text[1:])
                continue
            self._run_safely(line)

    def _run_safely(self, text: str) -> None:
        try:
            self.send(text)
        except KeyboardInterrupt:
            self.ui.end_turn()
            self.ui.warn("  ⎿  Interrupted.")
        self.ui.out("")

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
               "`ashcode ai <cmd>` runs ashai commands (status, start, stop, models, doctor).")
    ap.add_argument("prompt", nargs="*", help="a first message (with -p: the whole task)")
    ap.add_argument("-p", "--print", action="store_true", help="run the prompt, print the answer, exit")
    ap.add_argument("-c", "--continue", dest="cont", action="store_true", help="continue the last conversation")
    ap.add_argument("-r", "--resume", nargs="?", const="", metavar="ID", help="resume a saved conversation")
    ap.add_argument("--model", help="model id (default: the first the server lists)")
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
    ap.add_argument("--version", action="version", version=f"ashcode {__version__}")
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    setup_console()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("ai", "setup", "install", "doctor"):
        from ashai.cli import main as ashai_main
        sub = argv[1:] if argv[0] == "ai" else (["install"] + argv[1:] if argv[0] in ("setup", "install") else argv)
        return ashai_main(sub)
    args = build_parser().parse_args(argv)
    overrides: Dict[str, Any] = {
        "model": args.model, "base_url": args.base_url, "api_key": args.api_key,
        "permission_mode": "yolo" if args.yolo else args.mode, "tool_mode": args.tool_mode,
        "max_turns": args.max_turns, "thinking": args.thinking,
    }
    if args.no_auto_start:
        overrides["auto_start_local_ai"] = False
    config = load_config(overrides)

    prompt = " ".join(args.prompt).strip()
    if _stdin_has_input(waiting_ok=not prompt):
        piped = sys.stdin.read()
        if piped.strip():
            prompt = (prompt + "\n\n" + piped).strip() if prompt else piped
            args.print = True

    if args.print:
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
                              "subcall_usage": app.ctx.subcall_usage,
                              **({"error": app.agent.last_error} if app.agent.last_error else {})}, indent=2))
        return 1 if app.agent and app.agent.last_error else 0

    ui = UI(show_thinking=bool(config.get("show_thinking", True)), interactive=True)
    app = App(config, args, ui)
    if not app.connect():
        return 1
    if args.cont or args.resume is not None:
        if args.resume == "":
            for s in Session.list(config.home, config.project_root)[:15]:
                ui.out(f"  {s['id']}  {s['updated'][:16]}  {s['messages']:>3} msgs  {s['title'][:60]}")
            try:
                choice = input("resume which id? (enter: the latest) ").strip()
            except EOFError:
                choice = ""
            app.resume(choice or None)
        else:
            app.resume(args.resume or None)
    return app.repl(prompt or None)
