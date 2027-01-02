"""From a finished command to a report: which language, what went wrong, what to change.

Language packs decide whether a command belongs to them (from the command and its output):
C++ (GCC, CMake, make/ninja, running the program) and C# (dotnet build/run/test, MSBuild, csc,
running the program; ashcode/check/dotnet.py).
"""

from __future__ import annotations

import os
import re
import shlex
import sys
from pathlib import Path
from typing import List, Optional, Tuple

from . import catalog, dotnet
from .fixes import Context, prepare, propose
from .gcc import DIAG, SAN, TERMINATE, display_path, exit_reason, is_project_file, parse_all
from .model import Diagnostic, Report

BUILD_TOOLS = {"cmake", "make", "gmake", "mingw32-make", "ninja", "msbuild", "ctest"}
CS_BUILD = {"csc", "mcs", "gmcs", "dmcs", "dotnet-format"}
CPP_COMPILERS = re.compile(r"^(?:x86_64-w64-mingw32-)?(?:g\+\+|c\+\+|gcc|cc|clang\+\+|clang)(?:-\d+)?$")
CPP_FILE = re.compile(r"\.(?:cpp|cc|cxx|c\+\+|c|hpp|hh|hxx|h)\b")


def _words(command: str) -> List[str]:
    try:
        return shlex.split(command, posix=sys.platform != "win32")
    except ValueError:
        return command.split()


def _exe(word: str) -> str:
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def detect(command: str, output: str, cwd: Optional[Path] = None) -> Tuple[str, str]:
    """(language, phase). language is "cpp" or ""; phase is configure | build | run | build+run | ""."""
    parts = [p.strip() for p in re.split(r"&&|;|\|\|", command) if p.strip()]
    phases: List[str] = []
    lang = ""
    for part in parts:
        words = _words(part)
        if not words:
            continue
        exe = _exe(words[0])
        if exe == "dotnet":
            cs_phase = dotnet.dotnet_phase(words)
            if cs_phase:
                lang = "csharp"
                phases += ["build", "run"] if cs_phase == "build+run" else [cs_phase]
            continue
        if exe in CS_BUILD:
            lang = "csharp"
            phases.append("build")
            continue
        if exe == "mono" and len(words) > 1:                # a program built with mcs/csc, run on Mono
            lang = "csharp"
            phases.append("run")
            continue
        if exe == "msbuild" and dotnet.CS_FILE.search(output):
            lang = "csharp"
            phases.append("build")
            continue
        if exe == "cmake":
            lang = "cpp"
            phases.append("build" if "--build" in words else "configure")
        elif exe in BUILD_TOOLS:
            phases.append("build")
            if exe in ("make", "gmake", "mingw32-make", "ninja") and (CPP_FILE.search(output) or
                                                                     "CXX object" in output):
                lang = "cpp"
        elif CPP_COMPILERS.match(exe):
            lang = "cpp"
            phases.append("build")
        elif words[0].startswith((".", "/")) or re.match(r"^[A-Za-z]:[\\/]", words[0]) or exe.endswith(".out") \
                or words[0].lower().endswith(".exe") or "/" in words[0] or "\\" in words[0]:
            phases.append("run")
        elif exe in ("valgrind", "drmemory", "gdb"):
            phases.append("run")
    if not lang and dotnet.looks_like_output(output):
        lang = "csharp"
    elif not lang and "run" in phases and cwd is not None and not _cpp_project(cwd) and \
            dotnet.is_csharp_project(cwd):
        lang = "csharp"
    if not lang:
        lines = output.splitlines()
        if any(DIAG.match(l) and CPP_FILE.search(l.split(":")[0] + ".") for l in lines[:4000]) or \
                any(SAN.match(l) or TERMINATE.match(l) for l in lines) or "undefined reference to" in output:
            lang = "cpp"
        elif "run" in phases and cwd is not None and _cpp_project(cwd):
            lang = "cpp"
    if not phases:
        return lang, ""
    if "build" in phases and "run" in phases:
        return lang, "build+run"
    if "configure" in phases and "build" in phases:
        return lang, "build"
    return lang, phases[-1]


def _has_cpp(folder: Path) -> bool:
    if (folder / "CMakeLists.txt").exists():
        return True
    return any(next(folder.glob(p), None) is not None
               for p in ("*.cpp", "*.cc", "*.cxx", "src/*.cpp", "src/*.cc", "*/*.cpp"))


def _cpp_project(cwd: Path) -> bool:
    """A folder (or its project root) that holds C/C++ sources or a CMakeLists.txt."""
    return any(_has_cpp(folder) for folder in {cwd, find_root(cwd)})


def project_language(root: Path) -> str:
    """cpp or csharp, for a review with no command to go by."""
    if _cpp_project(root):
        return "cpp"
    return "csharp" if dotnet.is_csharp_project(root) else "cpp"


def find_root(cwd: Path) -> Path:
    if not _has_cpp(cwd) and any(next(cwd.glob(p), None) is not None for p in dotnet.PROJECT_GLOBS):
        return dotnet.find_root(cwd)
    for folder in [cwd, *cwd.parents]:
        if (folder / ".git").exists() or (folder / ".ash").is_dir():
            return folder
    top = None
    for folder in [cwd, *cwd.parents]:
        if (folder / "CMakeLists.txt").is_file():
            top = folder
    return top or cwd


def _is_follower(d: Diagnostic, root: Diagnostic) -> bool:
    if d.where[0] != root.where[0] or d.kind != "compile" or root.kind != "compile":
        return False
    if d.context[:1] != root.context[:1] and d.context and root.context:
        return False
    if d.line == root.line:
        return True
    if root.extra.get("syntax") and d.line >= root.line and d.line - root.line <= 30:
        return True
    first = re.match(r"'([A-Za-z_]\w*)'", d.message)     # the unknown name, not GCC's suggestion
    root_line = root.extra.get("source_text", "")
    return bool(first) and bool(re.search(rf"\b{re.escape(first.group(1))}\b", root_line))


def group(diags: List[Diagnostic]) -> List[Diagnostic]:
    """Errors that follow from an earlier one are folded into it."""
    out: List[Diagnostic] = []
    roots: List[Diagnostic] = []
    for d in diags:
        if d.severity == "error" and d.kind == "compile":
            host = next((r for r in reversed(roots) if _is_follower(d, r)), None)
            if host is not None:
                d.extra["follower"] = True
                host.followers.append(d)
                continue
            roots.append(d)
        out.append(d)
    return out


def analyze(command: str, output: str, exit_code: int, cwd: Path, root: Optional[Path] = None,
            fix: bool = True, verify: bool = True) -> Report:
    cwd = Path(cwd)
    lang, phase = detect(command, output, cwd)
    if lang == "csharp":
        return dotnet.analyze(command, output, exit_code, cwd, root or dotnet.find_root(cwd), phase or "build",
                              fix=fix, verify_fixes=verify)
    root = Path(root) if root else find_root(cwd)
    report = Report(command=command, exit_code=exit_code, language=lang, phase=phase, cwd=str(cwd))
    if not lang:
        return report
    run_phase = "run" if phase == "run" else ("build+run" if phase == "build+run" else phase)
    diags = parse_all(output, exit_code, "run" if run_phase in ("run", "build+run") else phase, root)
    if phase == "build+run":
        report.phase = "build" if any(d.kind in ("compile", "link", "build") and d.severity == "error"
                                      for d in diags) else "run"
        if report.phase == "build":
            diags = [d for d in diags if d.kind != "runtime" or d.tool != "runtime"]
    if report.phase in ("build", "configure") and any(d.kind == "link" for d in diags):
        report.phase = "build"
    ctx = Context(root, cwd, command)
    kept: List[Diagnostic] = []
    seen = set()
    for d in diags:
        # a library's warning is not yours; a library's error is shown at your line when there is one
        if d.severity == "warning" and not is_project_file(d.where[0], root) and not d.user_frame:
            continue
        key = (d.where, d.message)
        if key in seen:
            continue
        seen.add(key)
        path = ctx.resolve(d.where[0]) if d.where[0] else None
        if path is not None:
            shown = display_path(str(path), root)
            if d.user_frame:
                d.user_frame = (shown, d.user_frame[1], d.user_frame[2])
            else:
                d.file = shown
            rows = ctx.lines(path)
            if 0 < d.where[1] <= len(rows):
                d.extra["source_text"] = rows[d.where[1] - 1]
        if d.kind == "runtime":
            d.extra["program"] = command.split("&&")[-1].strip()
            reason = exit_reason(exit_code)
            if reason:
                d.extra["signal_text"] = reason[0]
        prepare(d, ctx)
        catalog.match(d)
        kept.append(d)
    kept = group(kept)
    if fix:
        for d in kept:
            if d.severity in ("error", "warning") and not d.extra.get("follower"):
                propose(d, ctx, check=verify)
                if d.kind == "link":
                    found = d.fix
                    catalog.match(d)       # the search filled in where the symbol is declared/defined
                    d.fix = found
    report.diagnostics = kept
    if lang == "cpp" and phase in ("build", "build+run") and not ctx.compile_db() and \
            (root / "CMakeLists.txt").exists():
        report.notes.append("add set(CMAKE_EXPORT_COMPILE_COMMANDS ON) to CMakeLists.txt: Ash-Check then "
                            "verifies every fix and can run clang-tidy on your code")
    return report
