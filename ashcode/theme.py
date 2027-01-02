"""Colour themes: dark is black and red, light is white with blue and cyan.

Every colour AshCode prints comes from a role here ("accent", "dim", "ok", ...),
so a theme is one table. `auto` picks dark or light from the terminal.
"""

from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

RGB = Tuple[int, int, int]

# role -> colour. "bg_*" roles are backgrounds (diff lines, selections).
PALETTES: Dict[str, Dict[str, RGB]] = {
    "dark": {
        "text": (236, 236, 236),
        "dim": (138, 138, 142),
        "faint": (82, 82, 88),
        "accent": (239, 51, 64),       # ember red: borders, prompt, bullets
        "accent2": (255, 107, 107),    # lighter red: headings, inline code
        "deep": (150, 20, 30),         # dark red: secondary borders
        "ok": (74, 201, 128),
        "warn": (245, 180, 60),
        "error": (255, 82, 82),
        "info": (255, 140, 140),
        "plan": (200, 120, 255),
        "bash": (255, 120, 80),
        "memory": (180, 160, 255),
        "code": (255, 140, 140),
        "keyword": (255, 95, 110),
        "string": (240, 200, 120),
        "number": (255, 160, 90),
        "comment": (110, 110, 118),
        "bg_add": (16, 52, 32),
        "bg_del": (70, 14, 20),
        "bg_select": (60, 12, 18),
        "bg_paint": (10, 10, 10),      # the terminal background, when painted
        "fg_paint": (236, 236, 236),
    },
    "light": {
        "text": (24, 26, 32),
        "dim": (96, 104, 118),
        "faint": (176, 184, 196),
        "accent": (21, 101, 230),      # blue: borders, prompt, bullets
        "accent2": (0, 145, 170),      # cyan: headings, inline code
        "deep": (120, 170, 235),
        "ok": (26, 127, 55),
        "warn": (176, 110, 0),
        "error": (207, 34, 46),
        "info": (0, 120, 160),
        "plan": (120, 60, 200),
        "bash": (200, 80, 20),
        "memory": (110, 70, 210),
        "code": (0, 125, 150),
        "keyword": (21, 90, 210),
        "string": (10, 120, 60),
        "number": (180, 80, 0),
        "comment": (140, 148, 160),
        "bg_add": (218, 251, 225),
        "bg_del": (255, 228, 230),
        "bg_select": (221, 236, 255),
        "bg_paint": (255, 255, 255),
        "fg_paint": (24, 26, 32),
    },
}

# For terminals with 16 colours only: role -> SGR code.
BASIC = {
    "dark": {"accent": "91", "accent2": "31", "deep": "31", "info": "91", "code": "91", "keyword": "91",
             "text": "97", "dim": "2", "faint": "90", "ok": "32", "warn": "33", "error": "91",
             "plan": "35", "bash": "33", "memory": "35", "string": "33", "number": "33", "comment": "90",
             "bg_add": "42", "bg_del": "41", "bg_select": "41"},
    "light": {"accent": "94", "accent2": "36", "deep": "34", "info": "36", "code": "36", "keyword": "34",
              "text": "30", "dim": "2", "faint": "90", "ok": "32", "warn": "33", "error": "31",
              "plan": "35", "bash": "33", "memory": "35", "string": "32", "number": "33", "comment": "90",
              "bg_add": "102", "bg_del": "101", "bg_select": "104"},
}

THEME_NAMES = ("auto", "dark", "light")
DESCRIPTIONS = {"dark": "black and red", "light": "white with blue and cyan",
                "auto": "follow the terminal (dark or light)"}


def color_depth() -> int:
    """24 (truecolor), 8 (256 colours), 4 (16 colours) or 0 (none)."""
    if os.environ.get("NO_COLOR"):
        return 0
    forced = os.environ.get("FORCE_COLOR", "")
    if not forced and not (hasattr(sys.stdout, "isatty") and sys.stdout.isatty()):
        return 0
    if os.environ.get("TERM") == "dumb" and not forced:
        return 0
    if forced in ("3",) or os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit"):
        return 24
    if os.environ.get("WT_SESSION") or os.environ.get("TERM_PROGRAM") in (
            "iTerm.app", "vscode", "WezTerm", "Hyper", "ghostty", "Tabby"):
        return 24
    if forced == "2" or "256" in os.environ.get("TERM", ""):
        return 8
    if sys.platform == "win32":
        return 24   # Windows 10+ consoles understand 24-bit colour once VT mode is on
    return 4


def _to_256(rgb: RGB) -> int:
    r, g, b = rgb
    if abs(r - g) < 10 and abs(g - b) < 10:   # greys use the 24-step ramp
        if r < 8:
            return 16
        if r > 248:
            return 231
        return 232 + round((r - 8) / 247 * 23)
    q = lambda v: 0 if v < 48 else 1 if v < 115 else (v - 35) // 40   # noqa: E731
    return 16 + 36 * q(r) + 6 * q(g) + q(b)


@dataclass
class Theme:
    name: str = "dark"                    # the resolved theme: dark | light
    setting: str = "auto"                 # what was asked for: auto | dark | light
    depth: int = 24
    paint: bool = False                   # set the terminal's own background colour
    _cache: Dict[Tuple[str, bool], str] = field(default_factory=dict, repr=False)

    @property
    def on(self) -> bool:
        return self.depth > 0

    def rgb(self, role: str) -> RGB:
        return PALETTES[self.name].get(role, PALETTES[self.name]["text"])

    def code(self, role: str, bg: bool = False) -> str:
        """The SGR parameters for a role (without ESC[ and m)."""
        key = (role, bg)
        if key in self._cache:
            return self._cache[key]
        if self.depth >= 24:
            r, g, b = self.rgb(role)
            value = f"{48 if bg else 38};2;{r};{g};{b}"
        elif self.depth >= 8:
            value = f"{48 if bg else 38};5;{_to_256(self.rgb(role))}"
        else:
            value = BASIC[self.name].get(role, "39")
            if bg and not role.startswith("bg_"):
                value = "7"
        self._cache[key] = value
        return value

    def style(self, text: str, *roles: str, bold: bool = False, italic: bool = False, dim: bool = False,
              under: bool = False, strike: bool = False, bg: Optional[str] = None, reverse: bool = False) -> str:
        if not self.on or not text:
            return text
        parts = [self.code(r) for r in roles]
        if bg:
            parts.append(self.code(bg, bg=True))
        if bold:
            parts.append("1")
        if dim:
            parts.append("2")
        if italic:
            parts.append("3")
        if under:
            parts.append("4")
        if reverse:
            parts.append("7")
        if strike:
            parts.append("9")
        if not parts:
            return text
        return f"\033[{';'.join(parts)}m{text}\033[0m"

    def sgr(self, *roles: str, bold: bool = False, italic: bool = False, bg: Optional[str] = None,
            strike: bool = False, dim: bool = False) -> str:
        """An opening escape only (for spans that the caller closes with RESET)."""
        if not self.on:
            return ""
        parts = [self.code(r) for r in roles]
        if bg:
            parts.append(self.code(bg, bg=True))
        if bold:
            parts.append("1")
        if dim:
            parts.append("2")
        if italic:
            parts.append("3")
        if strike:
            parts.append("9")
        return f"\033[{';'.join(parts)}m" if parts else ""

    # ---- painting the terminal background ---------------------------------
    def paint_sequence(self) -> str:
        """OSC 11/10: make the terminal's background black (dark) or white (light)."""
        if not (self.paint and self.on):
            return ""
        bg = "#%02x%02x%02x" % self.rgb("bg_paint")
        fg = "#%02x%02x%02x" % self.rgb("fg_paint")
        return f"\033]11;{bg}\007\033]10;{fg}\007"

    @staticmethod
    def unpaint_sequence() -> str:
        return "\033]111\007\033]110\007"


RESET = "\033[0m"

# The theme in use. ui.py and tui.py read it; `configure` replaces it.
current = Theme(depth=color_depth())


def detect_dark(timeout: float = 0.15) -> Optional[bool]:
    """Is the terminal background dark? None when nothing tells."""
    fgbg = os.environ.get("COLORFGBG", "")
    if fgbg:
        try:
            bg = int(fgbg.split(";")[-1])
            return bg in (0, 1, 2, 3, 4, 5, 6, 8)
        except ValueError:
            pass
    rgb = query_background(timeout)
    if rgb is not None:
        r, g, b = rgb
        return (0.2126 * r + 0.7152 * g + 0.0722 * b) < 128
    if sys.platform == "win32":
        try:
            import winreg   # the Windows apps theme (Settings > Personalization > Colors)
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                 r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return not bool(value)
        except Exception:
            return None
    return None


def parse_osc11(reply: str) -> Optional[RGB]:
    """'\\033]11;rgb:1e1e/1e1e/1e1e\\007' -> (30, 30, 30)."""
    marker = reply.find("rgb:")
    if marker < 0:
        return None
    body = reply[marker + 4:]
    for end in ("\007", "\033\\", "\033"):
        body = body.split(end)[0]
    parts = body.split("/")
    if len(parts) < 3:
        return None
    try:
        values = []
        for p in parts[:3]:
            p = p.strip()
            values.append(int(p, 16) * 255 // ((16 ** len(p)) - 1))
        return values[0], values[1], values[2]
    except ValueError:
        return None


def query_background(timeout: float = 0.15) -> Optional[RGB]:
    """Ask the terminal for its background colour (OSC 11). POSIX terminals only."""
    if sys.platform == "win32" or os.environ.get("ASHCODE_NO_QUERY"):
        return None
    try:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return None
        import select
        import termios
        import tty
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
    except Exception:
        return None
    reply = ""
    try:
        tty.setraw(fd)
        sys.stdout.write("\033]11;?\007")
        sys.stdout.flush()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            ready, _, _ = select.select([fd], [], [], max(0.0, deadline - time.monotonic()))
            if not ready:
                break
            reply += os.read(fd, 256).decode("latin-1")
            if "\007" in reply or "\033\\" in reply:
                break
    except Exception:
        return None
    finally:
        try:
            termios.tcsetattr(fd, termios.TCSAFLUSH, old)
        except Exception:
            pass
    return parse_osc11(reply)


_detected: Dict[str, Optional[bool]] = {}


def resolve(setting: str, detect: bool = True) -> str:
    """dark | light for a setting; `auto` asks the terminal once and remembers."""
    setting = (os.environ.get("ASHCODE_THEME") or setting or "auto").lower()
    if setting in ("dark", "light"):
        return setting
    if "dark" not in _detected and detect:
        _detected["dark"] = detect_dark()
    dark = _detected.get("dark")
    return "light" if dark is False else "dark"


def configure(setting: str = "auto", paint: bool = False, detect: bool = True) -> Theme:
    """Pick the theme for this run and make it the current one."""
    global current
    setting = (setting or "auto").lower()
    if setting not in THEME_NAMES:
        setting = "auto"
    current = Theme(name=resolve(setting, detect), setting=setting, depth=color_depth(), paint=bool(paint))
    return current


def use(theme: Theme) -> None:
    global current
    current = theme
