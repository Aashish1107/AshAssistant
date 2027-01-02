"""Starting AshCode with a double-click: the project picker, recent projects, and Windows setup.

AshCode.exe (windows/launcher.c) runs `python -m ashcode --pick` in a terminal window. This module
asks which project to open, remembers recent ones, and on first start offers to add AshCode to the
Start menu and desktop, an "Open AshCode here" entry to folders' right-click menu, and a Windows
Terminal profile in AshCode's colours.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .config import ash_home

PROJECT_MARKERS = (".git", ".ash", "CMakeLists.txt", "package.json", "pyproject.toml", "Cargo.toml", "go.mod",
                   "Makefile", "ASH.md", "setup.py", "pom.xml", "build.gradle")

# Windows Terminal colour schemes for AshCode's two themes.
EMBER = {"name": "AshCode Ember", "background": "#0A0A0A", "foreground": "#ECECEC", "cursorColor": "#EF3340",
         "selectionBackground": "#5A1016", "black": "#0A0A0A", "red": "#E0262F", "green": "#4AC980",
         "yellow": "#F5B43C", "blue": "#4F8CFF", "purple": "#C06CFF", "cyan": "#3FC1C9", "white": "#D9D9D9",
         "brightBlack": "#5C5C66", "brightRed": "#FF5A5F", "brightGreen": "#6EE7A0", "brightYellow": "#FFD166",
         "brightBlue": "#7AA8FF", "brightPurple": "#D89BFF", "brightCyan": "#6FE3EA", "brightWhite": "#FFFFFF"}
DAYLIGHT = {"name": "AshCode Daylight", "background": "#FFFFFF", "foreground": "#181A20", "cursorColor": "#1565E6",
            "selectionBackground": "#DDECFF", "black": "#181A20", "red": "#CF222E", "green": "#1A7F37",
            "yellow": "#9A6700", "blue": "#1565E6", "purple": "#8250DF", "cyan": "#0091AA", "white": "#6E7781",
            "brightBlack": "#57606A", "brightRed": "#FF4B55", "brightGreen": "#2DA44E", "brightYellow": "#BF8700",
            "brightBlue": "#218BFF", "brightPurple": "#A475F9", "brightCyan": "#00B3D1", "brightWhite": "#8C959F"}
WT_GUID = "{6f0e3a8c-5d1b-4a7e-9c2f-a5c0de000001}"


# --------------------------------------------------------------------------
# recent projects
# --------------------------------------------------------------------------

def _recent_file() -> Path:
    return ash_home() / "recent_projects.json"


def recent_projects() -> List[Path]:
    try:
        items = json.loads(_recent_file().read_text("utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for item in items:
        p = Path(item.get("path", "")) if isinstance(item, dict) else Path(str(item))
        if p.is_dir():
            out.append(p)
    return out


def remember_project(path: Path) -> None:
    path = Path(path).resolve()
    if path == Path.home().resolve() or path == Path(path.anchor):
        return
    items = [{"path": str(path), "when": time.strftime("%Y-%m-%d %H:%M")}]
    try:
        old = json.loads(_recent_file().read_text("utf-8"))
    except (OSError, ValueError):
        old = []
    for item in old:
        p = item.get("path") if isinstance(item, dict) else item
        if p and Path(p) != path and len(items) < 12:
            items.append(item if isinstance(item, dict) else {"path": p, "when": ""})
    try:
        _recent_file().parent.mkdir(parents=True, exist_ok=True)
        _recent_file().write_text(json.dumps(items, indent=1), encoding="utf-8")
    except OSError:
        pass


def remember_repo() -> None:
    """Tell AshCode.exe where AshAssistant lives, so a copy of it elsewhere still starts."""
    repo = os.environ.get("ASHCODE_REPO")
    if not repo:
        return
    try:
        target = ash_home() / "repo_path.txt"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(repo, encoding="utf-8")
    except OSError:
        pass


def looks_like_project(path: Path) -> bool:
    return any((path / m).exists() for m in PROJECT_MARKERS)


def _short(path: Path) -> str:
    home = str(Path.home())
    s = str(path)
    return "~" + s[len(home):] if s.startswith(home) else s


# --------------------------------------------------------------------------
# choosing a folder
# --------------------------------------------------------------------------

def browse_folder(start: Optional[Path] = None) -> Optional[str]:
    """The system's folder dialog (tkinter, else PowerShell on Windows)."""
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        chosen = filedialog.askdirectory(title="Open a project in AshCode", mustexist=True,
                                         initialdir=str(start or Path.home()))
        root.destroy()
        return chosen or None
    except Exception:
        pass
    if sys.platform == "win32" and shutil.which("powershell"):
        script = ("Add-Type -AssemblyName System.Windows.Forms; $d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                  "$d.Description = 'Open a project in AshCode'; $d.ShowNewFolderButton = $true; "
                  "if ($d.ShowDialog() -eq 'OK') { $d.SelectedPath }")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", script], capture_output=True,
                                 text=True, timeout=600).stdout.strip()
            return out or None
        except (OSError, subprocess.TimeoutExpired):
            return None
    return None


def pick_project(ui) -> Optional[str]:
    """Ask which project to open: a path, "demo", or None to quit."""
    while True:
        recents = recent_projects()
        options = [(f"{p.name or str(p)}   {_short(p)}", str(p)) for p in recents[:8]]
        options += [("Browse for a folder…", "browse"), ("Type a folder path…", "type"),
                    ("My home folder", str(Path.home())), ("Try the demo (no model needed)", "demo"), ("Quit", "quit")]
        body = ["Which project do you want to work on? AshCode reads and edits the files in that folder",
                "and runs commands there."]
        if not recents:
            body.append("(Folders you open are listed here next time.)")
        choice = ui.choose("AshCode · open a project", options, body, cancel="quit")
        if choice in (None, "quit"):
            return None
        if choice == "browse":
            path = browse_folder()
            if path and Path(path).is_dir():
                return path
            continue
        if choice == "type":
            text = ui.ask_text("Open a project", "Folder path (Enter to open, Esc to go back)")
            if text and Path(os.path.expandvars(os.path.expanduser(text.strip().strip('"')))).is_dir():
                return os.path.expandvars(os.path.expanduser(text.strip().strip('"')))
            if text:
                ui.warn(f"  no such folder: {text}")
            continue
        return choice


def choose_project_interactive() -> Optional[str]:
    """The picker in its own short-lived screen, before the session starts."""
    from .tui import TUI
    ui = TUI(animate=False)
    ui.start()
    try:
        return pick_project(ui)
    finally:
        ui.stop()


# --------------------------------------------------------------------------
# Windows: Start menu, desktop, right-click menu, Windows Terminal profile
# --------------------------------------------------------------------------

def _wt_fragment_dir() -> Optional[Path]:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    return Path(local) / "Microsoft" / "Windows Terminal" / "Fragments" / "AshCode"


def windows_terminal_installed() -> bool:
    local = os.environ.get("LOCALAPPDATA")
    if shutil.which("wt") or shutil.which("wt.exe"):
        return True
    return bool(local) and any((Path(local) / "Packages").glob("Microsoft.WindowsTerminal*"))


def terminal_fragment(exe: str, icon: str, dark: bool = True) -> Dict:
    return {"profiles": [{"name": "AshCode", "guid": WT_GUID, "commandline": f'"{exe}"', "icon": icon,
                          "colorScheme": EMBER["name"] if dark else DAYLIGHT["name"],
                          "tabColor": "#EF3340" if dark else "#1565E6", "startingDirectory": "%USERPROFILE%",
                          "hidden": False}],
            "schemes": [EMBER, DAYLIGHT]}


SHORTCUT_SCRIPT = r"""
$ws = New-Object -ComObject WScript.Shell
foreach ($folder in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
  $path = Join-Path $folder 'AshCode.lnk'
  $s = $ws.CreateShortcut($path)
  $s.TargetPath = $env:ASH_EXE
  $s.WorkingDirectory = $env:USERPROFILE
  $s.IconLocation = "$($env:ASH_EXE),0"
  $s.Description = 'AshCode - your local coding agent'
  $s.Save()
  Write-Output $path
}
"""
REMOVE_SCRIPT = r"""
foreach ($folder in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
  $path = Join-Path $folder 'AshCode.lnk'
  if (Test-Path $path) { Remove-Item $path; Write-Output $path }
}
"""
MENU_KEYS = (r"Software\Classes\Directory\shell\AshCode", r"Software\Classes\Directory\Background\shell\AshCode")


def install_windows(exe: str, repo: str, out: Callable[[str], None], dark: bool = True) -> List[str]:
    """Add AshCode to the Start menu, the desktop, folders' right-click menu and Windows Terminal."""
    done: List[str] = []
    env = dict(os.environ, ASH_EXE=exe)
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                               "-Command", SHORTCUT_SCRIPT], capture_output=True, text=True, timeout=60, env=env)
        for line in proc.stdout.splitlines():
            if line.strip():
                done.append(f"shortcut: {line.strip()}")
        if proc.returncode != 0:
            out(f"  shortcuts: {proc.stderr.strip()[:200]}")
    except (OSError, subprocess.TimeoutExpired) as error:
        out(f"  shortcuts: {error}")
    try:
        import winreg
        for key_path in MENU_KEYS:
            key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path)
            winreg.SetValueEx(key, "MUIVerb", 0, winreg.REG_SZ, "Open AshCode here")
            winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, f'"{exe}",0')
            winreg.CloseKey(key)
            cmd = winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path + r"\command")
            winreg.SetValueEx(cmd, "", 0, winreg.REG_SZ, f'"{exe}" "%V"')
            winreg.CloseKey(cmd)
        done.append("right-click menu: “Open AshCode here” on folders (Windows 11: under “Show more options”)")
    except Exception as error:   # no winreg off Windows, or a policy blocks it
        out(f"  right-click menu: {error}")
    frag = _wt_fragment_dir()
    if frag is not None and windows_terminal_installed():
        try:
            frag.mkdir(parents=True, exist_ok=True)
            icon = str(Path(repo) / "windows" / "ashcode.ico")
            (frag / "ashcode.json").write_text(json.dumps(terminal_fragment(exe, icon, dark), indent=2),
                                               encoding="utf-8")
            done.append("Windows Terminal: an “AshCode” profile with the AshCode colours")
        except OSError as error:
            out(f"  Windows Terminal profile: {error}")
    return done


def remove_windows(out: Callable[[str], None]) -> List[str]:
    done: List[str] = []
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", REMOVE_SCRIPT],
                              capture_output=True, text=True, timeout=60)
        done += [f"removed {l.strip()}" for l in proc.stdout.splitlines() if l.strip()]
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        import winreg
        for key_path in MENU_KEYS:
            for sub in (key_path + r"\command", key_path):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
                except OSError:
                    pass
        done.append("removed the right-click menu entries")
    except Exception:
        pass
    frag = _wt_fragment_dir()
    if frag is not None and (frag / "ashcode.json").exists():
        try:
            (frag / "ashcode.json").unlink()
            frag.rmdir()
            done.append("removed the Windows Terminal profile")
        except OSError:
            pass
    return done


def offer_windows_setup(ui, config) -> None:
    """Once, when started from AshCode.exe: offer the Start menu, desktop and right-click entries."""
    from .config import save_user_setting
    exe = os.environ.get("ASHCODE_LAUNCHER")
    if sys.platform != "win32" or not exe or config.get("windows_setup"):
        return
    choice = ui.choose("Set up AshCode on this PC?", [
        ("Yes: Start menu and desktop icons, “Open AshCode here” on folders, a Windows Terminal profile", "yes"),
        ("Not now", "later"), ("Don't ask again", "never")],
        ["Then AshCode starts from the Start menu, the desktop, or any folder's right-click menu.",
         "Undo any time with: ashcode remove-windows"], cancel="later")
    if choice == "yes":
        from . import theme as themes
        for line in install_windows(exe, os.environ.get("ASHCODE_REPO", ""), ui.warn, themes.current.name == "dark"):
            ui.info("  ✓ " + line)
        save_user_setting("windows_setup", "done")
    elif choice == "never":
        save_user_setting("windows_setup", "never")


def setup_windows_main(argv: List[str]) -> int:
    """`ashcode setup-windows` / `ashcode remove-windows` from a terminal."""
    remove = bool(argv and argv[0] == "remove")
    if sys.platform != "win32":
        print("This sets up Windows shortcuts; run it on Windows.")
        return 1
    if remove:
        for line in remove_windows(print):
            print("  " + line)
        return 0
    repo = os.environ.get("ASHCODE_REPO") or str(Path(__file__).resolve().parent.parent)
    exe = os.environ.get("ASHCODE_LAUNCHER") or str(Path(repo) / "AshCode.exe")
    if not Path(exe).is_file():
        print(f"AshCode.exe is not at {exe}. Build it with windows\\build.cmd, or pull the latest AshAssistant.")
        return 1
    from .config import save_user_setting
    for line in install_windows(exe, repo, print):
        print("  ✓ " + line)
    save_user_setting("windows_setup", "done")
    return 0
