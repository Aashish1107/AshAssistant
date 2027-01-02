"""AshCode's interactive terminal UI.

The screen has two parts. Above is the transcript: answers, tool calls and
notes, printed once and left in the scrollback. Below is a live region that is
redrawn in place: the line being streamed, the running tool, the spinner, queued
messages, the input box (or a dialog) and its footer or menu.

Three threads share it under one lock: the main thread runs the agent, a key
thread reads the keyboard (so you can type ahead, press Esc to interrupt and
Shift+Tab to switch modes while AshCode works), and a ticker animates.
"""

from __future__ import annotations

import _thread
import atexit
import json
import queue
import random
import re
import signal
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from . import theme as themes
from .markdown import Markdown, highlight
from .term import IS_WINDOWS, Key, RawInput, char_width, pad, rows_needed, size, truncate, width, wrap, write
from .ui import UI

REWIND = "\x00rewind"          # read_line() result: open the rewind picker

VERBS = ["Kindling", "Stoking", "Smoldering", "Forging", "Tempering", "Annealing", "Sifting", "Fanning",
         "Banking the fire", "Glowing", "Simmering", "Smelting", "Quenching", "Hammering", "Brazing",
         "Searing", "Rekindling", "Raking the coals"]
PULSE = ["·", "∙", "•", "●", "•", "∙"]
TOOL_TITLES = {"read_file": "Read", "write_file": "Write", "edit_file": "Update", "bash": "Bash", "glob": "Glob",
               "grep": "Search", "list_dir": "List", "web_fetch": "Fetch", "todo_write": "Todos",
               "python": "Python", "search_code": "Search code"}
SHORTCUTS = [("/", "commands"), ("@", "mention a file"), ("git status, dir…", "commands run as typed · tab flips"),
             ("! then enter", "shell mode on or off"), ("!!command", "give the window to a program (vim, ssh…)"),
             ("#", "add a note to ASH.md"), ("shift+tab", "switch permission mode"),
             ("esc", "interrupt · close a menu"), ("esc esc", "rewind the conversation"),
             ("\\ enter · alt+enter", "new line"), ("↑ ↓", "earlier prompts"), ("ctrl+o", "show or hide thinking"),
             ("ctrl+l", "clear the screen"), ("ctrl+c twice", "quit")]


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------

def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    return f"{seconds // 60}m {seconds % 60:02d}s"


def fmt_tokens(n: float) -> str:
    n = int(n)
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def pretty_label(label: str) -> str:
    """'edit_file(app.py)' -> 'Update(app.py)' with the name in bold."""
    t = themes.current
    m = re.match(r"^([\w.-]+)\((.*)\)$", label, re.S)
    if not m:
        return t.style(label, bold=True)
    name, arg = m.groups()
    title = t.style(TOOL_TITLES.get(name, name), bold=True)
    if not arg:
        return title
    return title + t.style("(", "dim") + arg + t.style(")", "dim")


def fit_path(path: str, room: int) -> str:
    """The path, or its last folders after an ellipsis when it does not fit in `room` columns."""
    if width(path) <= room:
        return path
    sep = "\\" if "\\" in path else "/"
    parts = [p for p in re.split(r"[\\/]", path) if p]
    tail = ""
    for part in reversed(parts):
        candidate = part + (sep + tail if tail else "")
        if width(candidate) + 2 > room:
            break
        tail = candidate
    return ("…" + sep + tail) if tail else truncate(path, room)


def box(rows: Sequence[str], cols: int, role: str = "accent", title: str = "",
        title_role: Optional[str] = None, title_bold: bool = True) -> List[str]:
    """A rounded box exactly `cols` wide around `rows`."""
    t = themes.current
    inner = cols - 4
    head = f" {title} " if title else ""
    top = t.style("╭─", role) + (t.style(head, title_role or role, bold=title_bold) if head else "") + \
        t.style("─" * max(0, cols - 3 - width(head)) + "╮", role)
    side = t.style("│", role)
    out = [top]
    for row in rows:
        out.append(side + " " + pad(truncate(row, inner), inner) + " " + side)
    out.append(t.style("╰" + "─" * (cols - 2) + "╯", role))
    return out


def diff_rows(diff: str, cols: int, indent: str = "     ", max_rows: int = 40) -> List[str]:
    """A unified diff as numbered, shaded rows."""
    t = themes.current
    room = max(10, cols - width(indent) - 8)
    rows: List[str] = []

    def row(num: Optional[int], sign: str, text: str, bg: Optional[str]) -> str:
        text = truncate(text.replace("\t", "    "), room)
        number = t.style(f"{num:>4}" if num is not None else "    ", "faint")
        if bg is None:
            return indent + number + "   " + t.style(text, "dim")
        mark = t.style(f" {sign} ", "ok" if sign == "+" else "error", bg=bg, bold=True)
        return indent + number + mark + t.style(pad(text, room), "text", bg=bg)

    lines = diff.splitlines()
    if lines and lines[0].startswith("new file"):
        rows.append(indent + t.style(lines[0], "dim"))
        n = 0
        for line in lines[1:]:
            if line.startswith("+"):
                n += 1
                rows.append(row(n, "+", line[1:], "bg_add"))
            else:
                rows.append(indent + t.style(line, "dim"))
    else:
        old = new = 0
        for line in lines:
            if line.startswith(("---", "+++")):
                continue
            m = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)", line)
            if m:
                if rows:
                    rows.append(indent + t.style("   ⋮", "faint"))
                old, new = int(m.group(1)), int(m.group(2))
                continue
            if line.startswith("-"):
                rows.append(row(old, "-", line[1:], "bg_del"))
                old += 1
            elif line.startswith("+"):
                rows.append(row(new, "+", line[1:], "bg_add"))
                new += 1
            elif line.startswith("\\"):
                continue
            else:
                rows.append(row(new, " ", line[1:] if line.startswith(" ") else line, None))
                old += 1
                new += 1
    if len(rows) > max_rows:
        extra = len(rows) - max_rows
        rows = rows[:max_rows] + [indent + t.style(f"… {extra} more line{'s' if extra != 1 else ''}", "dim")]
    return rows


def todo_rows(text: str, indent: str = "     ") -> List[str]:
    t = themes.current
    rows = []
    for line in text.splitlines():
        if line.startswith("[x]"):
            rows.append(indent + t.style("☒ ", "ok") + t.style(line[4:], "dim", strike=True))
        elif line.startswith("[~]"):
            rows.append(indent + t.style("◐ ", "accent") + t.style(line[4:], bold=True))
        else:
            rows.append(indent + "☐ " + line[4:])
    return rows


# --------------------------------------------------------------------------
# the input line
# --------------------------------------------------------------------------

class Editor:
    """Text being typed: cursor, word moves, history and pasted blocks."""

    def __init__(self, history: Optional[List[str]] = None):
        self.text = ""
        self.cursor = 0
        self.history: List[str] = history if history is not None else []
        self.hist_pos: Optional[int] = None
        self.stash = ""
        self.pastes: Dict[str, str] = {}
        self.paste_count = 0
        self.version = 0

    # ---- whole buffer --------------------------------------------------
    def set(self, text: str, cursor: Optional[int] = None) -> None:
        self.text = text
        self.cursor = len(text) if cursor is None else max(0, min(cursor, len(text)))
        self.version += 1

    def clear(self) -> None:
        self.set("")
        self.hist_pos = None

    def expanded(self) -> str:
        text = self.text
        for token, body in self.pastes.items():
            text = text.replace(token, body)
        return text

    def take(self) -> Tuple[str, str]:
        """(what was typed, the same with pasted blocks put back) and clear."""
        raw, full = self.text, self.expanded()
        self.clear()
        self.pastes = {}
        return raw, full

    # ---- edits ---------------------------------------------------------
    def insert(self, s: str) -> None:
        s = s.replace("\r\n", "\n").replace("\r", "\n")
        self.text = self.text[:self.cursor] + s + self.text[self.cursor:]
        self.cursor += len(s)
        self.version += 1

    def paste(self, s: str) -> None:
        s = s.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
        lines = s.count("\n") + 1
        if lines > 8 or len(s) > 1200:
            self.paste_count += 1
            token = f"[Pasted text #{self.paste_count} +{lines} lines]"
            self.pastes[token] = s
            self.insert(token)
        else:
            self.insert(s)

    def _token_before(self) -> Optional[str]:
        for token in self.pastes:
            if self.text[:self.cursor].endswith(token):
                return token
        return None

    def backspace(self) -> None:
        if self.cursor == 0:
            return
        token = self._token_before()
        n = len(token) if token else 1
        self.text = self.text[:self.cursor - n] + self.text[self.cursor:]
        self.cursor -= n
        self.version += 1

    def delete(self) -> None:
        if self.cursor < len(self.text):
            self.text = self.text[:self.cursor] + self.text[self.cursor + 1:]
            self.version += 1

    def _line_bounds(self) -> Tuple[int, int]:
        start = self.text.rfind("\n", 0, self.cursor) + 1
        end = self.text.find("\n", self.cursor)
        return start, len(self.text) if end < 0 else end

    def left(self) -> None:
        self.cursor = max(0, self.cursor - 1)

    def right(self) -> None:
        self.cursor = min(len(self.text), self.cursor + 1)

    def home(self) -> None:
        self.cursor = self._line_bounds()[0]

    def end(self) -> None:
        self.cursor = self._line_bounds()[1]

    def _word_left_pos(self) -> int:
        i = self.cursor
        while i > 0 and not self.text[i - 1].isalnum():
            i -= 1
        while i > 0 and self.text[i - 1].isalnum():
            i -= 1
        return i

    def word_left(self) -> None:
        self.cursor = self._word_left_pos()

    def word_right(self) -> None:
        i, n = self.cursor, len(self.text)
        while i < n and not self.text[i].isalnum():
            i += 1
        while i < n and self.text[i].isalnum():
            i += 1
        self.cursor = i

    def word_backspace(self) -> None:
        start = self._word_left_pos()
        self.text = self.text[:start] + self.text[self.cursor:]
        self.cursor = start
        self.version += 1

    def kill_back(self) -> None:
        start, _ = self._line_bounds()
        if start == self.cursor and self.cursor > 0:
            start -= 1
        self.text = self.text[:start] + self.text[self.cursor:]
        self.cursor = start
        self.version += 1

    def kill_forward(self) -> None:
        _, end = self._line_bounds()
        if end == self.cursor and end < len(self.text):
            end += 1
        self.text = self.text[:self.cursor] + self.text[end:]
        self.version += 1

    # ---- lines and history ---------------------------------------------
    def up(self) -> None:
        start, _ = self._line_bounds()
        if start == 0:
            self.history_prev()
            return
        col = self.cursor - start
        prev_start = self.text.rfind("\n", 0, start - 1) + 1
        self.cursor = min(prev_start + col, start - 1)

    def down(self) -> None:
        start, end = self._line_bounds()
        if end >= len(self.text):
            self.history_next()
            return
        col = self.cursor - start
        next_end = self.text.find("\n", end + 1)
        next_end = len(self.text) if next_end < 0 else next_end
        self.cursor = min(end + 1 + col, next_end)

    def history_prev(self) -> None:
        if not self.history:
            return
        if self.hist_pos is None:
            self.stash = self.text
            self.hist_pos = len(self.history)
        if self.hist_pos > 0:
            self.hist_pos -= 1
            self.set(self.history[self.hist_pos], 0 if "\n" in self.history[self.hist_pos] else None)

    def history_next(self) -> None:
        if self.hist_pos is None:
            return
        self.hist_pos += 1
        if self.hist_pos >= len(self.history):
            self.hist_pos = None
            self.set(self.stash)
        else:
            self.set(self.history[self.hist_pos])

    def remember(self, text: str) -> bool:
        if text.strip() and (not self.history or self.history[-1] != text):
            self.history.append(text)
            return True
        return False


# --------------------------------------------------------------------------
# dialogs
# --------------------------------------------------------------------------

class Choice:
    """A numbered menu in a box. Optionally asks for a line of text after one option."""

    def __init__(self, title: str, options: Sequence[Tuple[str, Any]], body: Sequence[str] = (),
                 role: str = "accent", cancel: Any = None, feedback: Any = None, selected: int = 0,
                 on_change: Optional[Callable[[Any], None]] = None, question: str = "",
                 feedback_prompt: str = "Tell AshCode what to do instead (enter to just stop)"):
        self.title = title
        self.options = list(options)
        self.body = body if callable(body) else list(body)
        self.role = role
        self.cancel = cancel
        self.feedback_value = feedback
        self.feedback_prompt = feedback_prompt
        self.index = max(0, min(selected, len(self.options) - 1))
        self.question = question
        self.stage = "choose"
        self.input = Editor()
        self.on_change = on_change
        self.result: Optional[Tuple[Any, str]] = None
        self.done = threading.Event()
        self.text_only = False          # just a line of text to type (ask_text)
        self.secret = False             # mask what is typed (API keys)

    def _move(self, delta: int) -> None:
        self.index = (self.index + delta) % len(self.options)
        if self.on_change:
            self.on_change(self.options[self.index][1])

    def finish(self, value: Any, text: str = "") -> None:
        self.result = (value, text)
        self.done.set()

    def select(self) -> None:
        value = self.options[self.index][1]
        if self.feedback_value is not None and value == self.feedback_value:
            self.stage = "feedback"
            return
        self.finish(value)

    def key(self, k: Key) -> None:
        if self.stage == "feedback":
            if k.name == "enter":
                self.finish(self.feedback_value, self.input.expanded().strip())
            elif k.name in ("esc", "ctrl+c"):
                self.finish(self.feedback_value, "")
            elif k.name in ("char", "paste"):
                self.input.insert(k.text.replace("\n", " "))
            elif k.name == "backspace":
                self.input.backspace()
            elif k.name == "word-backspace" or k.name == "ctrl+w":
                self.input.word_backspace()
            elif k.name == "left":
                self.input.left()
            elif k.name == "right":
                self.input.right()
            elif k.name in ("home", "ctrl+a"):
                self.input.home()
            elif k.name in ("end", "ctrl+e"):
                self.input.end()
            elif k.name == "ctrl+u":
                self.input.kill_back()
            return
        if k.name in ("up", "ctrl+p", "shift+tab"):
            self._move(-1)
        elif k.name in ("down", "ctrl+n", "tab"):
            self._move(1)
        elif k.name == "enter":
            self.select()
        elif k.name in ("esc", "ctrl+c"):
            self.finish(self.cancel if self.cancel is not None else self.options[-1][1])
        elif k.name == "char" and k.text.isdigit() and 1 <= int(k.text) <= len(self.options):
            self.index = int(k.text) - 1
            if self.on_change:
                self.on_change(self.options[self.index][1])
            self.select()

    def render(self, cols: int, max_rows: int = 40) -> List[str]:
        t = themes.current
        rows: List[str] = []
        full = list(self.body()) if callable(self.body) else self.body
        body = full
        room = max(3, max_rows - len(self.options) - 6)
        if len(body) > room:
            body = body[:room - 1] + [t.style(f"… {len(full) - room + 1} more lines", "dim")]
        rows.extend(body)
        if body:
            rows.append("")
        if self.question:
            rows.append(t.style(self.question, bold=True))
        for i, (label, _) in enumerate([] if self.text_only else self.options):
            number = f"{i + 1}."
            if i == self.index:
                rows.append(t.style("▸ ", self.role, bold=True) + t.style(f"{number} {label}", self.role, bold=True))
            else:
                rows.append("  " + t.style(number, "dim") + " " + label)
        if self.stage == "feedback":
            if not self.text_only:
                rows.append("")
            rows.append(t.style(self.feedback_prompt, "dim"))
            text, cur = self.input.text, self.input.cursor
            if self.secret:   # an API key: show that something was typed, not what
                text = ("•" * min(len(text), 40)) + (f" ({len(text)} characters)" if len(text) > 40 else "")
                cur = min(cur, 40)
            at = text[cur] if cur < len(text) else " "
            rows.append(t.style("› ", self.role, bold=True) + text[:cur] + t.style(at, reverse=True) + text[cur + 1:])
        return box(rows, cols, self.role, self.title)


class _Spinner:
    """`ui.spinner.start(label)` / `.stop()` for code written against the plain UI."""

    def __init__(self, tui: "TUI"):
        self.tui = tui
        self.active = False

    def start(self, label: Optional[str] = None) -> None:
        self.active = True
        self.tui.set_activity(label or "Working")

    def stop(self) -> None:
        self.active = False
        self.tui.set_activity(None)


# --------------------------------------------------------------------------
# the TUI
# --------------------------------------------------------------------------

class TUI(UI):
    def __init__(self, show_thinking: bool = True, history_path: Optional[Path] = None,
                 raw: Optional[RawInput] = None, animate: bool = True):
        super().__init__(show_thinking=show_thinking, interactive=True, quiet=False)
        self.lock = threading.RLock()
        self.raw = raw or RawInput()
        self.history_path = history_path
        self.editor = Editor(self._load_history())
        self.md = Markdown()
        self.spinner = _Spinner(self)   # type: ignore[assignment]

        # what the live region shows
        self.show_input = False
        self.idle = False
        self.busy = False
        self.busy_since = 0.0
        self.verb = VERBS[0]
        self.activity: Optional[str] = None
        self.status: Optional[str] = None
        self.pending_tool: Optional[str] = None
        self.modal: Optional[Choice] = None
        self.queued: List[str] = []
        self.show_help = False
        self.notice: Optional[Tuple[str, float, str]] = None   # text, expires, role
        self.menu_index = 0
        self._menu_version = -1
        self._menu_dismissed = -1

        # streaming
        self.stream_kind: Optional[str] = None      # "text" | "reasoning"
        self.partial = ""
        self.msg_first = True
        self.reason_started = 0.0
        self.reason_chars = 0
        self.turn_chars = 0

        # filled in by the app
        self.commands: List[Tuple[str, str, str]] = []           # (name, args, description)
        self.file_source: Optional[Callable[[], List[str]]] = None
        self.mode_getter: Callable[[], str] = lambda: "default"
        self.on_cycle_mode: Optional[Callable[[], str]] = None
        self.usage_source: Optional[Callable[[], int]] = None
        self.footer_right = ""
        self.cwd_getter: Callable[[], str] = lambda: ""      # the folder shown on the input box
        self.classifier: Optional[Callable[[str], str]] = None   # command | message | slash | ...
        self.shell_glyph = "$"
        self.shell_sticky = False                           # shell mode: every line is a command
        self.route_override: Optional[str] = None           # Tab flipped this line
        self.interactive_check: Optional[Callable[[str], bool]] = None
        self._title_cwd = ""

        self._live: List[str] = []
        self._at_blank = True
        self._frame_no = 0
        self._submitted: "queue.Queue[Optional[str]]" = queue.Queue()
        self._started = False
        self._stopped = False
        self._suspended = False
        self._keys_stop = threading.Event()
        self._keys_thread: Optional[threading.Thread] = None
        self._last_esc = 0.0
        self._last_ctrl_c = 0.0
        self._interrupt_at = 0.0
        self._main_ident = threading.main_thread().ident
        self._usage_start: Optional[int] = None
        self._files_cache: Tuple[str, List[str]] = ("\x00", [])
        self._ticker_stop = threading.Event()
        if animate:
            threading.Thread(target=self._tick, name="ashcode-ticker", daemon=True).start()

    # ---- history -------------------------------------------------------
    def _load_history(self) -> List[str]:
        if not self.history_path:
            return []
        items: List[str] = []
        try:
            if self.history_path.exists():
                for line in self.history_path.read_text("utf-8", "replace").splitlines()[-1000:]:
                    try:
                        items.append(json.loads(line))
                    except ValueError:
                        items.append(line)
            else:
                old = self.history_path.with_name("history")   # the readline history of earlier versions
                if old.exists():
                    items = [l for l in old.read_text("utf-8", "replace").splitlines()[-500:] if l.strip()]
        except OSError:
            pass
        return items

    def _save_history(self, text: str) -> None:
        if not self.history_path:
            return
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.history_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(text, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # ---- lifecycle -----------------------------------------------------
    def start(self) -> None:
        """Take over the keyboard and show the input box."""
        with self.lock:
            self.show_input = True
            if self._started:
                self._draw()
                return
            self._started = True
        self.raw.enter()
        write("\033[?25l" + themes.current.paint_sequence())
        self._start_keys()
        atexit.register(self.stop)
        if threading.current_thread() is threading.main_thread():
            for name in ("SIGTERM", "SIGHUP"):
                sig = getattr(signal, name, None)
                if sig is not None:
                    try:
                        signal.signal(sig, self._on_terminate)
                    except (ValueError, OSError):
                        pass
        with self.lock:
            self._draw()

    def _on_terminate(self, signum: int, frame: Any) -> None:
        self.stop()
        raise SystemExit(128 + signum)

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._ticker_stop.set()
        self._stop_keys()
        with self.lock:
            self.show_input = False
            self.busy = False
            self.activity = None
            self.modal = None
            self._close_stream()
            self._draw()
        write("\033[?25h" + (themes.current.unpaint_sequence() if themes.current.paint else ""))
        self.raw.leave()

    def _start_keys(self) -> None:
        self._keys_stop.clear()
        self._keys_thread = threading.Thread(target=self._key_loop, name="ashcode-keys", daemon=True)
        self._keys_thread.start()

    def _stop_keys(self) -> None:
        self._keys_stop.set()
        if self._keys_thread and self._keys_thread is not threading.current_thread():
            self._keys_thread.join(timeout=1)
        self._keys_thread = None

    @contextmanager
    def suspend(self) -> Iterator[None]:
        """Hand the terminal back (for programs that print or prompt on their own)."""
        if not self._started or self._suspended:
            yield
            return
        with self.lock:
            self._suspended = True
            self._draw()
        self._stop_keys()
        self.raw.leave()
        write("\033[?25h")
        try:
            yield
        finally:
            self.raw.enter()
            write("\033[?25l")
            self._start_keys()
            with self.lock:
                self._suspended = False
                self._at_blank = False
                self._title_cwd = ""               # the program may have changed the window title
                self._draw()

    # ---- drawing -------------------------------------------------------
    def _draw(self, static: Optional[List[str]] = None) -> None:
        """Clear the live region, print `static` rows above it, draw it again. Hold the lock."""
        cols, rows = size()
        out: List[str] = ["\033[?2026h", self._clear_live(cols)]
        cwd = self.cwd_getter() if self.show_input else ""
        if cwd and cwd != self._title_cwd:        # the window title follows the folder
            self._title_cwd = cwd
            name = re.split(r"[\\/]", cwd.rstrip("\\/"))[-1] or cwd
            out.append(f"\033]0;AshCode · {name}\007")
        if static:
            for row in static:
                out.append(row + ("\033[0m" if "\033[" in row else "") + "\n")
            self._at_blank = static[-1] == ""
        live = self._frame(cols - 1, rows - 1)
        out.append("\n".join(line + ("\033[0m" if "\033[" in line else "") for line in live))
        out.append("\033[?2026l")
        write("".join(out))
        self._live = live

    def _clear_live(self, cols: int) -> str:
        """The escapes that erase the live region (the cursor sits on its last row)."""
        if not self._live:
            return ""
        up = sum(rows_needed(line, cols) for line in self._live) - 1
        self._live = []
        return "\r" + (f"\033[{up}A" if up > 0 else "") + "\033[J"

    def _print(self, rows: List[str]) -> None:
        with self.lock:
            self._draw(rows)

    def _block(self) -> List[str]:
        """A blank row before a new item, unless there is one already."""
        return [] if self._at_blank else [""]

    def _frame(self, cols: int, max_rows: int) -> List[str]:
        if self._suspended or self._stopped:
            return []
        t = themes.current
        lines: List[str] = []
        # the line being streamed
        if self.partial and self.stream_kind:
            lines.extend(self._stream_rows(self.partial, cols, peek=True))
        if self.pending_tool and self.modal is None:
            on = (self._frame_no // 4) % 2 == 0
            bullet = t.style("●", "accent" if on else "faint")
            lines.extend(wrap(bullet + " " + pretty_label(self.pending_tool), cols, "", "  "))
        if self.status:
            lines.append(t.style(truncate("  " + self.status, cols), "dim"))
        spin = (self.busy or self.activity) and self.modal is None
        if spin:
            lines.append(self._spinner_row(cols))
        for q in self.queued:
            lines.append(truncate(t.style("  ↳ queued  ", "faint") + t.style(q.replace("\n", " ⏎ "), "dim"), cols))
        if not self.show_input:
            return lines[-max_rows:] if max_rows > 0 else []
        if lines:
            lines.append("")
        bottom: List[str] = []
        if self.modal is not None:
            bottom.extend(self.modal.render(cols, max_rows=max(10, max_rows - 2)))
            bottom.append(t.style(" ↑↓ to choose · enter to confirm · esc to cancel", "faint"))
        else:
            bottom.extend(self._input_rows(cols))
            bottom.extend(self._below_input(cols))
        room = max_rows - len(bottom)
        if room <= 0:
            return bottom[-max_rows:]
        return lines[-room:] + bottom if len(lines) > room else lines + bottom

    def _spinner_row(self, cols: int) -> str:
        t = themes.current
        glyph = PULSE[self._frame_no % len(PULSE)]
        role = "accent" if self._frame_no % len(PULSE) in (2, 3, 4) else "deep"
        label = self.activity if (self.activity and not self.busy) else self.verb
        bits = []
        if self.busy:
            bits.append(fmt_duration(time.monotonic() - self.busy_since))
            if self.turn_chars:
                bits.append(f"↓ {fmt_tokens(self.turn_chars / 4)} tokens")
            if self.stream_kind == "reasoning" and not self.show_thinking:
                bits.append("thinking")
            bits.append("esc to interrupt")
        elif self.activity:
            bits.append(fmt_duration(time.monotonic() - self.busy_since))
        detail = t.style(f" ({' · '.join(bits)})", "dim") if bits else ""
        return truncate(t.style(glyph, role, bold=True) + " " + t.style(f"{label}…", "accent2") + detail, cols)

    # ---- the input box -------------------------------------------------
    def _route(self) -> str:
        """Where the line in the box goes: command, message, slash, memory, exit, help."""
        text = self.editor.text
        if not text.strip():
            return "command" if self.shell_sticky else "message"
        if text.startswith("!"):
            return "command"
        if self.route_override:
            return self.route_override
        if text.startswith("/"):
            first = text.split()[0].lower()
            if any(first == c[0] for c in self.commands) or not self.shell_sticky:
                return "slash"
        if self.shell_sticky:
            return "command"
        if self.classifier is None:
            return "message"
        try:
            return self.classifier(text)
        except Exception:
            return "message"

    def _input_mode(self) -> Tuple[str, str]:
        text = self.editor.text
        route = self._route()
        if route == "command":
            return self.shell_glyph, "bash"
        if text.startswith("#"):
            return "#", "memory"
        mode = self.mode_getter()
        return "›", {"plan": "plan", "yolo": "warn"}.get(mode, "accent")

    def _input_rows(self, cols: int) -> List[str]:
        t = themes.current
        glyph, role = self._input_mode()
        inner = cols - 4
        avail = max(4, inner - 3)
        ed = self.editor
        text, cursor = ed.text, ed.cursor
        vis: List[Tuple[int, int, bool]] = []
        pos = 0
        for line in text.split("\n"):
            start = pos
            seg, w = start, 0
            for i, ch in enumerate(line):
                cw = char_width(ch)
                if w + cw > avail and w > 0:
                    vis.append((seg, start + i, False))
                    seg, w = start + i, 0
                w += cw
            vis.append((seg, start + len(line), True))
            pos = start + len(line) + 1
        focus = self.modal is None
        cur_row = 0
        for i, (s, e, line_end) in enumerate(vis):
            if s <= cursor < e or (cursor == e and line_end):
                cur_row = i
                break
        limit = 8
        first = max(0, min(cur_row - limit + 1, len(vis) - limit)) if len(vis) > limit else 0
        shown = vis[first:first + limit]
        rows: List[str] = []
        for i, (s, e, line_end) in enumerate(shown):
            prefix = t.style(glyph + " ", role, bold=True) if first + i == 0 else "  "
            if not text and focus:
                hint = "Queue a follow-up message…" if self.busy else \
                    "Shell mode: type a command  (! then Enter, or Esc, to leave)" if self.shell_sticky else \
                    'Ask AshCode, or type a command  (/ for commands, ? for keys)'
                rows.append(prefix + t.style(" ", reverse=True) + t.style(truncate(hint, avail - 1), "faint", italic=True))
                continue
            seg = text[s:e]
            if focus and (s <= cursor < e or (cursor == e and line_end and first + i == cur_row)):
                k = cursor - s
                at = seg[k] if k < len(seg) else " "
                seg = seg[:k] + t.style(at, reverse=True) + seg[k + 1:]
            rows.append(prefix + seg)
        if len(vis) > limit:
            rows[-1] = truncate(rows[-1], inner - 8)
            rows[-1] = pad(rows[-1], inner - 8) + t.style(f" {first + len(shown)}/{len(vis)}", "faint")
        folder = fit_path(self.cwd_getter() or "", max(10, cols - 8))
        return box(rows, cols, role if focus else "faint", title=folder, title_role="text", title_bold=False)

    def _menu(self) -> Optional[Tuple[str, List[Tuple[str, str, str]]]]:
        if self.editor.version == self._menu_dismissed or self.modal is not None:
            return None
        text, cursor = self.editor.text, self.editor.cursor
        if text.startswith("/") and " " not in text and "\n" not in text:
            q = text[1:].lower()
            exact = [c for c in self.commands if c[0][1:].lower().startswith(q)]
            fuzzy = [c for c in self.commands if c not in exact and (q in c[0].lower() or q in c[2].lower())]
            items = exact + fuzzy
            return ("slash", items) if items else None
        m = re.search(r"(?:^|\s)@([^\s@]*)$", text[:cursor])
        if m and self.file_source:
            q = m.group(1).lower().replace("\\", "/")
            if self._files_cache[0] != q:
                files = self.file_source() or []
                starts = [f for f in files if f.lower().rsplit("/", 1)[-1].startswith(q.rsplit("/", 1)[-1])
                          and q.rsplit("/", 1)[0] in f.lower()] if q else files[:50]
                contains = [f for f in files if q in f.lower() and f not in starts] if q else []
                self._files_cache = (q, (sorted(starts, key=len) + sorted(contains, key=len))[:50])
            items = [(f, "", "") for f in self._files_cache[1]]
            return ("file", items) if items else None
        return None

    def _below_input(self, cols: int) -> List[str]:
        t = themes.current
        if self.editor.version != self._menu_version:
            self._menu_version = self.editor.version
            self.menu_index = 0
        menu = self._menu()
        if menu:
            kind, items = menu
            self.menu_index = min(self.menu_index, len(items) - 1)
            window = 8
            start = max(0, min(self.menu_index - window // 2, len(items) - window))
            shown = items[start:start + window]
            namew = min(28, max(width(n + (" " + a if a else "")) for n, a, _ in shown)) + 2
            rows = []
            for i, (name, args, desc) in enumerate(shown):
                selected = start + i == self.menu_index
                label = name + (" " + args if args else "")
                if selected:
                    head = t.style("▸ ", "accent", bold=True) + t.style(pad(truncate(label, namew), namew), "accent",
                                                                       bold=True)
                    rows.append(truncate(" " + head + t.style(desc, "text"), cols))
                else:
                    head = "  " + pad(truncate(label, namew), namew)
                    rows.append(truncate(" " + head + t.style(desc, "dim"), cols))
            if len(items) > window:
                rows.append(t.style(f"   {len(items)} matches · ↑↓ · tab to complete", "faint"))
            return rows
        if self.show_help:
            entries = [t.style(pad(k, 20), "accent") + t.style(v, "dim") for k, v in SHORTCUTS]
            if cols >= 90:
                half = (len(entries) + 1) // 2
                colw = cols // 2 - 2
                return [" " + pad(truncate(entries[i], colw), colw) + "  " +
                        (truncate(entries[i + half], colw) if i + half < len(entries) else "")
                        for i in range(half)]
            return [" " + truncate(e, cols - 2) for e in entries]
        return [self._footer(cols)]

    def _footer(self, cols: int) -> str:
        t = themes.current
        now = time.monotonic()
        route = self._route() if self.editor.text.strip() else ""
        detected = self.classifier is not None and route in ("command", "message") and \
            not self.editor.text.startswith("!") and (self.shell_sticky or self.route_override or route == "command")
        if self.notice and self.notice[1] > now:
            left = t.style(self.notice[0], self.notice[2])
        elif route == "command" and self._hands_over():
            left = t.style(f"{self.shell_glyph} opens in this window", "bash", bold=True) + \
                t.style("  AshCode steps aside until it exits", "faint")
        elif detected and route == "command":
            left = t.style(f"{self.shell_glyph} runs as a command", "bash", bold=True) + \
                t.style("  tab: send to AshCode instead", "faint")
        elif detected and route == "message":
            left = t.style("› sends to AshCode", "accent", bold=True) + t.style("  tab: run it as a command", "faint")
        elif self.shell_sticky:
            left = t.style(f"{self.shell_glyph} shell mode", "bash", bold=True) + \
                t.style("  ! then Enter, or Esc, to leave · tab: send a line to AshCode", "faint")
        else:
            mode = self.mode_getter()
            if mode == "accept-edits":
                left = t.style("» accept edits", "accent2", bold=True) + t.style("  shift+tab to change", "faint")
            elif mode == "plan":
                left = t.style("◇ plan mode · read-only", "plan", bold=True) + t.style("  shift+tab to change", "faint")
            elif mode == "yolo":
                left = t.style("⚠ yolo · no permission prompts", "warn", bold=True)
            else:
                left = t.style("? for shortcuts", "faint")
        right = t.style(self.footer_right, "faint") if self.footer_right else ""
        gap = cols - 2 - width(left) - width(right)
        if gap < 2:
            return truncate(" " + left, cols)
        return " " + left + " " * gap + right

    def _flash(self, text: str, role: str = "warn", seconds: float = 2.0) -> None:
        self.notice = (text, time.monotonic() + seconds, role)

    # ---- streaming answers ---------------------------------------------
    def _stream_rows(self, text: str, cols: int, peek: bool = False) -> List[str]:
        t = themes.current
        first = self.msg_first
        if self.stream_kind == "reasoning":
            body = t.style(text, "dim", italic=True)
            return wrap(body, cols, t.style("∴ ", "dim") if first else "  ", "  ")
        saved = self.md.code_lang
        rows = self.md.line(text, cols - 2)
        if peek:
            self.md.code_lang = saved
        bullet = t.style("● ", "text", bold=True) if first else "  "
        return [(bullet if i == 0 else "  ") + r for i, r in enumerate(rows)]

    def _emit_line(self, line: str) -> List[str]:
        """Rows for one finished streamed line."""
        if self.msg_first and not line.strip():
            return []           # skip the blank lines an answer starts with
        cols = size()[0] - 1
        rows = self._stream_rows(line, cols)
        if self.msg_first:
            rows = self._block() + rows
        self.msg_first = False
        return rows

    def _close_stream(self) -> List[str]:
        """Finish the streamed block. Returns rows still to print (hold the lock)."""
        rows: List[str] = []
        if self.stream_kind is None:
            return rows
        if self.partial.strip():
            rows += self._emit_line(self.partial)
        if self.stream_kind == "reasoning" and not self.show_thinking and self.reason_chars:
            rows += self._block() + [themes.current.style(
                f"∴ Thought for {fmt_duration(time.monotonic() - self.reason_started)}", "dim", italic=True)]
        self.partial = ""
        self.stream_kind = None
        self.msg_first = True
        self.md.reset()
        return rows

    # ---- the UI interface the agent calls ------------------------------
    def out(self, text: str = "", end: str = "\n") -> None:
        rows = text.split("\n") if text else [""]
        self._print(rows)

    def info(self, text: str) -> None:
        self._print([themes.current.style(line, "dim") for line in text.split("\n")])

    def warn(self, text: str) -> None:
        self._print([themes.current.style(line, "warn") for line in text.split("\n")])

    def error(self, text: str) -> None:
        self._print([themes.current.style(line, "error") for line in text.split("\n")])

    def begin_turn(self, label: str = "Thinking") -> None:
        with self.lock:
            if not self.busy:
                self.verb = label if label != "Thinking" else self.verb
            self.stream_kind = None
            self.partial = ""
            self._draw()

    def on_event(self, kind: str, data: Any) -> None:
        if kind == "keepalive":
            return
        with self.lock:
            if kind == "compaction":
                rows = self._close_stream()
                n = (data or {}).get("summarized_messages", "?")
                rows.append(themes.current.style(f"  (the server summarized {n} earlier messages to fit its context)",
                                                 "dim"))
                self._draw(rows)
                return
            if kind == "tool":
                rows = self._close_stream()
                self._draw(rows)
                return
            if kind not in ("text", "reasoning"):
                return
            chunk = str(data)
            self.turn_chars += len(chunk)
            rows: List[str] = []
            if self.stream_kind != kind:
                rows += self._close_stream()
                self.stream_kind = kind
                self.msg_first = True
                if kind == "reasoning":
                    self.reason_started = time.monotonic()
                    self.reason_chars = 0
            if kind == "reasoning" and not self.show_thinking:
                self.reason_chars += len(chunk)
                self._draw(rows or None)
                return
            self.partial += chunk
            while "\n" in self.partial:
                line, self.partial = self.partial.split("\n", 1)
                rows += self._emit_line(line)
            self._draw(rows or None)

    def end_turn(self) -> None:
        with self.lock:
            rows = self._close_stream()
            self._draw(rows or None)

    def tool_call(self, label: str) -> None:
        with self.lock:
            rows = self._close_stream()
            self.pending_tool = label
            self._draw(rows or None)

    def tool_result(self, summary: str, is_error: bool = False, display: Optional[str] = None,
                    kind: str = "") -> None:
        t = themes.current
        with self.lock:
            rows = self._close_stream()
            cols = size()[0] - 1
            label = self.pending_tool or "tool()"
            rows += self._block()
            bullet = t.style("●", "error" if is_error else "ok", bold=True)
            rows += wrap(bullet + " " + pretty_label(label), cols, "", "  ")
            rows += wrap(t.style(summary, "error" if is_error else "dim"), cols, t.style("  ⎿  ", "faint"), "     ")
            if display:
                rows += todo_rows(display) if kind == "todo" else diff_rows(display, cols)
            self.pending_tool = None
            self._draw(rows)

    def render_todos(self, text: str) -> None:
        self._print(todo_rows(text, "  "))

    def render_diff(self, diff: str, indent: str = "  ", max_lines: int = 60) -> None:
        self._print(diff_rows(diff, size()[0] - 1, indent, max_lines))

    def set_status(self, text: Optional[str]) -> None:
        with self.lock:
            self.status = text
            self._draw()

    def set_activity(self, label: Optional[str]) -> None:
        with self.lock:
            if label and not self.activity:
                self.busy_since = time.monotonic()
            self.activity = label
            self._draw()

    def echo_user(self, text: str, command: bool = False) -> None:
        t = themes.current
        cols = size()[0] - 1
        rows = self._block()
        glyph, role = (self.shell_glyph + " ", "bash") if command else ("› ", "accent")
        for i, line in enumerate(text.split("\n")[:12]):
            rows += wrap(t.style(line, "dim"), cols, t.style(glyph if i == 0 else " " * len(glyph), role, bold=True),
                         " " * len(glyph))
        if text.count("\n") >= 12:
            rows.append(t.style(f"  … {text.count(chr(10)) - 11} more lines", "faint"))
        self._print(rows)

    @contextmanager
    def working(self, label: Optional[str] = None) -> Iterator[None]:
        if self.busy:            # nested (e.g. /watch waking the agent): the outer one owns the spinner
            yield
            return
        with self.lock:
            self.busy = True
            self.busy_since = time.monotonic()
            self.verb = label or random.choice(VERBS)
            self.turn_chars = 0
            self._interrupt_at = 0.0
            try:
                self._usage_start = self.usage_source() if self.usage_source else None
            except Exception:
                self._usage_start = None
            self._draw()
        try:
            yield
        finally:
            with self.lock:
                rows = self._close_stream()
                self.pending_tool = None
                self.busy = False
                self.status = None
                elapsed = time.monotonic() - self.busy_since
                tokens: Optional[int] = None
                if self._usage_start is not None and self.usage_source:
                    try:
                        tokens = self.usage_source() - self._usage_start
                    except Exception:
                        tokens = None
                if tokens is None and self.turn_chars:
                    tokens = int(self.turn_chars / 4)
                if elapsed >= 3 and label is None:
                    bits = [fmt_duration(elapsed)]
                    if tokens:
                        bits.append(f"{fmt_tokens(tokens)} tokens")
                        bits.append(f"{tokens / max(elapsed, 0.1):.1f} tok/s")
                    rows += [themes.current.style("  ∙ " + " · ".join(bits), "faint")]
                self._draw(rows or None)

    # ---- questions -----------------------------------------------------
    def _run_modal(self, modal: Choice) -> Tuple[Any, str]:
        with self.lock:
            self.modal = modal
            self._draw()
        try:
            while not modal.done.wait(0.1):
                pass
        finally:
            with self.lock:
                self.modal = None
                self._draw()
        return modal.result or (modal.cancel, "")

    def ask_permission(self, label: str, preview: Optional[str], always_text: str) -> Tuple[str, str]:
        if not self._started or not self.show_input:
            return super().ask_permission(label, preview, always_text)
        t = themes.current
        cols = size()[0] - 1
        name = label.split("(", 1)[0]
        titles = {"bash": "Bash command", "write_file": "Write file", "edit_file": "Edit file",
                  "web_fetch": "Fetch a web page", "python": "Run Python"}
        body = [pretty_label(label), ""]
        if preview:
            if preview.startswith(("---", "@@", "new file")) or "\n+" in preview:
                body += diff_rows(preview, cols - 4, indent="", max_rows=200)
            else:
                lang = "bash" if name == "bash" else "python" if name == "python" else ""
                body += ["  " + highlight(line, lang) for line in preview.splitlines()[:200]]
        options = [("Yes", "yes"), (f"Yes, and {always_text}", "always"),
                   ("No, and tell AshCode what to do differently  (esc)", "no")]
        modal = Choice(titles.get(name, "Allow this tool?"), options, body, role="accent", cancel="no",
                       feedback="no", question="Allow AshCode to do this?")
        value, text = self._run_modal(modal)
        return value, text

    def confirm(self, question: str, default: bool = True) -> bool:
        if not self._started:
            return super().confirm(question, default)
        options = [("Yes", True), ("No", False)]
        value, _ = self._run_modal(Choice("Confirm", options, [question], cancel=False, selected=0 if default else 1))
        return bool(value)

    def choose(self, title: str, options: Sequence[Tuple[str, Any]], body: Sequence[str] = (),
               selected: int = 0, cancel: Any = None, on_change: Optional[Callable[[Any], None]] = None) -> Any:
        if not self._started:
            return super().choose(title, options, body, selected, cancel, on_change)

        def changed(value: Any) -> None:
            if on_change:
                on_change(value)
                with self.lock:
                    self._draw()

        value, _ = self._run_modal(Choice(title, options, body, cancel=cancel, selected=selected,
                                          on_change=changed if on_change else None))
        return value

    def ask_text(self, title: str, prompt: str, initial: str = "", secret: bool = False) -> Optional[str]:
        if not self._started:
            return super().ask_text(title, prompt, initial, secret=secret)
        modal = Choice(title, [("", "text")], feedback="text", feedback_prompt=prompt, cancel="text")
        modal.stage, modal.text_only, modal.secret = "feedback", True, secret
        modal.input.set(initial)
        _, text = self._run_modal(modal)
        return text or None

    def set_title(self, text: str) -> None:
        write(f"\033]0;{text}\007")

    def welcome(self, title: str, subtitle: str, facts: Sequence[Tuple[str, str]], tips: Sequence[str]) -> None:
        t = themes.current
        cols = size()[0] - 1
        logo = [t.style("   ▲   ", "accent", bold=True), t.style("  ▟█▙  ", "accent"), t.style("  ▀▀▀  ", "deep")]
        right = [t.style(title, "accent", bold=True), t.style(subtitle, "dim"), ""]
        rows = [logo[i] + " " + right[i] for i in range(3)]
        keyw = max((width(k) for k, _ in facts), default=0) + 2
        for k, v in facts:
            rows.append("        " + t.style(pad(k, keyw), "dim") + v)
        out = box(rows, cols, "accent")
        if tips:
            out += [t.style(row, "faint") for row in wrap(" · ".join(tips), cols - 1, " ", " ")]
        self._print(out + [""])

    # ---- reading input -------------------------------------------------
    def read_line(self) -> Optional[str]:
        """The next message (None to quit, REWIND for the rewind picker)."""
        if not self._started:
            return super().read_line()
        with self.lock:
            if self.queued:
                text = self.queued.pop(0)
                self._draw()
                return text
            self.idle = True
            self._draw()
        try:
            while True:
                try:
                    return self._submitted.get(timeout=0.2)
                except queue.Empty:
                    continue
        finally:
            with self.lock:
                self.idle = False

    def prefill(self, text: str) -> None:
        with self.lock:
            self.editor.set(text)
            self._draw()

    def clear_screen(self) -> None:
        with self.lock:
            write("\033[2J\033[H")
            self._live = []
            self._at_blank = True
            self._draw()

    # ---- keys ----------------------------------------------------------
    def _key_loop(self) -> None:
        while not self._keys_stop.is_set():
            try:
                keys = self.raw.read(0.05)
            except Exception:
                time.sleep(0.05)
                continue
            for key in keys:
                try:
                    self.handle_key(key)
                except Exception as error:  # never let a key kill the session
                    with self.lock:
                        self._flash(f"key error: {error}", "error")

    def _interrupt(self) -> None:
        now = time.monotonic()
        if now - self._interrupt_at < 1.5:
            return
        self._interrupt_at = now
        self._flash("interrupting…", "warn", 1.5)
        if not IS_WINDOWS and hasattr(signal, "pthread_kill") and \
                signal.getsignal(signal.SIGINT) is signal.default_int_handler and self._main_ident:
            signal.pthread_kill(self._main_ident, signal.SIGINT)
        else:
            _thread.interrupt_main()

    def _submit(self) -> None:
        route = self._route()
        text = self.editor.text
        detected_command = self.shell_sticky or (self.classifier is not None and not text.startswith("!")
                                                 and self._classify_plain(text) == "command")
        raw, full = self.editor.take()
        self.route_override = None
        if not full.strip():
            return
        if route == "command" and not full.startswith("!"):
            full = "!" + full                      # AshCode runs lines that start with ! in the shell
        elif route == "message" and detected_command:
            full = "\x01" + full                   # looked like a command, but you chose to send it
        if self.editor.remember(raw):
            self._save_history(raw)
        self.show_help = False
        if self.idle and not self.busy:
            self._submitted.put(full)
        else:
            self.queued.append(full)

    def _hands_over(self) -> bool:
        text = self.editor.text.strip()
        if text.startswith("!!"):
            return True
        try:
            return bool(self.interactive_check and self.interactive_check(text))
        except Exception:
            return False

    def _classify_plain(self, text: str) -> str:
        try:
            return self.classifier(text) if self.classifier else "message"
        except Exception:
            return "message"

    def set_shell_mode(self, on: bool) -> None:
        with self.lock:
            self.shell_sticky = on
            self.route_override = None
            self._flash(f"shell mode {'on: every line runs as a command' if on else 'off'}", "bash", 2.0)
            self._draw()

    def _accept_menu(self, submit: bool) -> bool:
        """Apply the highlighted menu item. True when a menu was open."""
        menu = self._menu()
        if not menu:
            return False
        kind, items = menu
        name, args, _ = items[min(self.menu_index, len(items) - 1)]
        if kind == "slash":
            typed = self.editor.text.strip()
            if submit and (typed == name or not args):
                self.editor.set(name)
                self._submit()
            else:
                self.editor.set(name + " ")
            return True
        text, cursor = self.editor.text, self.editor.cursor
        m = re.search(r"@([^\s@]*)$", text[:cursor])
        if m:
            self.editor.set(text[:m.start(1)] + name + " " + text[cursor:], m.start(1) + len(name) + 1)
        return True

    def _cycle_mode(self) -> None:
        if self.on_cycle_mode:
            mode = self.on_cycle_mode()
            names = {"default": "default: asks before edits and commands", "accept-edits": "accept edits",
                     "plan": "plan mode: read-only", "yolo": "yolo: never asks"}
            self._flash("mode → " + names.get(mode, mode), "accent2", 1.5)

    def handle_key(self, k: Key) -> None:
        with self.lock:
            self._handle_key(k)
            if not self.editor.text:
                self.route_override = None
            self._draw()

    def _handle_key(self, k: Key) -> None:
        now = time.monotonic()
        if self.modal is not None:
            self.modal.key(k)
            return
        ed = self.editor
        name = k.name
        if name == "esc":
            if self.busy:
                self._interrupt()
            elif self.show_help:
                self.show_help = False
            elif self._menu():
                self._menu_dismissed = ed.version
            elif self.shell_sticky and not ed.text:
                self.shell_sticky = False
                self._flash("shell mode off", "bash", 1.5)
            elif ed.text:
                if now - self._last_esc < 0.8:
                    ed.clear()
                else:
                    self._flash("esc again to clear", "dim", 0.8)
            elif self.idle:
                if now - self._last_esc < 0.8:
                    self._submitted.put(REWIND)
                else:
                    self._flash("esc again to rewind the conversation", "dim", 0.8)
            self._last_esc = now
            return
        if name == "ctrl+c":
            if self.busy:
                self._interrupt()
            elif ed.text:
                ed.clear()
            elif now - self._last_ctrl_c < 2.0:
                self._submitted.put(None)
            else:
                self._flash("ctrl+c again to quit", "warn", 2.0)
            self._last_ctrl_c = now
            return
        if name == "ctrl+d":
            if not ed.text and self.idle:
                self._submitted.put(None)
            else:
                ed.delete()
            return
        if name == "shift+tab":
            self._cycle_mode()
            return
        if name == "ctrl+l":
            write("\033[2J\033[H")
            self._live = []
            self._at_blank = True
            return
        if name == "ctrl+o":
            self.show_thinking = not self.show_thinking
            self._flash("thinking " + ("shown" if self.show_thinking else "hidden"), "accent2", 1.5)
            return
        if name == "ctrl+z" and not IS_WINDOWS:
            self._suspend_process()
            return
        if name == "enter":
            if self._accept_menu(submit=True):
                return
            if ed.text.strip() == "!":             # ! on its own: shell mode on or off
                ed.clear()
                self.shell_sticky = not self.shell_sticky
                self.route_override = None
                self._flash(f"shell mode {'on: every line runs as a command' if self.shell_sticky else 'off'}",
                            "bash", 2.0)
                return
            if ed.text[:ed.cursor].endswith("\\") and ed.cursor == len(ed.text):
                ed.backspace()
                ed.insert("\n")
                return
            self._submit()
            return
        if name == "newline":
            ed.insert("\n")
            return
        if name == "tab":
            if self._accept_menu(submit=False):
                return
            if ed.text.strip() and not ed.text.startswith(("!", "/", "#")):
                self.route_override = "message" if self._route() == "command" else "command"
            return
        if name in ("up", "down"):
            menu = self._menu()
            if menu:
                n = len(menu[1])
                self.menu_index = (self.menu_index + (-1 if name == "up" else 1)) % n
            elif name == "up":
                ed.up()
            else:
                ed.down()
            return
        if name == "char":
            if k.text == "?" and not ed.text:
                self.show_help = not self.show_help
                return
            self.show_help = False
            ed.insert(k.text)
            return
        if name == "paste":
            ed.paste(k.text)
            return
        actions = {"backspace": ed.backspace, "delete": ed.delete, "left": ed.left, "right": ed.right,
                   "home": ed.home, "end": ed.end, "ctrl+a": ed.home, "ctrl+e": ed.end, "ctrl+b": ed.left,
                   "ctrl+f": ed.right, "word-left": ed.word_left, "word-right": ed.word_right,
                   "word-backspace": ed.word_backspace, "ctrl+w": ed.word_backspace, "ctrl+u": ed.kill_back,
                   "ctrl+k": ed.kill_forward, "ctrl+p": ed.up, "ctrl+n": ed.down}
        action = actions.get(name)
        if action:
            action()

    def _suspend_process(self) -> None:
        """Ctrl+Z: give the shell its terminal back; redraw when resumed with `fg`."""
        import os
        write(self._clear_live(size()[0]) + "\033[?25h")
        self.raw.leave()
        try:
            os.kill(0, signal.SIGTSTP)
        finally:
            self.raw.enter()
            write("\033[?25l")

    # ---- animation -----------------------------------------------------
    def _tick(self) -> None:
        while not self._ticker_stop.wait(0.12):
            with self.lock:
                self._frame_no += 1
                animated = self.busy or self.activity or self.pending_tool
                notice_due = self.notice is not None and self.notice[1] <= time.monotonic()
                if notice_due:
                    self.notice = None
                if (animated or notice_due) and (self._started or self.activity or self.busy) \
                        and not self._suspended and not self._stopped:
                    self._draw()
