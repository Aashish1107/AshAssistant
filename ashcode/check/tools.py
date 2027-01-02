"""External checkers: find them, offer to install them (asking first), run them, map their findings to rules.

clang-tidy and cppcheck read the code; valgrind (Linux) and Dr. Memory (Windows) watch it run.
Installs go through MSYS2's pacman when GCC comes from MSYS2, else winget, apt or brew.
"""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .gcc import parse_compiler
from .model import Diagnostic, Suggestion

IS_WINDOWS = sys.platform == "win32"

TOOLS: Dict[str, Dict[str, str]] = {
    "clang-tidy": {"msys": "clang-tools-extra", "apt": "clang-tidy", "brew": "llvm", "winget": "LLVM.LLVM",
                   "purpose": "checks the Core Guidelines, leaks, overhead and common bugs"},
    "clang-format": {"msys": "clang-tools-extra", "apt": "clang-format", "brew": "clang-format",
                     "winget": "LLVM.LLVM", "purpose": "formats changed lines when the project has a .clang-format"},
    "cppcheck": {"msys": "cppcheck", "apt": "cppcheck", "brew": "cppcheck", "winget_search": "cppcheck",
                 "purpose": "finds leaks, bugs, duplicate branches and slow code"},
    "valgrind": {"apt": "valgrind", "only": "linux", "purpose": "finds leaks and bad memory use while the program runs"},
    "drmemory": {"winget_search": "Dr. Memory", "only": "win32",
                 "purpose": "finds leaks and bad memory use while the program runs (Windows)"},
}
WINDOWS_DIRS = [r"C:\Program Files\LLVM\bin", r"C:\Program Files\Cppcheck", r"C:\Program Files (x86)\Cppcheck",
                r"C:\Program Files (x86)\Dr. Memory\bin64", r"C:\Program Files\Dr. Memory\bin64",
                r"C:\msys64\ucrt64\bin", r"C:\msys64\mingw64\bin", r"C:\msys64\clang64\bin"]

TIDY_CHECKS = ",".join([
    "-*", "bugprone-use-after-move", "bugprone-dangling-handle", "bugprone-infinite-loop",
    "bugprone-integer-division", "bugprone-suspicious-*", "bugprone-unhandled-self-assignment",
    "bugprone-sizeof-expression", "bugprone-string-constructor", "bugprone-incorrect-roundings",
    "bugprone-branch-clone", "cppcoreguidelines-owning-memory", "cppcoreguidelines-no-malloc",
    "cppcoreguidelines-virtual-class-destructor", "cppcoreguidelines-special-member-functions",
    "cppcoreguidelines-init-variables", "cppcoreguidelines-pro-type-member-init", "cppcoreguidelines-slicing",
    "cppcoreguidelines-prefer-member-initializer", "performance-*", "modernize-use-nullptr",
    "modernize-use-override", "modernize-make-unique", "modernize-make-shared",
    "clang-analyzer-cplusplus.NewDeleteLeaks", "clang-analyzer-cplusplus.NewDelete", "clang-analyzer-unix.Malloc",
    "clang-analyzer-core.NullDereference", "readability-redundant-string-cstr", "misc-redundant-expression",
])

TIDY_RULES = [("cppcoreguidelines-owning-memory", "leaks"), ("cppcoreguidelines-no-malloc", "leaks"),
              ("cppcoreguidelines-virtual-class-destructor", "leaks"), ("clang-analyzer-cplusplus.NewDelete", "leaks"),
              ("clang-analyzer-unix.Malloc", "leaks"), ("performance-", "overhead"),
              ("readability-redundant-string-cstr", "overhead"), ("bugprone-branch-clone", "duplicates"),
              ("misc-redundant-expression", "duplicates"), ("bugprone-", "correct"), ("clang-analyzer-", "correct"),
              ("cppcoreguidelines-", "guidelines"), ("modernize-", "guidelines")]

CPPCHECK_RULES = {
    "leaks": {"memleak", "resourceLeak", "memleakOnRealloc", "leakReturnValNotUsed", "leakNoVarFunctionCall",
              "mismatchAllocDealloc", "deallocDealloc", "doubleFree", "virtualDestructor", "unsafeClassCanLeak",
              "leakUnsafeArgAlloc", "publicAllocationError"},
    "overhead": {"passedByValue", "postfixOperator", "stlcstr", "stlcstrParam", "stlcstrReturn", "redundantCopy",
                 "redundantCopyLocalConst", "returnStdMoveLocal", "iterateByValue", "stlIfStrFind", "stlSize",
                 "uselessCallsSubstr", "uselessCallsCompare", "useInitializationList", "stlFindInsert"},
    "duplicates": {"duplicateBranch", "duplicateExpression", "duplicateCondition", "duplicateAssignExpression",
                   "duplicateExpressionTernary", "identicalConditionAfterEarlyExit", "identicalInnerCondition",
                   "duplicateConditionalAssign", "duplicateValueTernary"},
    "correct": {"uninitvar", "nullPointer", "arrayIndexOutOfBounds", "missingReturn", "zerodiv", "invalidContainer",
                "danglingLifetime", "returnDanglingLifetime", "containerOutOfBounds", "knownConditionTrueFalse",
                "uninitdata", "negativeIndex", "bufferAccessOutOfBounds", "danglingTemporaryLifetime",
                "accessMoved", "useClosedFile", "integerOverflow", "shiftTooManyBits"},
    "guidelines": {"cstyleCast", "noExplicitConstructor", "uninitMemberVar", "noCopyConstructor", "noOperatorEq",
                   "constParameter", "constVariable", "constParameterReference", "shadowVariable", "shadowFunction",
                   "variableScope", "missingOverride", "useStlAlgorithm"},
}
CONFIDENCE = {"clang-tidy": 0.85, "cppcheck": 0.75, "gcc": 0.9}


def state_file() -> Path:
    home = os.environ.get("ASHCODE_HOME")
    return (Path(home).expanduser() if home else Path.home() / ".ashcode") / "check-tools.json"


def _state() -> Dict[str, List[str]]:
    try:
        return json.loads(state_file().read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(data: Dict[str, List[str]]) -> None:
    try:
        state_file().parent.mkdir(parents=True, exist_ok=True)
        state_file().write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def find(tool: str) -> Optional[str]:
    exe = shutil.which(tool)
    if exe:
        return exe
    if IS_WINDOWS:
        for folder in WINDOWS_DIRS:
            p = Path(folder) / f"{tool}.exe"
            if p.is_file():
                return str(p)
    return None


@functools.lru_cache(maxsize=1)
def find_csc() -> Optional[str]:
    """The C# compiler: csc on PATH; on Windows also Visual Studio's or the Build Tools' Roslyn csc.exe
    (found with vswhere), then the .NET Framework's csc.exe (C# 5 only); Mono's mcs last."""
    exe = shutil.which("csc")
    if exe:
        return exe
    if IS_WINDOWS:
        roots = [os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramFiles",
                                                                                           r"C:\Program Files")]
        vswhere = Path(roots[0]) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
        if vswhere.is_file():
            try:
                out = subprocess.run([str(vswhere), "-latest", "-products", "*", "-find",
                                      r"MSBuild\**\Bin\Roslyn\csc.exe"], capture_output=True, text=True, timeout=30)
                hit = next((l.strip() for l in out.stdout.splitlines() if l.strip().lower().endswith("csc.exe")), "")
                if hit and Path(hit).is_file():
                    return hit
            except (OSError, subprocess.SubprocessError):
                pass
        for base in roots:
            for found in sorted(Path(base).glob(r"Microsoft Visual Studio/*/*/MSBuild/Current/Bin/Roslyn/csc.exe"),
                                reverse=True):
                return str(found)
        windir = os.environ.get("WINDIR", r"C:\Windows")
        for fw in ("Framework64", "Framework"):
            legacy = Path(windir) / "Microsoft.NET" / fw / "v4.0.30319" / "csc.exe"
            if legacy.is_file():
                return str(legacy)
    return shutil.which("mcs")


def csc_is_legacy(path: str) -> bool:
    """The .NET Framework's own csc.exe stops at C# 5 (no $"…", no =>, no ?.)."""
    return "Microsoft.NET" in path.replace("/", "\\") and "Roslyn" not in path


def with_csc(command: str) -> str:
    """`csc …` with the compiler's full path when csc is not on PATH but AshCode found one."""
    words = command.split(None, 1)
    if not words or words[0].lower() not in ("csc", "csc.exe") or shutil.which("csc"):
        return command
    found = find_csc()
    if not found or Path(found).name.lower().startswith("mcs"):
        return command
    return f'"{found}" ' + (words[1] if len(words) > 1 else "")


def status() -> Dict[str, Optional[str]]:
    names = ["g++", "cmake", "dotnet", "csc"] + [t for t, info in TOOLS.items()
                                 if not info.get("only") or info["only"] == sys.platform or
                                 (info["only"] == "linux" and sys.platform.startswith("linux"))]
    return {n: (find_csc() if n == "csc" else find(n)) for n in names}


def msys_env() -> Optional[Tuple[str, str]]:
    """(pacman path, package prefix) when g++ comes from MSYS2."""
    gpp = find("g++")
    if not gpp:
        return None
    p = Path(gpp).resolve()
    parts = [x.lower() for x in p.parts]
    if "msys64" not in parts and "msys2" not in parts:
        return None
    env = p.parent.parent.name.lower()
    prefix = {"ucrt64": "mingw-w64-ucrt-x86_64-", "mingw64": "mingw-w64-x86_64-",
              "clang64": "mingw-w64-clang-x86_64-", "clangarm64": "mingw-w64-clang-aarch64-"}.get(env)
    pacman = p.parent.parent.parent / "usr" / "bin" / "pacman.exe"
    if prefix and pacman.exists():
        return str(pacman), prefix
    return None


def winget_id(query: str) -> Optional[str]:
    """Look the package up with winget (the ID is shown to the user before anything installs)."""
    if not shutil.which("winget"):
        return None
    try:
        out = subprocess.run(["winget", "search", query, "--accept-source-agreements"], capture_output=True,
                             text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = out.splitlines()
    head = next((i for i, l in enumerate(lines) if re.search(r"\bId\b", l) and "Name" in l), None)
    if head is None:
        return None
    start = lines[head].index("Id")
    for row in lines[head + 2:]:
        cell = row[start:].split()
        if cell and "." in cell[0]:
            return cell[0]
    return None


def install_plan(tool: str) -> Optional[Tuple[str, List[str]]]:
    info = TOOLS.get(tool, {})
    if info.get("only") == "linux" and not sys.platform.startswith("linux"):
        return None
    if info.get("only") == "win32" and not IS_WINDOWS:
        return None
    if IS_WINDOWS:
        env = msys_env()
        if env and info.get("msys"):
            pacman, prefix = env
            pkg = prefix + info["msys"]
            return f"pacman -S {pkg}", [pacman, "-S", "--needed", "--noconfirm", pkg]
        pid = info.get("winget") or (winget_id(info["winget_search"]) if info.get("winget_search") else None)
        if pid and shutil.which("winget"):
            return f"winget install --id {pid}", ["winget", "install", "--id", pid, "-e",
                                                  "--accept-package-agreements", "--accept-source-agreements"]
        return None
    if sys.platform == "darwin" and info.get("brew") and shutil.which("brew"):
        return f"brew install {info['brew']}", ["brew", "install", info["brew"]]
    if info.get("apt") and shutil.which("apt-get"):
        sudo = [] if hasattr(os, "geteuid") and os.geteuid() == 0 else ["sudo"]
        return f"{' '.join(sudo + ['apt-get', 'install'])} {info['apt']}", sudo + ["apt-get", "install", "-y",
                                                                                  info["apt"]]
    return None


def offer_install(tool: str, ask: Callable[[str], bool], out: Callable[[str], None],
                  run: Optional[Callable[[List[str]], int]] = None) -> Optional[str]:
    """Ask once per tool; install when the user says yes. Returns the tool's path, if it is there now."""
    found = find(tool)
    if found:
        return found
    st = _state()
    if tool in st.get("declined", []) or tool in st.get("asked", []):
        return None
    plan = install_plan(tool)
    if plan is None:
        return None
    label, argv = plan
    st.setdefault("asked", []).append(tool)
    _save_state(st)
    if not ask(f"{tool} is not installed. It {TOOLS[tool]['purpose']}. Install it now with `{label}`?"):
        st.setdefault("declined", []).append(tool)
        _save_state(st)
        out(f"  OK, not installing {tool}. `ashcode check --doctor` offers it again.")
        return None
    out(f"  installing {tool}: {label}")
    code = (run or (lambda a: subprocess.call(a)))(argv)
    if code != 0:
        out(f"  the install exited with code {code}")
    return find(tool)


def forget_answers() -> None:
    _save_state({})


# --------------------------------------------------------------------------
# running the checkers
# --------------------------------------------------------------------------

def _rule_for_tidy(check: str) -> str:
    for prefix, rule in TIDY_RULES:
        if check.startswith(prefix):
            return rule
    return ""


def _rule_for_cppcheck(cid: str) -> str:
    for rule, ids in CPPCHECK_RULES.items():
        if cid in ids:
            return rule
    return ""


def gcc_target() -> str:
    try:
        return subprocess.run([find("g++") or "g++", "-dumpmachine"], capture_output=True, text=True,
                              timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def run_clang_tidy(files: List[Path], build_dir: Optional[Path], root: Path, timeout: float = 240) -> List[Suggestion]:
    exe = find("clang-tidy")
    if not exe or not files:
        return []
    args = [exe, "--quiet", f"--checks={TIDY_CHECKS}", "--extra-arg=-Wno-unknown-warning-option"]
    target = gcc_target()
    if "mingw" in target:
        args.append(f"--extra-arg=--target={target}")
    if build_dir is not None:
        args.append(f"-p={build_dir}")
    args += [str(f) for f in files]
    if build_dir is None:
        args += ["--", "-std=c++17"]
    try:
        proc = subprocess.run(args, cwd=str(root), capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return []
    out: List[Suggestion] = []
    for d in parse_compiler(proc.stdout.splitlines(), root, tool="clang-tidy"):
        check = d.flag.split(",")[0]
        rule = _rule_for_tidy(check)
        if not rule or d.severity == "note":
            continue
        out.append(_to_suggestion(d, rule, "clang-tidy", check, root))
    return out


def run_cppcheck(files: List[Path], includes: List[str], root: Path, std: str = "c++17",
                 timeout: float = 240) -> List[Suggestion]:
    exe = find("cppcheck")
    if not exe or not files:
        return []
    args = [exe, "--enable=warning,style,performance,portability", "--inline-suppr", "--quiet", "--template=gcc",
            f"--std={std}", "--suppress=missingIncludeSystem", "--suppress=unmatchedSuppression",
            "--suppress=unusedFunction", "--suppress=missingInclude"] + [f"-I{i}" for i in includes[:20]]
    args += [str(f) for f in files]
    try:
        proc = subprocess.run(args, cwd=str(root), capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return []
    out: List[Suggestion] = []
    for d in parse_compiler((proc.stderr + proc.stdout).splitlines(), root, tool="cppcheck"):
        rule = _rule_for_cppcheck(d.flag)
        if rule:
            out.append(_to_suggestion(d, rule, "cppcheck", d.flag, root))
    return out


PLAIN: Dict[str, Tuple[str, str]] = {
    # clang-tidy
    "cppcoreguidelines-owning-memory": ("let a smart pointer own this memory",
                                        "memory from `new` has no owner that frees it, so one missed delete leaks "
                                        "(Core Guidelines R.11)"),
    "cppcoreguidelines-no-malloc": ("replace malloc/free with a container or smart pointer",
                                    "malloc/free skip constructors and destructors and are easy to leak (R.10)"),
    "cppcoreguidelines-virtual-class-destructor": ("give the base class a public virtual destructor",
                                                   "deleting through a base pointer skips the derived destructor and "
                                                   "leaks what it owns (C.35)"),
    "clang-analyzer-cplusplus.NewDeleteLeaks": ("this allocation can leak", "a path returns without deleting it"),
    "clang-analyzer-cplusplus.NewDelete": ("memory is used or deleted wrongly here", "use after delete or a double "
                                           "delete"),
    "clang-analyzer-unix.Malloc": ("this malloc can leak or be freed wrongly", "a path misses its free"),
    "performance-unnecessary-value-param": ("pass by const reference", "the parameter is copied on every call but "
                                            "only read"),
    "performance-for-range-copy": ("loop by reference", "each iteration copies the element"),
    "performance-inefficient-vector-operation": ("reserve the vector before the loop",
                                                 "push_back in a loop reallocates and copies as the vector grows"),
    "performance-unnecessary-copy-initialization": ("bind a const reference instead of copying",
                                                    "the copy is only read"),
    "performance-avoid-endl": ("use '\\n' instead of std::endl", "std::endl flushes the stream every time"),
    "performance-move-const-arg": ("drop this std::move", "moving a const or trivially copyable value copies it "
                                   "anyway"),
    "performance-inefficient-string-concatenation": ("append with += instead of a + b + c in a loop",
                                                     "each + builds a temporary string"),
    "performance-faster-string-find": ("search for a character, not a one-letter string", "the char overload is "
                                       "faster"),
    "modernize-use-nullptr": ("use nullptr instead of NULL or 0", "nullptr is a pointer, so overloads pick the right "
                              "function (ES.47)"),
    "modernize-use-override": ("mark the overriding function `override`", "the compiler then catches signature "
                               "mismatches (C.128)"),
    "modernize-make-unique": ("use std::make_unique", "no naked new, and no leak if a constructor throws (R.23)"),
    "modernize-make-shared": ("use std::make_shared", "one allocation instead of two, and no naked new"),
    "bugprone-use-after-move": ("this object is used after it was moved from", "its state after std::move is "
                                "unspecified"),
    "cppcoreguidelines-init-variables": ("initialize the variable where it is declared", "reading it first is "
                                         "undefined behavior (ES.20)"),
    "cppcoreguidelines-special-member-functions": ("define or delete the special member functions together",
                                                   "a class that manages a resource needs all five (C.21)"),
    "cppcoreguidelines-pro-type-member-init": ("initialize every member", "uninitialized members hold garbage "
                                               "(C.41)"),
    "bugprone-branch-clone": ("these branches are identical", "duplicate branches usually mean a copy-paste slip"),
    "misc-redundant-expression": ("this expression repeats itself", "one side is redundant or wrong"),
    # cppcheck
    "memleak": ("memory leak", "the allocation is never freed on some path"),
    "resourceLeak": ("resource leak", "a file or handle is never closed on some path"),
    "mismatchAllocDealloc": ("allocation and deallocation do not match", "new[] needs delete[], malloc needs free"),
    "virtualDestructor": ("give the base class a virtual destructor", "deleting through the base leaks the "
                          "derived part"),
    "passedByValue": ("pass by const reference", "the argument is copied on every call"),
    "duplicateBranch": ("both branches do the same thing", "merge them or fix the copy-paste slip"),
    "duplicateExpression": ("the same expression appears twice", "one side is redundant or wrong"),
    "duplicateCondition": ("the same condition is tested twice", ""),
    "uninitvar": ("a variable is used before it is set", "its value is garbage"),
    "nullPointer": ("a null pointer may be dereferenced", ""),
    "arrayIndexOutOfBounds": ("an index is past the end of the array", ""),
    "missingReturn": ("a path returns no value", "the caller gets garbage"),
    "cstyleCast": ("use static_cast instead of a C-style cast", "C casts can silently reinterpret (ES.49)"),
    "noExplicitConstructor": ("make the one-argument constructor explicit", "it otherwise converts implicitly (C.46)"),
    "useStlAlgorithm": ("use a standard algorithm", "the intent is clearer and it is as fast"),
}


def _to_suggestion(d: Diagnostic, rule: str, source: str, check: str, root: Path) -> Suggestion:
    try:
        rel = Path(d.file).resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        rel = d.file
    msg = (d.message[0].upper() + d.message[1:] if d.message else d.message).rstrip(".")
    plain = PLAIN.get(check)
    if plain:
        title, why = plain
        why = (why + ". " if why else "") + f"{source}: {msg}"
    else:
        title, why = msg, ""
    return Suggestion(rule=rule, title=title, file=rel, line=d.line, why=why, source=source, check=check,
                      confidence=CONFIDENCE.get(source, 0.7))


def leak_wrapper(command: List[str]) -> Optional[Tuple[str, List[str]]]:
    """(tool, argv) that runs the program under a leak checker."""
    if IS_WINDOWS:
        exe = find("drmemory")
        if exe:
            return "drmemory", [exe, "-batch", "-brief", "--"] + command
        return None
    exe = find("valgrind")
    if exe:
        return "valgrind", [exe, "--leak-check=full", "--errors-for-leak-kinds=definite", "--error-exitcode=0"] + command
    return None
