"""Terminal output: colors, the spinner, streamed text, tool lines, diffs, prompts."""

from __future__ import annotations

import os
import shutil
import sys
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from . import theme as themes

IS_WINDOWS = sys.platform == "win32"


def setup_console() -> None:
    """UTF-8 output and ANSI colors, Windows included."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
    if IS_WINDOWS:
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.GetStdHandle(-11)
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
        except Exception:
            os.system("")


class _ThemeSwitch(type):
    @property
    def on(cls) -> bool:
        return themes.current.on


class C(metaclass=_ThemeSwitch):
    """Colours by meaning, from the current theme (dark: black and red; light: white, blue, cyan)."""

    @staticmethod
    def dim(t: str) -> str: return themes.current.style(t, "dim")
    @staticmethod
    def bold(t: str) -> str: return themes.current.style(t, bold=True)
    @staticmethod
    def red(t: str) -> str: return themes.current.style(t, "error")
    @staticmethod
    def green(t: str) -> str: return themes.current.style(t, "ok")
    @staticmethod
    def yellow(t: str) -> str: return themes.current.style(t, "warn")
    @staticmethod
    def blue(t: str) -> str: return themes.current.style(t, "accent")
    @staticmethod
    def magenta(t: str) -> str: return themes.current.style(t, "plan")
    @staticmethod
    def cyan(t: str) -> str: return themes.current.style(t, "accent2")
    @staticmethod
    def orange(t: str) -> str: return themes.current.style(t, "accent")
    @staticmethod
    def accent(t: str) -> str: return themes.current.style(t, "accent")


def term_width() -> int:
    return max(40, min(120, shutil.get_terminal_size((100, 24)).columns))


BANNER = r"""
     #
    # #      # # #   #     #     ____          _
   #   #    #        #     #    / ___|___   __| | ___
  # # # #    # # #   # # # #   | |   / _ \ / _` |/ _ \
 #       #        #  #     #   | |__| (_) | (_| |  __/
#         #  # # #   #     #    \____\___/ \__,_|\___|
"""


class Spinner:
    FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def __init__(self, label: str = "Thinking"):
        self.label = label
        self.started = 0.0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.active = False

    def start(self, label: Optional[str] = None) -> None:
        if label:
            self.label = label
        if self.active or not sys.stdout.isatty():
            return
        self.started = time.monotonic()
        self._stop.clear()
        self.active = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        i = 0
        while not self._stop.wait(0.1):
            elapsed = time.monotonic() - self.started
            hint = "  (reading the prompt: a local model's first turn is the slow one)" if elapsed > 20 else ""
            line = f"{self.FRAMES[i % len(self.FRAMES)]} {self.label}… {elapsed:.0f}s · ctrl+c to interrupt{hint}"
            sys.stdout.write("\r" + C.accent(line[: term_width() - 1]) + "\033[K")
            sys.stdout.flush()
            i += 1

    def stop(self) -> None:
        if not self.active:
            return
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
        sys.stdout.write("\r\033[K")
        sys.stdout.flush()
        self.active = False


class UI:
    """Everything the agent prints goes through here (tests swap in a quiet one)."""

    def __init__(self, show_thinking: bool = True, interactive: bool = True, quiet: bool = False):
        self.show_thinking = show_thinking
        self.interactive = interactive
        self.quiet = quiet
        self.spinner = Spinner()
        self._mode: Optional[str] = None   # "text" | "reasoning" while streaming
        self._line_open = False

    # ---- low level -----------------------------------------------------
    def out(self, text: str = "", end: str = "\n") -> None:
        if self.quiet:
            return
        sys.stdout.write(text + end)
        sys.stdout.flush()

    def info(self, text: str) -> None:
        self.out(C.dim(text))

    def warn(self, text: str) -> None:
        self.out(C.yellow(text))

    def error(self, text: str) -> None:
        self.out(C.red(text))

    # ---- a model turn --------------------------------------------------
    def begin_turn(self, label: str = "Thinking") -> None:
        self._mode = None
        if not self.quiet:
            self.spinner.start(label)

    def on_event(self, kind: str, data: Any) -> None:
        if self.quiet:
            return
        if kind == "keepalive":
            return
        if kind == "compaction":
            self.spinner.stop()
            n = (data or {}).get("summarized_messages", "?")
            self.info(f"  (the server summarized {n} earlier messages to fit its context)")
            return
        if kind == "tool":
            self.spinner.stop()
            self._close_stream()
            return
        self.spinner.stop()
        if kind == "reasoning":
            if not self.show_thinking:
                if self._mode != "reasoning":
                    self._mode = "reasoning"
                    self.out(C.dim("∴ thinking…"))
                return
            if self._mode != "reasoning":
                self._close_stream()
                self.out(C.dim("∴ "), end="")
                self._mode = "reasoning"
            self.out(C.dim(data), end="")
            self._line_open = not str(data).endswith("\n")
        elif kind == "text":
            if self._mode != "text":
                self._close_stream()
                self.out(C.bold("● "), end="")
                self._mode = "text"
            self.out(data, end="")
            self._line_open = not str(data).endswith("\n")

    def _close_stream(self) -> None:
        if self._mode is not None and self._line_open:
            self.out("")
        if self._mode is not None:
            self.out("")
        self._mode = None
        self._line_open = False

    def end_turn(self) -> None:
        self.spinner.stop()
        self._close_stream()

    # ---- tools ---------------------------------------------------------
    def tool_call(self, label: str) -> None:
        self.out(C.accent("● ") + C.bold(label))

    def tool_result(self, summary: str, is_error: bool = False, display: Optional[str] = None,
                    kind: str = "") -> None:
        mark = C.dim("  ⎿  ")
        self.out(mark + (C.red(summary) if is_error else C.dim(summary)))
        if display:
            if kind == "todo":
                self.render_todos(display)
            else:
                self.render_diff(display, indent="     ")

    def render_todos(self, text: str) -> None:
        for line in text.splitlines():
            if line.startswith("[x]"):
                self.out("     " + C.green("☒ ") + C.dim(line[4:]))
            elif line.startswith("[~]"):
                self.out("     " + C.yellow("◐ ") + C.bold(line[4:]))
            else:
                self.out("     " + "☐ " + line[4:])

    def render_diff(self, diff: str, indent: str = "  ", max_lines: int = 60) -> None:
        lines = diff.splitlines()
        for line in lines[:max_lines]:
            if line.startswith(("+++", "---")):
                self.out(indent + C.dim(line))
            elif line.startswith("+"):
                self.out(indent + C.green(line))
            elif line.startswith("-"):
                self.out(indent + C.red(line))
            elif line.startswith("@@"):
                self.out(indent + C.cyan(line))
            else:
                self.out(indent + C.dim(line))
        if len(lines) > max_lines:
            self.out(indent + C.dim(f"... {len(lines) - max_lines} more lines"))

    # ---- questions -----------------------------------------------------
    def ask_permission(self, label: str, preview: Optional[str], always_text: str) -> Tuple[str, str]:
        """Returns ("yes"|"always"|"no", feedback)."""
        self.spinner.stop()
        if not self.interactive:
            return "no", "not allowed in non-interactive mode (use --mode or an allow rule)"
        width = term_width()
        self.out(C.accent("╭" + "─" * (width - 2)))
        self.out(C.accent("│ ") + C.bold("AshCode wants to run: ") + label)
        if preview:
            self.out(C.accent("│"))
            if preview.startswith(("---", "@@", "new file")) or "\n+" in preview:
                self.render_diff(preview, indent=C.accent("│ ") + " ", max_lines=40)
            else:
                for line in preview.splitlines()[:20]:
                    self.out(C.accent("│ ") + " " + line)
        self.out(C.accent("│"))
        self.out(C.accent("│ ") + "1. Yes")
        self.out(C.accent("│ ") + f"2. Yes, and {always_text}")
        self.out(C.accent("│ ") + "3. No, and tell AshCode what to do instead")
        self.out(C.accent("╰" + "─" * (width - 2)))
        while True:
            try:
                answer = input(C.bold("  choice [1/2/3]: ")).strip().lower()
            except EOFError:
                return "no", ""
            if answer in ("1", "y", "yes", ""):
                return "yes", ""
            if answer in ("2", "a", "always"):
                return "always", ""
            if answer in ("3", "n", "no"):
                try:
                    feedback = input(C.bold("  what should it do instead? (enter to just stop) ")).strip()
                except EOFError:
                    feedback = ""
                return "no", feedback
            self.out("  type 1, 2 or 3")

    # ---- the session (the TUI does these in place) -------------------------
    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.spinner.stop()

    @contextmanager
    def working(self, label: Optional[str] = None) -> Iterator[None]:
        try:
            yield
        finally:
            if label is None:
                self.out("")

    @contextmanager
    def suspend(self) -> Iterator[None]:
        yield

    def set_status(self, text: Optional[str]) -> None:
        if self.quiet or not self.interactive:
            return
        sys.stdout.write("\r" + C.dim((text or "")[: term_width() - 1]) + "\033[K" + ("" if text else ""))
        sys.stdout.flush()

    def echo_user(self, text: str, command: bool = False) -> None:
        pass   # the terminal already shows what was typed

    def set_shell_mode(self, on: bool) -> None:
        self.shell_sticky = on

    def prefill(self, text: str) -> None:
        self.info("  (to edit and resend:) " + text.replace("\n", " ")[:200])

    def clear_screen(self) -> None:
        self.out("\033[2J\033[H", end="")

    def welcome(self, title: str, subtitle: str, facts: Sequence[Tuple[str, str]], tips: Sequence[str]) -> None:
        self.out(C.accent(BANNER.rstrip("\n")))
        self.out(f"  {C.bold(title)} · {subtitle}")
        for key, value in facts:
            self.out(C.dim(f"  {key}: {value}"))
        if tips:
            self.out(C.dim("  " + " · ".join(tips)))
        self.out("")

    def read_line(self) -> Optional[str]:
        """One message: \\ at a line end continues it, \"\"\" opens a multi-line block. None at EOF."""
        glyph = getattr(self, "shell_glyph", "$") if getattr(self, "shell_sticky", False) else "›"
        prompt = C.accent(glyph + " ") if C.on else glyph + " "
        getter = getattr(self, "cwd_getter", None)
        if callable(getter) and getter():
            self.out(C.dim(str(getter())))          # the folder, above every prompt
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

    def choose(self, title: str, options: Sequence[Tuple[str, Any]], body: Sequence[str] = (),
               selected: int = 0, cancel: Any = None, on_change: Optional[Callable[[Any], None]] = None) -> Any:
        if not self.interactive:
            return cancel
        self.out(C.bold(title))
        for line in body:
            self.out("  " + line)
        for i, (label, _) in enumerate(options):
            self.out(f"  {i + 1}. {label}")
        try:
            answer = input(C.bold(f"  choice [1-{len(options)}, enter: {selected + 1}]: ")).strip()
        except EOFError:
            return cancel
        if not answer:
            return options[selected][1]
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1][1]
        return cancel

    def ask_text(self, title: str, prompt: str, initial: str = "", secret: bool = False) -> Optional[str]:
        if not self.interactive:
            return None
        try:
            if secret:
                import getpass
                return getpass.getpass(f"{title}: {prompt} (typing is hidden) ").strip() or None
            return input(f"{title}: {prompt} ").strip() or None
        except (EOFError, KeyboardInterrupt):
            return None

    def set_title(self, text: str) -> None:
        if self.interactive and not self.quiet and sys.stdout.isatty():
            sys.stdout.write(f"\033]0;{text}\007")
            sys.stdout.flush()

    def confirm(self, question: str, default: bool = True) -> bool:
        if not self.interactive:
            return default
        suffix = " [Y/n] " if default else " [y/N] "
        try:
            answer = input(question + suffix).strip().lower()
        except EOFError:
            return default
        if not answer:
            return default
        return answer in ("y", "yes")


class QuietUI(UI):
    """For tests and `-p`: no spinner, no colors, permission answers scripted."""

    def __init__(self, answers: Optional[List[str]] = None, quiet: bool = True):
        super().__init__(show_thinking=False, interactive=False, quiet=quiet)
        self.answers = list(answers or [])
        self.asked: List[str] = []

    def ask_permission(self, label, preview, always_text):
        self.asked.append(label)
        if self.answers:
            return self.answers.pop(0), ""
        return "no", "not allowed in non-interactive mode (use --mode or an allow rule)"
