"""The terminal underneath the TUI: raw keys, display widths and wrapping.

Stdlib only, on Windows (msvcrt + console modes) and POSIX (termios).
Keys come out as `Key(name, text)`: name is "char", "enter", "up", "shift+tab",
"paste", ...; text carries the typed or pasted characters.
"""

from __future__ import annotations

import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from typing import Callable, Iterator, List, Optional, Tuple

IS_WINDOWS = sys.platform == "win32"
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


# --------------------------------------------------------------------------
# widths and wrapping
# --------------------------------------------------------------------------

def char_width(ch: str) -> int:
    if not ch or ch in "\u200b\u200c\u200d\ufe0e\ufe0f":
        return 0
    code = ord(ch)
    if code < 32 or 0x7f <= code < 0xa0:
        return 0
    if unicodedata.combining(ch):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    if 0x1f300 <= code <= 0x1faff:   # most emoji
        return 2
    return 1


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def width(text: str) -> int:
    """Columns `text` takes on screen (escapes count zero)."""
    return sum(char_width(c) for c in strip_ansi(text))


def _pieces(text: str) -> Iterator[Tuple[bool, str]]:
    """(is_escape, piece) for each escape sequence and each character."""
    pos = 0
    for m in ANSI_RE.finditer(text):
        for ch in text[pos:m.start()]:
            yield False, ch
        yield True, m.group(0)
        pos = m.end()
    for ch in text[pos:]:
        yield False, ch


def truncate(text: str, cols: int, ellipsis: str = "…") -> str:
    """Cut `text` (which may hold escapes) to `cols` columns."""
    if width(text) <= cols:
        return text
    out, used, room = [], 0, max(0, cols - width(ellipsis))
    for esc, piece in _pieces(text):
        if esc:
            out.append(piece)
            continue
        w = char_width(piece)
        if used + w > room:
            break
        out.append(piece)
        used += w
    return "".join(out) + ellipsis + "\033[0m" if "\033[" in text else "".join(out) + ellipsis


def pad(text: str, cols: int) -> str:
    return text + " " * max(0, cols - width(text))


def wrap(text: str, cols: int, first: str = "", rest: str = "") -> List[str]:
    """Word-wrap one line of styled text to `cols` columns.

    `first` and `rest` are the prefixes (bullet, indent) of the first and the
    following rows. Escapes are kept, and the style that is open at a break is
    reopened on the next row.
    """
    cols = max(8, cols)
    rows: List[str] = []
    row, row_w = [first], width(first)
    active = ""            # the last SGR still in force
    word: List[str] = []
    word_w = 0

    def flush_word() -> None:
        nonlocal row, row_w, word, word_w
        if not word:
            return
        if row_w + word_w > cols and row_w > width(rows and rest or first):
            rows.append("".join(row).rstrip() + ("\033[0m" if active else ""))
            row, row_w = [rest, active], width(rest)
            # drop the spaces a row would start with
            while word and word[0] == " ":
                word.pop(0)
                word_w -= 1
        for piece in word:
            if piece.startswith("\033"):
                row.append(piece)
                continue
            w = char_width(piece)
            if row_w + w > cols:   # a word longer than a row: hard break
                rows.append("".join(row) + ("\033[0m" if active else ""))
                row, row_w = [rest, active], width(rest)
            row.append(piece)
            row_w += w
        word, word_w = [], 0

    for esc, piece in _pieces(text):
        if esc:
            word.append(piece)
            if piece.endswith("m"):
                active = "" if piece in ("\033[0m", "\033[m") else piece
            continue
        if piece == " ":
            flush_word()
            word, word_w = [" "], 1
            continue
        if word == [" "]:
            flush_word()
        word.append(piece)
        word_w += char_width(piece)
    flush_word()
    rows.append("".join(row))
    return rows


def rows_needed(line: str, cols: int) -> int:
    """How many screen rows a line takes when the terminal wraps it."""
    w = width(line)
    return max(1, -(-w // max(1, cols)))


def size() -> Tuple[int, int]:
    import shutil
    s = shutil.get_terminal_size((100, 30))
    return max(20, s.columns), max(8, s.lines)


# --------------------------------------------------------------------------
# keys
# --------------------------------------------------------------------------

@dataclass
class Key:
    name: str            # char | enter | newline | backspace | delete | tab | shift+tab | esc
                         # up | down | left | right | home | end | pageup | pagedown
                         # word-left | word-right | word-backspace | paste | ctrl+<letter>
    text: str = ""

    def __repr__(self) -> str:
        return f"Key({self.name!r}{', ' + repr(self.text) if self.text else ''})"


CSI_KEYS = {
    "A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end", "Z": "shift+tab",
    "1~": "home", "7~": "home", "4~": "end", "8~": "end", "3~": "delete", "5~": "pageup", "6~": "pagedown",
    "2~": "insert",
}
CTRL_NAMES = {"\x01": "ctrl+a", "\x02": "ctrl+b", "\x03": "ctrl+c", "\x04": "ctrl+d", "\x05": "ctrl+e",
              "\x06": "ctrl+f", "\x0b": "ctrl+k", "\x0c": "ctrl+l", "\x0e": "ctrl+n", "\x0f": "ctrl+o",
              "\x10": "ctrl+p", "\x12": "ctrl+r", "\x14": "ctrl+t", "\x15": "ctrl+u", "\x16": "ctrl+v",
              "\x17": "ctrl+w", "\x19": "ctrl+y", "\x1a": "ctrl+z", "\x07": "ctrl+g", "\x18": "ctrl+x"}


def decode_posix(data: str) -> Tuple[List[Key], str]:
    """Bytes read from a POSIX terminal -> keys, and what is left over (an unfinished sequence)."""
    keys: List[Key] = []
    i = 0
    n = len(data)
    text: List[str] = []

    def flush_text() -> None:
        if text:
            keys.append(Key("char", "".join(text)))
            text.clear()

    while i < n:
        ch = data[i]
        if ch == "\x1b":
            if i + 1 >= n:
                flush_text()
                return keys, data[i:]          # a lone ESC: wait to see if more follows
            nxt = data[i + 1]
            if nxt == "[":
                if data.startswith("\x1b[200~", i):
                    end = data.find("\x1b[201~", i + 6)
                    if end < 0:
                        flush_text()
                        return keys, data[i:]
                    flush_text()
                    keys.append(Key("paste", data[i + 6:end].replace("\r\n", "\n").replace("\r", "\n")))
                    i = end + 6
                    continue
                m = re.match(r"\x1b\[([0-9;]*)([~A-Za-z])", data[i:])
                if not m:
                    if re.match(r"\x1b\[[0-9;]*$", data[i:]):
                        flush_text()
                        return keys, data[i:]
                    i += 2
                    continue
                params, final = m.group(1), m.group(2)
                flush_text()
                i += m.end()
                mods = params.split(";")
                mod = mods[1] if len(mods) > 1 else ""
                if final == "u" or (final == "~" and mods[0] == "27"):   # CSI-u / modifyOtherKeys
                    code = mods[-1] if final == "~" else mods[0]
                    m2 = mods[1] if final == "u" and len(mods) > 1 else (mods[1] if final == "~" else "")
                    if code == "13":
                        keys.append(Key("newline" if m2 and m2 != "1" else "enter"))
                    elif code == "9" and m2 == "2":
                        keys.append(Key("shift+tab"))
                    elif code == "27":
                        keys.append(Key("esc"))
                    elif code == "127":
                        keys.append(Key("word-backspace" if m2 and m2 != "1" else "backspace"))
                    continue
                if final in "CD" and mod in ("3", "5", "9"):
                    keys.append(Key("word-right" if final == "C" else "word-left"))
                    continue
                name = CSI_KEYS.get(final) if final != "~" else CSI_KEYS.get(mods[0] + "~")
                if name:
                    keys.append(Key(name))
                continue
            if nxt == "O" and i + 2 < n:
                flush_text()
                name = {"A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end"}.get(data[i + 2])
                if name:
                    keys.append(Key(name))
                i += 3
                continue
            if nxt == "O":
                flush_text()
                return keys, data[i:]
            flush_text()
            if nxt in "\r\n":
                keys.append(Key("newline"))
            elif nxt in "\x7f\x08":
                keys.append(Key("word-backspace"))
            elif nxt == "b":
                keys.append(Key("word-left"))
            elif nxt == "f":
                keys.append(Key("word-right"))
            elif nxt == "\x1b":
                keys.append(Key("esc"))
                i += 1
                continue
            else:
                keys.append(Key("esc"))
                i += 1
                continue
            i += 2
            continue
        if ch == "\r":
            flush_text()
            keys.append(Key("enter"))
        elif ch == "\n":
            flush_text()
            keys.append(Key("newline"))
        elif ch in "\x7f\x08":
            flush_text()
            keys.append(Key("backspace"))
        elif ch == "\t":
            flush_text()
            keys.append(Key("tab"))
        elif ch in CTRL_NAMES:
            flush_text()
            keys.append(Key(CTRL_NAMES[ch]))
        elif ord(ch) < 32:
            pass
        else:
            text.append(ch)
        i += 1
    flush_text()
    return keys, ""


WIN_EXTENDED = {"H": "up", "P": "down", "K": "left", "M": "right", "G": "home", "O": "end", "S": "delete",
                "I": "pageup", "Q": "pagedown", "s": "word-left", "t": "word-right", "\x0f": "shift+tab",
                "R": "insert", "\x93": "word-delete"}


def decode_windows(next_char: Callable[[], str], pending: Callable[[], bool]) -> Optional[Key]:
    """One key from msvcrt.getwch-style input (prefix '\\x00'/'\\xe0' for special keys)."""
    ch = next_char()
    if ch in ("\x00", "\xe0"):
        code = next_char()
        name = WIN_EXTENDED.get(code)
        return Key(name) if name else None
    if ch == "\r":
        # a pasted block arrives as fast keystrokes; an Enter followed at once by more is a newline
        return Key("newline" if pending() else "enter")
    if ch == "\n":
        return Key("newline")
    if ch == "\x08":
        return Key("backspace")
    if ch == "\x7f":
        return Key("word-backspace")
    if ch == "\t":
        return Key("tab")
    if ch == "\x1b":
        return Key("esc")
    if ch in CTRL_NAMES:
        return Key(CTRL_NAMES[ch])
    if ord(ch) < 32:
        return None
    return Key("char", ch)


class RawInput:
    """Puts the terminal in raw mode and reads keys (call `read(timeout)` from one thread)."""

    def __init__(self) -> None:
        self.active = False
        self._old = None
        self._buf = ""
        self._win_in_mode: Optional[int] = None

    # ---- modes ---------------------------------------------------------
    def enter(self) -> None:
        if self.active:
            return
        if IS_WINDOWS:
            try:
                import ctypes
                k = ctypes.windll.kernel32  # type: ignore[attr-defined]
                handle = k.GetStdHandle(-10)
                mode = ctypes.c_uint32()
                if k.GetConsoleMode(handle, ctypes.byref(mode)):
                    self._win_in_mode = mode.value
                    # no line input, no echo, and Ctrl+C as a key (not a signal)
                    k.SetConsoleMode(handle, mode.value & ~0x0007)
            except Exception:
                self._win_in_mode = None
        else:
            import termios
            fd = sys.stdin.fileno()
            self._old = termios.tcgetattr(fd)
            new = termios.tcgetattr(fd)
            new[0] &= ~(termios.IXON | termios.ICRNL | termios.INLCR | termios.IGNCR)
            new[3] &= ~(termios.ICANON | termios.ECHO | termios.ISIG | termios.IEXTEN)
            new[6][termios.VMIN] = 1
            new[6][termios.VTIME] = 0
            termios.tcsetattr(fd, termios.TCSADRAIN, new)
            sys.stdout.write("\033[?2004h")      # bracketed paste
            sys.stdout.flush()
        self.active = True

    def leave(self) -> None:
        if not self.active:
            return
        if IS_WINDOWS:
            if self._win_in_mode is not None:
                try:
                    import ctypes
                    k = ctypes.windll.kernel32  # type: ignore[attr-defined]
                    k.SetConsoleMode(k.GetStdHandle(-10), self._win_in_mode)
                except Exception:
                    pass
        elif self._old is not None:
            import termios
            try:
                sys.stdout.write("\033[?2004l")
                sys.stdout.flush()
                termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._old)
            except Exception:
                pass
        self.active = False

    # ---- reading -------------------------------------------------------
    def read(self, timeout: float = 0.05) -> List[Key]:
        return self._read_windows(timeout) if IS_WINDOWS else self._read_posix(timeout)

    def _read_posix(self, timeout: float) -> List[Key]:
        import select
        fd = sys.stdin.fileno()
        ready, _, _ = select.select([fd], [], [], timeout)
        if ready:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                return []
            if not chunk:
                return [Key("ctrl+d")]
            self._buf += chunk.decode("utf-8", "replace")
            # an escape sequence or a paste can arrive in pieces: give it a moment
            for _ in range(20):
                if not (self._buf.endswith("\x1b") or self._buf.startswith("\x1b[200~")
                        and "\x1b[201~" not in self._buf):
                    break
                more, _, _ = select.select([fd], [], [], 0.03)
                if not more:
                    break
                self._buf += os.read(fd, 65536).decode("utf-8", "replace")
        elif not self._buf:
            return []
        keys, rest = decode_posix(self._buf)
        if rest == "\x1b":
            keys.append(Key("esc"))   # nothing followed it in time: the Esc key itself
            rest = ""
        elif rest and not ready:
            rest = ""                 # a fragment that never completed
        self._buf = rest
        return keys

    def _read_windows(self, timeout: float) -> List[Key]:
        import msvcrt
        deadline = time.monotonic() + timeout
        while not msvcrt.kbhit():
            if time.monotonic() >= deadline:
                return []
            time.sleep(0.01)
        keys: List[Key] = []

        def pending() -> bool:
            for _ in range(3):
                if msvcrt.kbhit():
                    return True
                time.sleep(0.003)
            return False

        while msvcrt.kbhit():
            key = decode_windows(msvcrt.getwch, pending)
            if key is None:
                continue
            if key.name == "char" and keys and keys[-1].name == "char":
                keys[-1].text += key.text
            else:
                keys.append(key)
        # many characters at once is a paste: keep its newlines as text
        if len(keys) > 1 and any(k.name == "newline" for k in keys):
            text = "".join(k.text if k.name == "char" else "\n" for k in keys if k.name in ("char", "newline"))
            if all(k.name in ("char", "newline", "enter") for k in keys):
                tail = [Key("enter")] if keys[-1].name == "enter" else []
                return [Key("paste", text)] + tail
        return keys


def write(text: str) -> None:
    try:
        sys.stdout.write(text)
        sys.stdout.flush()
    except (OSError, ValueError):
        pass
