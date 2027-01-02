"""The C# pack: `dotnet build / run / test`, MSBuild, csc and mcs output, unhandled exceptions, test failures.

What it reads:
  path(line,col): error CS0103: The name 'totl' does not exist in the current context [App.csproj]
  App.csproj : error NU1101: Unable to find package Foo.          MSBUILD : error MSB1011: ...
  Unhandled exception. System.NullReferenceException: ...   at Shop.Cart.Total() in Cart.cs:line 12
  Stack overflow. / Repeat 261299 times: / at Shop.Cart.Depth(Int32)
    Failed Shop.Tests.CartTests.Total [4 ms] / Error Message: / Stack Trace: ...   (dotnet test)

Fixes are checked by building a scratch copy of the project (restored once, then incremental
builds), never the user's own folder. A program built with csc (or Mono's mcs) is checked by running
the same csc command on the copy.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .model import Diagnostic, Fix, Note, Report

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[=>]")
FILE_DIAG = re.compile(r"^\s*(?P<file>\S.*?)\((?P<line>\d+)(?:,(?P<col>\d+))?(?:,\d+,\d+)?\)\s*:\s*"
                       r"(?P<sev>error|warning|info)\s+(?P<code>[A-Za-z]+\d+)\s*:\s*(?P<msg>.*?)"
                       r"(?:\s+\[(?P<proj>[^\]]+)\])?\s*$")
OTHER_DIAG = re.compile(r"^\s*(?P<origin>\S.*?)\s*:\s*(?P<sev>error|warning)\s+(?P<code>[A-Za-z]+\d+)\s*:\s*"
                        r"(?P<msg>.*?)(?:\s+\[(?P<proj>[^\]]+)\])?\s*$")
CS_FILE = re.compile(r"\.(?:cs|csx|razor|cshtml)\(\d+")
EXC_HEAD = re.compile(r"^\s*(?:Unhandled [Ee]xception[.:]?\s*)(?P<type>(?:[A-Za-z_][\w`]*\.)*[A-Za-z_]\w*)\s*:\s*"
                      r"(?P<msg>.*)$")
INNER = re.compile(r"^\s*--->\s*(?P<type>(?:[A-Za-z_][\w`]*\.)+[A-Za-z_]\w*)\s*:\s*(?P<msg>.*)$")
FRAME = re.compile(r"^\s*at (?P<method>.+?)(?:\s+\[0x[0-9a-fA-F]+\])?(?: in (?P<file>.+?):(?:line )?(?P<line>\d+))?\s*$")
MONO_HEAD = re.compile(r"^\s*Unhandled [Ee]xception:?\s*$")        # Mono: the exception is on the next line
CSC_NAMES = {"csc", "mcs", "gmcs", "dmcs"}
TEST_FAILED = re.compile(r"^\s*(?:Failed|X)\s+(?P<name>[\w.`<>,+\[\]()\s\"'-]+?)\s+\[(?P<time>[^\]]*)\]\s*$")
TEST_SUMMARY = re.compile(r"^\s*Failed!\s+-\s+Failed:\s+(?P<failed>\d+),\s+Passed:\s+(?P<passed>\d+)")
SKIP_COPY = {"bin", "obj", ".git", ".vs", ".vscode", ".idea", "node_modules", "TestResults", "packages", ".ash"}
CS_EXT = (".cs",)
PROJECT_GLOBS = ("*.csproj", "*.sln", "*.slnx", "*.fsproj")


def csc_step(command: str) -> str:
    """The compile step of a command that uses csc or mcs (or `dotnet …/csc.dll`), or ''."""
    for part in re.split(r"&&|;|\|\|", command):
        words = part.split()
        if not words:
            continue
        exe = words[0].strip('"').replace("\\", "/").rsplit("/", 1)[-1].lower()
        exe = exe[:-4] if exe.endswith(".exe") else exe
        if exe in CSC_NAMES or (exe == "dotnet" and len(words) > 1 and words[1].lower().endswith("csc.dll")):
            return part.strip()
    return ""


def clean(text: str) -> str:
    return ANSI.sub("", text).replace("\r", "")


# --------------------------------------------------------------------------
# which commands and folders are C#
# --------------------------------------------------------------------------

def dotnet_phase(words: List[str]) -> Optional[str]:
    """For a `dotnet …` command: build | build+run | run | None."""
    verb = next((w for w in words[1:] if not w.startswith("-")), "")
    if verb in ("build", "publish", "pack", "msbuild", "restore", "clean", "format"):
        return "build"
    if verb in ("run", "watch", "test"):
        return "build+run"
    if verb.lower().endswith("csc.dll"):           # dotnet …/Roslyn/bincore/csc.dll: the compiler itself
        return "build"
    if verb.endswith(".dll"):
        return "run"
    return None


def is_csharp_project(folder: Path) -> bool:
    folder = Path(folder)
    for f in {folder, find_root(folder)}:
        for pattern in ("*.csproj", "*.sln", "*.slnx", "*/*.csproj", "src/*/*.csproj", "*.cs", "src/*.cs"):
            if next(f.glob(pattern), None) is not None:       # loose .cs files: a program built with csc
                return True
    return False


def looks_like_output(output: str) -> bool:
    text = clean(output)
    return bool(CS_FILE.search(text) and re.search(r"\b(?:error|warning) CS\d{4}", text)) or \
        "Unhandled exception. System." in text or bool(re.search(r"\berror (?:NU|NETSDK|MSB)\d{4}", text)) or \
        bool(re.search(r"Unhandled Exception:\s*\n?\s*System\.", text)) or \
        bool(TEST_SUMMARY.search(text) and "Stack Trace:" in text)


def find_root(cwd: Path) -> Path:
    cwd = Path(cwd)
    for folder in [cwd, *cwd.parents]:
        if (folder / ".git").exists() or (folder / ".ash").is_dir():
            return folder
    top = None
    for folder in [cwd, *cwd.parents]:
        if any(next(folder.glob(p), None) is not None for p in ("*.sln", "*.slnx")):
            top = folder
    if top is None:
        for folder in [cwd, *cwd.parents]:
            if next(folder.glob("*.csproj"), None) is not None:
                top = folder
    return top or cwd


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

def _kind(code: str) -> Tuple[str, str]:
    """(kind, tool) for a diagnostic code."""
    up = code.upper()
    if up.startswith("CS"):
        return "compile", "csc"
    if up.startswith(("MSB",)):
        return "build", "msbuild"
    if up.startswith("NU"):
        return "build", "nuget"
    if up.startswith("NETSDK"):
        return "build", "dotnet"
    return "lint", "analyzer"      # CA…, IDE…, xUnit1…, and third-party analyzers


def parse_msbuild(lines: List[str]) -> List[Diagnostic]:
    out: List[Diagnostic] = []
    seen = set()
    for raw in lines:
        line = raw.rstrip()
        m = FILE_DIAG.match(line)
        origin = ""
        if m:
            file, ln, col = m.group("file").strip(), int(m.group("line")), int(m.group("col") or 0)
        else:
            m = OTHER_DIAG.match(line)
            if not m or m.group("origin").lower().startswith(("warning", "error", "info")):
                continue
            origin = m.group("origin").strip()
            file, ln, col = ("" if origin.upper() in ("MSBUILD", "CSC", "EXEC", "VBCSCOMPILER") else origin), 0, 0
        code, sev, msg = m.group("code"), m.group("sev"), m.group("msg").strip()
        msg = re.sub(r"`([^`']*)'", r"'\1'", msg)          # Mono's mcs quotes `like this'
        if origin.startswith("Compilation "):              # mcs: "Compilation failed: 2 error(s)"
            continue
        url = ""
        link = re.search(r"\s*\((https?://[^)\s]+)\)\s*$", msg)
        if link:
            url, msg = link.group(1), msg[:link.start()].rstrip()
        key = (file, ln, col, code, msg)
        if key in seen:                       # MSBuild repeats every diagnostic in its summary
            continue
        seen.add(key)
        kind, tool = _kind(code)
        d = Diagnostic(kind=kind, severity="warning" if sev == "info" else sev, message=msg, file=file, line=ln,
                       col=col, flag=code.upper(), tool=tool)
        d.extra.update(lang="csharp", project=m.group("proj") or "", url=url, origin=origin)
        out.append(d)
    return out


def _project_frame(frames: List[Tuple[str, str, int]], root: Optional[Path]) -> int:
    for i, (_, file, _) in enumerate(frames):
        if file and _in_project(file, root):
            return i
    return -1


def _in_project(file: str, root: Optional[Path]) -> bool:
    if not file:
        return False
    norm = file.replace("\\", "/")
    if "/obj/" in norm or "/.nuget/" in norm or norm.startswith("/_/"):
        return False
    if root is None:
        return True
    try:
        return os.path.normcase(str(Path(file).resolve())).startswith(os.path.normcase(str(Path(root).resolve())))
    except OSError:
        return False


def _frames(lines: List[str], j: int) -> Tuple[List[Tuple[str, str, int]], int]:
    frames: List[Tuple[str, str, int]] = []
    while j < len(lines):
        fm = FRAME.match(lines[j])
        if not fm:
            break
        file = (fm.group("file") or "").strip()
        if file.startswith("<"):                            # Mono without symbols: "in <3f1b…>:0"
            file = ""
        frames.append((fm.group("method").strip(), file, int(fm.group("line") or 0) if file else 0))
        j += 1
    return frames, j


def _method_short(method: str) -> str:
    """Shop.Cart.Total() -> Cart.Total;  Program.<Main>$(String[] args) -> top-level code."""
    name = re.sub(r"\s*\(.*$", "", method).strip()
    if "<Main>$" in name or name.endswith("<Main>"):
        return "the top-level code in Program.cs"
    m = re.match(r"(?:.*\.)?(?P<cls>[\w`]+)\.<(?P<m>\w+)>d__\d+\.MoveNext", name)   # async state machines
    if m:
        return f"{m.group('cls')}.{m.group('m')}"
    parts = name.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else name


def _runtime(exc_type: str, msg: str, frames: List[Tuple[str, str, int]], root: Optional[Path],
             tool: str = "dotnet") -> Diagnostic:
    short = exc_type.rsplit(".", 1)[-1]
    d = Diagnostic(kind="runtime", severity="error", message=f"{exc_type}: {msg}".strip(), flag=short, tool=tool)
    d.extra.update(lang="csharp", exception=short, exception_type=exc_type, what=msg)
    k = _project_frame(frames, root)
    if k >= 0:
        method, file, ln = frames[k]
        d.file, d.line = file, ln
        d.extra["function"] = _method_short(method)
        for method2, file2, ln2 in frames[k + 1:]:
            if file2 and _in_project(file2, root) and len(d.notes) < 3:
                d.notes.append(Note(f"called from {_method_short(method2)}", file2, ln2))
    elif frames:
        d.extra["function"] = _method_short(frames[0][0])
        user = next((f for f in frames if not f[0].startswith(("System.", "Microsoft.", "Interop."))), None)
        if user:
            d.extra["function"] = _method_short(user[0])
            d.extra["method_full"] = user[0]
    if frames:
        d.extra["thrown_in"] = _method_short(frames[0][0])
    return d


def parse_exceptions(lines: List[str], root: Optional[Path]) -> List[Diagnostic]:
    out: List[Diagnostic] = []
    seen = set()
    lines = list(lines)
    for k in range(len(lines) - 1):
        if MONO_HEAD.match(lines[k]) and lines[k + 1].strip():
            lines[k], lines[k + 1] = "Unhandled exception. " + lines[k + 1].strip(), ""
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("[ERROR] FATAL UNHANDLED EXCEPTION:"):
            line = "Unhandled exception. " + line.split(":", 1)[1].strip()
            lines[i] = line
        m = EXC_HEAD.match(line)
        if m:
            exc_type, msg = m.group("type"), m.group("msg").strip()
            j = i + 1
            inner: List[Tuple[str, str]] = []
            while j < len(lines) and not FRAME.match(lines[j]):
                im = INNER.match(lines[j])
                if im:
                    inner.append((im.group("type"), im.group("msg").strip()))
                elif lines[j].strip() and not lines[j].lstrip().startswith(("File name:", "---")):
                    msg = (msg + " " + lines[j].strip()).strip() if len(msg) < 300 else msg
                j += 1
                if j - i > 12:
                    break
            frames, j = _frames(lines, j)
            # an inner exception's frames follow "--- End of inner exception stack trace ---"
            if j < len(lines) and "End of inner exception" in lines[j]:
                more, j = _frames(lines, j + 1)
                frames = frames + more
            if (exc_type, msg) in seen:        # Mono prints the same exception twice
                i = max(j, i + 1)
                continue
            seen.add((exc_type, msg))
            d = _runtime(exc_type, msg, frames, root)
            if inner:
                d.extra["inner"] = inner
                for t, im in inner[:2]:
                    d.notes.append(Note(f"caused by {t}: {im}"))
                if exc_type.endswith(("AggregateException", "TargetInvocationException", "TypeInitializationException")):
                    d.flag = inner[-1][0].rsplit(".", 1)[-1]
                    d.extra["exception"] = d.flag
                    d.extra["what"] = inner[-1][1]
            out.append(d)
            i = max(j, i + 1)
            continue
        if line.strip() == "Stack overflow.":
            j = i + 1
            repeat = 0
            frames: List[Tuple[str, str, int]] = []
            while j < len(lines) and j - i < 40:
                rm = re.match(r"^\s*Repeat (\d+) times:", lines[j])
                if rm:
                    repeat = int(rm.group(1))
                fm = FRAME.match(lines[j])
                if fm:
                    frames.append((fm.group("method").strip(), (fm.group("file") or "").strip(),
                                   int(fm.group("line") or 0)))
                j += 1
            d = _runtime("System.StackOverflowException", f"{repeat:,} nested calls" if repeat else
                         "until the call stack ran out", frames, root)
            d.flag = d.extra["exception"] = "StackOverflow"
            d.extra["repeat"] = repeat
            out.append(d)
            i = j
            continue
        i += 1
    return out


def _expected_actual(text: str) -> Tuple[str, str]:
    for pat in (r"Expected:\s*(?P<e>.+?)\s*\n\s*Actual:\s*(?P<a>.+)",          # xUnit
                r"Expected:\s*(?P<e>.+?)\s*\n\s*But was:\s*(?P<a>.+)",         # NUnit
                r"Expected:<(?P<e>.*?)>\.\s*Actual:<(?P<a>.*?)>"):              # MSTest
        m = re.search(pat, text)
        if m:
            return m.group("e").strip(), m.group("a").strip()
    return "", ""


def parse_tests(lines: List[str], root: Optional[Path]) -> List[Diagnostic]:
    out: List[Diagnostic] = []
    i = 0
    while i < len(lines):
        m = TEST_FAILED.match(lines[i])
        if not m or "Error Message:" not in "".join(lines[i + 1:i + 3]):
            i += 1
            continue
        name = m.group("name").strip()
        j = i + 1
        while j < len(lines) and "Error Message:" not in lines[j]:
            j += 1
        j += 1
        message: List[str] = []
        while j < len(lines) and "Stack Trace:" not in lines[j] and not TEST_FAILED.match(lines[j]):
            message.append(lines[j].strip())
            j += 1
        frames: List[Tuple[str, str, int]] = []
        if j < len(lines) and "Stack Trace:" in lines[j]:
            frames, j = _frames(lines, j + 1)
        text = "\n".join(l for l in message if l)
        expected, actual = _expected_actual(text)
        exc = re.match(r"^(?P<type>(?:[A-Za-z_]\w*\.)+[A-Za-z_]\w*Exception)\s*:\s*(?P<msg>.*)", text)
        first = text.split("\n")[0] if text else "the test failed"
        d = _runtime(exc.group("type") if exc else "TestFailure", exc.group("msg") if exc else first,
                     frames, root, tool="test")
        short_name = name.split("(")[0].rsplit(".", 1)[-1]
        d.message = f"test {name} failed: " + (f"expected {expected}, got {actual}" if expected else first)
        d.flag = "TestException" if exc else "TestAssert"
        d.extra.update(test=name, test_short=short_name.replace("_", " "), expected=expected, actual=actual,
                       assertion=first, exception=exc.group("type").rsplit(".", 1)[-1] if exc else "")
        out.append(d)
        i = max(j, i + 1)
    return out


def parse_all(output: str, exit_code: int, phase: str, root: Optional[Path] = None) -> List[Diagnostic]:
    lines = clean(output).split("\n")
    diags = parse_msbuild(lines)
    if phase in ("run", "build+run") or exit_code not in (0, 1) or "Unhandled exception" in output or \
            "Stack overflow." in output or "Error Message:" in output:
        diags += parse_tests(lines, root)
        diags += parse_exceptions(lines, root)
    if not diags and exit_code not in (0,) and phase in ("run", "build+run"):
        reason = exit_reason(exit_code)
        if reason:
            d = Diagnostic(kind="runtime", severity="error", message=f"the program stopped: {reason}",
                           flag="ExitCode", tool="dotnet")
            d.extra.update(lang="csharp", exception="", what=reason)
            diags.append(d)
    return diags


def exit_reason(code: int) -> str:
    if code in (134, -6):
        return "it was aborted (an unhandled exception or a failed Environment.FailFast)"
    if code in (-532462766, 3762504530):     # 0xE0434352 on Windows: an unhandled .NET exception
        return "an unhandled .NET exception (0xE0434352)"
    if code in (-1073741571, 3221225725):    # 0xC00000FD
        return "a stack overflow (0xC00000FD)"
    if code in (139, -11, -1073741819, 3221225477):
        return "a memory access violation (in native code)"
    return ""


# --------------------------------------------------------------------------
# checking fixes: a scratch copy of the project, built with the same command
# --------------------------------------------------------------------------

class Scratch:
    """A copy of the project in a temporary folder: restored once, then rebuilt for each fix."""

    MAX_BYTES = 300 * 1024 * 1024
    BUILD_TIMEOUT = 240

    def __init__(self, root: Path, cwd: Path, command: str):
        self.root = Path(root).resolve()
        self.cwd = Path(cwd).resolve()
        self.command = command
        self.dir: Optional[Path] = None
        self.ready: Optional[bool] = None
        self.problem = ""
        self.baseline: List[Diagnostic] = []
        self.builds = 0

    @property
    def compiler(self) -> str:
        """csc when the command compiles with csc/mcs (or dotnet …csc.dll); dotnet otherwise."""
        return "csc" if csc_step(self.command) else "dotnet"

    # what to build: the same project or solution the command named
    def build_argv(self, restore: bool) -> List[str]:
        try:
            words = shlex.split(self.command, posix=sys.platform != "win32")
        except ValueError:
            words = self.command.split()
        words = words[words.index("dotnet"):] if "dotnet" in words else words
        target: List[str] = []
        keep: List[str] = []
        i = 2
        while i < len(words):
            w = words[i]
            if w == "--":
                break
            if w in ("--project", "-p") and i + 1 < len(words) and not words[i + 1].startswith("-"):
                target = [words[i + 1]]
                i += 2
                continue
            if w in ("-c", "--configuration", "-f", "--framework", "-r", "--runtime") and i + 1 < len(words):
                keep += [w, words[i + 1]]
                i += 2
                continue
            if w.startswith(("-p:", "/p:", "-property:")):
                keep.append(w)
            elif not w.startswith("-") and not target and (w.endswith((".csproj", ".sln", ".slnx", ".fsproj"))
                                                           or (self.cwd / w).is_dir()):
                target = [w]
            i += 1
        argv = ["dotnet", "build", *target, *keep, "-nologo", "-v", "q", "-clp:NoSummary"]
        if not restore:
            argv.append("--no-restore")
        return argv

    def _copy(self) -> bool:
        total = 0
        self.dir = Path(tempfile.mkdtemp(prefix="ashcheck-cs-"))
        for folder, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d not in SKIP_COPY]
            rel = Path(folder).relative_to(self.root)
            (self.dir / rel).mkdir(parents=True, exist_ok=True)
            for name in files:
                src = Path(folder) / name
                try:
                    size = src.stat().st_size
                except OSError:
                    continue
                if size > 20 * 1024 * 1024:
                    continue
                total += size
                if total > self.MAX_BYTES:
                    self.problem = "the project is too big to copy"
                    return False
                try:
                    shutil.copy2(src, self.dir / rel / name)
                except OSError:
                    continue
        return True

    def _run(self, argv) -> Tuple[int, str]:
        assert self.dir is not None
        try:
            workdir = self.dir / self.cwd.relative_to(self.root)
        except ValueError:
            workdir = self.dir
        env = dict(os.environ, DOTNET_CLI_UI_LANGUAGE="en", MSBUILDTERMINALLOGGER="off", DOTNET_NOLOGO="1",
                   DOTNET_CLI_TELEMETRY_OPTOUT="1")
        proc = subprocess.run(argv, cwd=str(workdir), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, timeout=self.BUILD_TIMEOUT, env=env,
                              shell=isinstance(argv, str))
        self.builds += 1
        return proc.returncode, proc.stdout.decode("utf-8", "replace")

    def _build(self, restore: bool):
        if self.compiler == "csc":
            from .tools import with_csc
            return with_csc(csc_step(self.command) or self.command)   # a string: run by the shell, as typed
        return self.build_argv(restore)

    def prepare(self) -> bool:
        if self.ready is not None:
            return self.ready
        self.ready = False
        if self.compiler == "dotnet" and not shutil.which("dotnet"):
            self.problem = "dotnet is not on PATH"
            return False
        try:
            if not self._copy():
                return False
            code, out = self._run(self._build(restore=True))
        except (OSError, subprocess.TimeoutExpired) as error:
            self.problem = f"the scratch build did not run ({type(error).__name__})"
            return False
        diags = parse_msbuild(clean(out).split("\n"))
        for d in diags:                        # the copy's paths, back to the project's
            d.file = self._unmirror(d.file)
        if any(d.kind == "build" and d.severity == "error" for d in diags):
            self.problem = "the project does not restore or load (" + next(
                d.flag for d in diags if d.kind == "build" and d.severity == "error") + ")"
            return False
        self.baseline = diags
        self.ready = True
        return True

    def _unmirror(self, name: str) -> str:
        if not name or self.dir is None:
            return name
        try:
            return str(self.root / Path(name).resolve().relative_to(self.dir.resolve()))
        except (ValueError, OSError):
            return name

    def _mirror(self, path: Path) -> Optional[Path]:
        try:
            return self.dir / Path(path).resolve().relative_to(self.root)   # type: ignore[operator]
        except (ValueError, TypeError):
            return None

    def check(self, patched: Dict[Path, str], target: Optional[Diagnostic] = None,
              edited: Optional[Dict[str, set]] = None) -> Tuple[Optional[bool], str]:
        """(verified, note) for the patched files. edited: file name -> the lines the fix changed."""
        if not self.prepare():
            return None, f"not checked ({self.problem})"
        originals: Dict[Path, Optional[str]] = {}
        try:
            for path, text in patched.items():
                mirror = self._mirror(path)
                if mirror is None:
                    return None, "not checked (a file outside the project)"
                originals[mirror] = mirror.read_text("utf-8", "replace") if mirror.exists() else None
                mirror.write_text(text, encoding="utf-8")
            try:
                code, out = self._run(self._build(restore=False))
            except (OSError, subprocess.TimeoutExpired) as error:
                return None, f"not checked ({type(error).__name__})"
        finally:
            for mirror, text in originals.items():
                if text is None:
                    try:
                        mirror.unlink()
                    except OSError:
                        pass
                else:
                    mirror.write_text(text, encoding="utf-8")
        diags = [d for d in parse_msbuild(clean(out).split("\n")) if d.severity == "error"]
        for d in diags:
            d.file = self._unmirror(d.file)
        if code == 0 and not diags:
            return True, "builds"
        names = {Path(p).name for p in patched}
        before = {(Path(d.file).name, d.flag, d.message) for d in self.baseline if d.severity == "error"}
        new = [d for d in diags if Path(d.file).name in names and (Path(d.file).name, d.flag, d.message) not in before]
        # A syntax error hides the rest of the file from the compiler: once it is fixed, the errors it hid
        # appear. Those are not the fix's fault; an error on a line the fix changed is.
        near = [d for d in new if d.line in (edited or {}).get(Path(d.file).name, ())]
        if target is not None and not near:
            still = [d for d in diags if d.flag == target.flag and Path(d.file).name == Path(target.file).name
                     and abs(d.line - target.line) <= 1]
            if not still:
                more = len({(d.file, d.line, d.flag) for d in new})
                return True, "fixes this error" + (f" (the compiler now sees {more} more)" if more else
                                                    " (others remain)" if diags else "")
        return False, "did not build"

    def close(self) -> None:
        if self.dir is not None:
            shutil.rmtree(self.dir, ignore_errors=True)
            self.dir = None


def scratch_for(ctx) -> Scratch:
    s = getattr(ctx, "_dotnet_scratch", None)
    if s is None:
        s = Scratch(ctx.root, ctx.cwd, ctx.command or "dotnet build")
        ctx._dotnet_scratch = s
    return s


def close_scratch(ctx) -> None:
    s = getattr(ctx, "_dotnet_scratch", None)
    if s is not None:
        s.close()
        ctx._dotnet_scratch = None


def verify(fix: Fix, ctx, diag: Optional[Diagnostic] = None) -> Fix:
    from .fixes import patched_files
    if any(Path(e.file).suffix in (".csproj", ".sln", ".props", ".targets") for e in fix.edits):
        fix.verified, fix.verify_note = None, "rebuild to check"
        return fix
    patched = patched_files(fix, ctx)
    if patched is None:
        fix.verified, fix.verify_note = False, "does not apply to the current file"
        return fix
    budget = getattr(ctx, "_dotnet_budget", 4)
    if budget <= 0:
        fix.verified, fix.verify_note = None, "not checked (rebuild to check)"
        return fix
    ctx._dotnet_budget = budget - 1
    edited: Dict[str, set] = {}
    for e in fix.edits:
        path = ctx.resolve(e.file)
        text = ctx.text(path) if path is not None else None
        line = e.line or ((text or "").count("\n", 0, max(0, (text or "").find(e.old))) + 1 if e.old else 0)
        edited.setdefault(Path(e.file).name, set()).update(range(line, line + max(1, e.new.count("\n") + 1)))
    fix.verified, fix.verify_note = scratch_for(ctx).check(patched, diag, edited)
    return fix


# --------------------------------------------------------------------------
# the report
# --------------------------------------------------------------------------

MAX_WARNINGS = 12


def group(diags: List[Diagnostic]) -> List[Diagnostic]:
    """Errors that follow from an earlier one fold into it (e.g. CS0029 after CS4032 in one method)."""
    out: List[Diagnostic] = []
    roots: List[Diagnostic] = []
    for d in diags:
        if d.severity == "error" and d.kind == "compile":
            host = next((r for r in roots if r.file == d.file and _follows(d, r)), None)
            if host is not None:
                d.extra["follower"] = True
                host.followers.append(d)
                continue
            roots.append(d)
        out.append(d)
    return out


def _follows(d: Diagnostic, root: Diagnostic) -> bool:
    if root.flag in ("CS4032", "CS4033") and d.flag == "CS0029" and 0 < d.line - root.line <= 30 and "Task" in d.message:
        return True
    if root.flag in ("CS1002", "CS1513", "CS1514", "CS1026", "CS1003", "CS1525", "CS1022", "CS1519") and \
            d.line >= root.line and d.line - root.line <= 3:
        return True
    name = re.search(r"'([A-Za-z_]\w*)'", root.message)
    if root.flag in ("CS0246", "CS0103") and name and d.flag in ("CS0246", "CS0103", "CS1061") and \
            re.search(rf"'{re.escape(name.group(1))}'", d.message) and d.line == root.line:
        return True
    return False


def analyze(command: str, output: str, exit_code: int, cwd: Path, root: Optional[Path] = None,
            phase: str = "build", fix: bool = True, verify_fixes: bool = True) -> Report:
    from . import catalog
    from .cs_fixes import prepare, propose
    from .fixes import Context
    from .gcc import display_path
    cwd = Path(cwd)
    root = Path(root) if root else find_root(cwd)
    report = Report(command=command, exit_code=exit_code, language="csharp", phase=phase, cwd=str(cwd))
    diags = parse_all(output, exit_code, phase, root)
    if phase == "build+run":
        failed_build = any(d.kind in ("compile", "build") and d.severity == "error" for d in diags)
        report.phase = "build" if failed_build or not any(d.kind == "runtime" for d in diags) else "run"
        if any(d.tool == "test" for d in diags):
            report.phase = "test"
    ctx = Context(root, cwd, command)
    kept: List[Diagnostic] = []
    analyzer: List[Diagnostic] = []
    hidden = 0
    for d in diags:
        if d.kind == "lint" and d.severity == "warning":
            analyzer.append(d)                 # the review turns these into ranked suggestions
            continue
        path = ctx.resolve(d.file) if d.file else None
        if d.file and path is not None:
            d.file = display_path(str(path), root)
            d.extra["path"] = path
            rows = ctx.lines(path)
            if 0 < d.line <= len(rows):
                d.extra["source_text"] = rows[d.line - 1]
        if d.severity == "warning" and sum(1 for k in kept if k.severity == "warning") >= MAX_WARNINGS:
            hidden += 1
            continue
        if d.kind == "runtime":
            d.extra["program"] = command
        for note in d.notes:
            if note.file:
                note.file = display_path(note.file, root)
        prepare(d, ctx)
        catalog.match(d)
        kept.append(d)
    kept = group(kept)
    if fix:
        ctx._dotnet_budget = 4 if verify_fixes else 0
        for d in kept:
            if d.severity in ("error", "warning") and not d.extra.get("follower"):
                propose(d, ctx, check=verify_fixes)
        close_scratch(ctx)
    report.diagnostics = kept
    report.analyzer = analyzer
    if hidden:
        report.notes.append(f"{hidden} more compiler warning{'s' if hidden != 1 else ''} not shown "
                            "(dotnet build lists them all)")
    return report
