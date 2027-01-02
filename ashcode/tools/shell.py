"""bash: run a shell command (PowerShell or cmd on Windows), keeping the working directory."""

from __future__ import annotations

import base64
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .base import Tool, ToolContext, ToolError, ToolResult, truncate

MARK = "__ASHCODE_CWD__"
DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 600
IS_WINDOWS = sys.platform == "win32"


def pick_shell(preference: str = "auto") -> Tuple[str, str]:
    """(kind, executable). kind is bash, sh, powershell or cmd."""
    pref = (preference or "auto").lower()
    if pref in ("bash", "sh"):
        exe = shutil.which(pref)
        if exe:
            return pref, exe
    if pref in ("powershell", "pwsh"):
        exe = shutil.which("pwsh") or shutil.which("powershell")
        if exe:
            return "powershell", exe
    if pref == "cmd":
        return "cmd", os.environ.get("COMSPEC", "cmd.exe")
    if IS_WINDOWS:
        exe = shutil.which("pwsh") or shutil.which("powershell")
        if exe:
            return "powershell", exe
        return "cmd", os.environ.get("COMSPEC", "cmd.exe")
    exe = shutil.which("bash")
    if exe:
        return "bash", exe
    return "sh", shutil.which("sh") or "/bin/sh"


def _build(kind: str, exe: str, command: str) -> List[str]:
    if kind in ("bash", "sh"):
        script = (f"{command}\n__ash_rc=$?\n"
                  f"printf '\\n{MARK}%s\\n' \"$PWD\"\nexit $__ash_rc\n")
        return [exe, "-c", script]
    if kind == "powershell":
        script = (
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
            "$ProgressPreference = 'SilentlyContinue'\n"
            "$global:LASTEXITCODE = $null\n"
            f"{command}\n"
            "$__ash_ok = $?\n"
            "$__ash_rc = if ($global:LASTEXITCODE -ne $null) { $global:LASTEXITCODE } "
            "elseif ($__ash_ok) { 0 } else { 1 }\n"
            f"Write-Output \"`n{MARK}$((Get-Location).Path)\"\n"
            "exit $__ash_rc\n"
        )
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        return [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-EncodedCommand", encoded]
    # cmd.exe: delayed expansion so !CD! is read after the command ran.
    line = (f"{command} & set __ash_rc=!errorlevel! & echo.& echo {MARK}!CD! "
            "& exit /b !__ash_rc!")
    return [exe, "/d", "/v:on", "/s", "/c", line]


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_command(command: str, cwd: Path, timeout: float = DEFAULT_TIMEOUT,
                shell_pref: str = "auto") -> Tuple[int, str, Optional[Path], bool]:
    """Run `command`. Returns (exit code, output, new cwd or None, timed_out)."""
    kind, exe = pick_shell(shell_pref)
    argv = _build(kind, exe, command)
    env = dict(os.environ)
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    env.setdefault("GIT_PAGER", "cat")
    env.setdefault("PAGER", "cat")
    env["ASHCODE"] = "1"
    kwargs: Dict[str, Any] = dict(cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, env=env)
    if IS_WINDOWS:
        kwargs["creationflags"] = 0x00000200  # CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(argv, **kwargs)
    timed_out = False
    try:
        data, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc)
        data, _ = proc.communicate()
    except KeyboardInterrupt:
        _kill_tree(proc)
        proc.communicate()
        raise
    text = data.decode("utf-8", "replace").replace("\r\n", "\n")
    new_cwd: Optional[Path] = None
    if MARK in text:
        before, _, after = text.rpartition(MARK)
        candidate = after.strip().splitlines()[0] if after.strip() else ""
        text = before.rstrip("\n")
        if candidate and Path(candidate).is_dir():
            new_cwd = Path(candidate)
    return proc.returncode if not timed_out else -1, text, new_cwd, timed_out


class Bash(Tool):
    name = "bash"
    kind = "exec"
    description = ("Run a shell command and return its output (stdout and stderr). The working "
                   "directory persists between calls (cd works). Use it for git, builds, tests and "
                   "package managers; use read_file/glob/grep instead of cat/find/grep. "
                   "Commands must not wait for input.")
    parameters = {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "the command line"},
            "timeout": {"type": "integer",
                        "description": f"seconds before it is stopped (default {DEFAULT_TIMEOUT}, max {MAX_TIMEOUT})"},
        },
        "required": ["command"],
    }

    def __init__(self) -> None:
        kind, exe = pick_shell()
        note = f" Shell: {kind}."
        if kind == "powershell" and "pwsh" not in Path(exe).name.lower():
            note += " This is Windows PowerShell 5: chain commands with ';', not '&&'."
        elif kind == "cmd":
            note += " Use cmd.exe syntax (dir, type, set)."
        self.description = self.description + note

    def preview(self, args: Dict[str, Any], ctx: ToolContext) -> Optional[str]:
        return f"$ {args.get('command', '')}"

    def run(self, args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
        command = (args.get("command") or "").strip()
        if not command:
            raise ToolError("command is required")
        timeout = min(MAX_TIMEOUT, max(1, int(args.get("timeout") or DEFAULT_TIMEOUT)))
        code, output, new_cwd, timed_out = run_command(command, ctx.cwd, timeout, ctx.shell)
        if new_cwd and new_cwd != ctx.cwd:
            ctx.cwd = new_cwd
        output = truncate(output.strip("\n"), ctx.output_limit)
        notes = []
        if timed_out:
            notes.append(f"[stopped after {timeout}s]")
        elif code != 0:
            notes.append(f"[exit code {code}]")
        if new_cwd:
            notes.append(f"[cwd: {ctx.cwd}]")
        body = output if output else "(no output)"
        if notes:
            body += "\n" + " ".join(notes)
        if code != 0 or "warning:" in output:
            body += _check_summary(command, output, code, ctx)
        lines = len(output.splitlines()) if output else 0
        summary = f"{lines} line{'s' if lines != 1 else ''} of output"
        if timed_out:
            summary += f", timed out after {timeout}s"
        elif code != 0:
            summary += f", exit code {code}"
        return ToolResult(body, summary, is_error=timed_out or code != 0)


def _check_summary(command: str, output: str, code: int, ctx: ToolContext) -> str:
    """Ash-Check's structured reading of a failed build or run, for the model (no fix compiling here)."""
    try:
        from ..check.analyze import analyze
        report = analyze(command, output, code, ctx.cwd, fix=True, verify=False)
    except Exception:
        return ""
    if not report.language or not report.diagnostics:
        return ""
    return "\n\n" + report.summary_for_model()


def interactive_argv(command: str, shell_pref: str = "auto"):
    """How to run a command with the real terminal (no output capture, no cwd marker)."""
    kind, exe = pick_shell(shell_pref)
    if kind in ("bash", "sh"):
        return [exe, "-c", command]
    if kind == "powershell":
        encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
        return [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]
    return f'"{exe}" /d /s /c "{command}"'      # cmd.exe takes the command line as written


def run_interactive(command: str, cwd: Path, shell_pref: str = "auto") -> int:
    """Run a program that needs the keyboard in this terminal; return its exit code.

    Ctrl+C goes to the program: AshCode ignores it until the program exits (with a handler, not
    SIG_IGN, so the program does not inherit the "ignore" setting).
    """
    env = dict(os.environ)
    env["ASHCODE"] = "1"
    for key in ("GIT_TERMINAL_PROMPT", "GIT_PAGER", "PAGER"):
        if env.get(key) in ("0", "cat"):
            env.pop(key)
    previous = None
    try:
        previous = signal.signal(signal.SIGINT, lambda *_: None)
    except (ValueError, OSError):          # not the main thread
        previous = None
    try:
        return subprocess.call(interactive_argv(command, shell_pref), cwd=str(cwd), env=env)
    except OSError as error:
        sys.stderr.write(f"could not start: {error}\n")
        return 127
    finally:
        if previous is not None:
            signal.signal(signal.SIGINT, previous)
