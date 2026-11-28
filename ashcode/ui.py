"""Terminal output: colors, the spinner, streamed text, tool lines, diffs, prompts."""

from __future__ import annotations

import os
import shutil
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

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


def _color_enabled() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    return hasattr(sys.stdout, "isatty") and sys.stdout.isatty()


class C:
    on = _color_enabled()

    @classmethod
    def wrap(cls, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if cls.on else text

    @classmethod
    def dim(cls, t: str) -> str: return cls.wrap("2", t)
    @classmethod
    def bold(cls, t: str) -> str: return cls.wrap("1", t)
    @classmethod
    def red(cls, t: str) -> str: return cls.wrap("31", t)
    @classmethod
    def green(cls, t: str) -> str: return cls.wrap("32", t)
    @classmethod
    def yellow(cls, t: str) -> str: return cls.wrap("33", t)
    @classmethod
    def blue(cls, t: str) -> str: return cls.wrap("34", t)
    @classmethod
    def magenta(cls, t: str) -> str: return cls.wrap("35", t)
    @classmethod
    def cyan(cls, t: str) -> str: return cls.wrap("36", t)
    @classmethod
    def orange(cls, t: str) -> str: return cls.wrap("38;5;208", t)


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
            sys.stdout.write("\r" + C.orange(line[: term_width() - 1]) + "\033[K")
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
                self.out(C.cyan("● "), end="")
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
        self.out(C.green("● ") + C.bold(label))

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
        self.out(C.yellow("╭" + "─" * (width - 2)))
        self.out(C.yellow("│ ") + C.bold("AshCode wants to run: ") + label)
        if preview:
            self.out(C.yellow("│"))
            if preview.startswith(("---", "@@", "new file")) or "\n+" in preview:
                self.render_diff(preview, indent=C.yellow("│ ") + " ", max_lines=40)
            else:
                for line in preview.splitlines()[:20]:
                    self.out(C.yellow("│ ") + " " + line)
        self.out(C.yellow("│"))
        self.out(C.yellow("│ ") + "1. Yes")
        self.out(C.yellow("│ ") + f"2. Yes, and {always_text}")
        self.out(C.yellow("│ ") + "3. No, and tell AshCode what to do instead")
        self.out(C.yellow("╰" + "─" * (width - 2)))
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
