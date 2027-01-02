"""Turn what GCC, ld, CMake, make/ninja and a crashing program print into structured diagnostics.

Also reads clang-tidy and cppcheck (--template=gcc) output, which use GCC's format, and the
reports of AddressSanitizer, LeakSanitizer, UBSan, valgrind and Dr. Memory.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .model import Diagnostic, Note

LOC = r"(?P<file>(?:[A-Za-z]:[\\/])?[^:\n]+?):(?P<line>\d+):(?:(?P<col>\d+):)?"
DIAG = re.compile(rf"^{LOC} (?P<sev>fatal error|error|warning|note|remark|runtime error): (?P<msg>.*?)\s*$")
REQ = re.compile(rf"^{LOC}\s+(?P<what>required (?:from|by) .*?)\s*$")
CTX = re.compile(r"^(?P<file>(?:[A-Za-z]:[\\/])?[^:\n]+?): (?P<what>In (?:member |static member )?function .*|"
                 r"In (?:constructor|destructor|lambda function|instantiation of|substitution of) .*|"
                 r"At global scope|At top level)\s*:?\s*$")
INCLUDED = re.compile(r"^(?:In file included from |\s+from ).*[:,]\s*$")
EXCERPT = re.compile(r"^\s*(?:\d+|\+\+\+)?\s*\|")
ANALYZER_PATH = re.compile(r"^\s+'.*': events? \d|^\s+\|\s")
FLAGS = re.compile(r"\s*\[([^\[\]]+)\]\s*$")

UNDEF = re.compile(r"undefined reference to [`'](?P<sym>.+?)'")
MULTI = re.compile(r"multiple definition of [`'](?P<sym>.+?)'")
CANNOT_FIND = re.compile(r"cannot find (?:-l(?P<lib>[^\s:]+)|(?P<path>[^\s:]+\.(?:a|lib|o|obj|so|dll)))")
LD_FUNC = re.compile(r"in function [`'](?P<fn>.+?)':\s*$")
SRC_NAME = re.compile(r"((?:(?<![\w.])[A-Za-z]:)?[\w./\\+-]+?\.(?:cpp|cxx|cc|c\+\+|c|hpp|hxx|hh|h|ipp|inl)(?![\w+]))"
                      r"(?::(\d+))?")

NOISE = re.compile(r"^(?:g?make|mingw32-make)(?:\[\d+\])?: |^ninja: |^FAILED: |^\[\s*\d+%\] |^\[\d+/\d+\] |"
                   r"^-- |^collect2(?:\.exe)?: error: ld returned|^: && |^\s*$|^Consolidate compiler generated "
                   r"dependencies|^Scanning dependencies")

CMAKE_FORMS = [
    re.compile(r"^CMake (?P<sev>Error|Warning|Deprecation Warning)(?: \(dev\))? at "
               r"(?P<file>(?:[A-Za-z]:[\\/])?[^:]+):(?P<line>\d+) \((?P<cmd>\w+)\):\s*(?P<rest>.*)$"),
    re.compile(r"^CMake (?P<sev>Error|Warning|Deprecation Warning)(?: \(dev\))? in "
               r"(?P<file>(?:[A-Za-z]:[\\/])?[^:]+):\s*(?P<rest>.*)$"),
    re.compile(r"^CMake (?P<sev>Error|Warning|Deprecation Warning)(?: \(dev\))?:\s*(?P<rest>.*)$"),
]

TERMINATE = re.compile(r"^terminate called after throwing an instance of '(?P<type>.+?)'")
WHAT = re.compile(r"^\s+what\(\):\s+(?P<what>.*)$")
ASSERT_GLIBC = re.compile(r"^(?P<prog>.+?): (?P<file>.+?):(?P<line>\d+): (?P<fn>.+?): Assertion [`'](?P<cond>.+)' failed\.")
ASSERT_MINGW = re.compile(r"^Assertion failed: (?P<cond>.+), file (?P<file>.+), line (?P<line>\d+)")
SAN = re.compile(r"^==\d+==ERROR: (?P<san>AddressSanitizer|LeakSanitizer|ThreadSanitizer|MemorySanitizer): "
                 r"(?P<what>detected memory leaks|attempting [\w-]+|[\w-]+)(?P<rest>.*)$")
SAN_FRAME = re.compile(r"^\s+#\d+ 0x[0-9a-fA-F]+ in (?P<fn>.+?) (?P<file>(?:[A-Za-z]:)?[^\s()]+?):(?P<line>\d+)"
                       r"(?::(?P<col>\d+))?\s*$")
LEAK_RECORD = re.compile(r"^(?P<kind>Direct|Indirect) leak of (?P<bytes>\d+) byte\(s\) in (?P<n>\d+) object\(s\)")
SAN_SECTION = re.compile(r"^(?P<what>freed by thread|previously allocated by thread|allocated by thread)")
VG_START = re.compile(r"^==\d+== (?P<msg>Invalid (?:read|write|free).*|Conditional jump .*|Use of uninitialised .*|"
                      r"Mismatched free.*|Syscall param .*|Source and destination overlap.*|"
                      r"[\d,]+ bytes in [\d,]+ blocks are (?:definitely|possibly) lost.*)$")
VG_FRAME = re.compile(r"^==\d+==\s+(?:at|by) 0x[0-9A-Fa-f]+: (?P<fn>.+?) \((?P<file>[^():]+):(?P<line>\d+)\)\s*$")
DRM_START = re.compile(r"^Error #\d+: (?P<what>POSSIBLE LEAK|LEAK|UNADDRESSABLE ACCESS|UNINITIALIZED READ|"
                       r"INVALID HEAP ARGUMENT|HANDLE LEAK|GDI USAGE ERROR|WARNING)(?P<rest>.*)$")
DRM_FRAME = re.compile(r"^#\s*\d+\s+(?P<fn>\S.*?)\s+\[(?P<file>.+?):(?P<line>\d+)\]\s*$")

SYSTEM_MARKERS = ("/usr/include", "/usr/lib", "/usr/local/include", "/opt/", "include/c++", "/lib/gcc/",
                  "mingw", "msys64", "ucrt64", "\\lib\\gcc\\", "libsanitizer", "sysdeps", "/csu/", "libc-start",
                  "vgpreload", "alloc_replace", "drmemory", "winlibs")

SIGNALS = {4: ("illegal instruction", "SIGILL"), 6: ("abort", "SIGABRT"), 7: ("bus error", "SIGBUS"),
           8: ("arithmetic error (e.g. division by zero)", "SIGFPE"), 11: ("segmentation fault", "SIGSEGV")}
NTSTATUS = {0xC0000005: ("access violation (invalid memory access)", "STATUS_ACCESS_VIOLATION"),
            0xC00000FD: ("stack overflow (often endless recursion)", "STATUS_STACK_OVERFLOW"),
            0xC0000409: ("stack buffer overrun or a fast-fail abort", "STATUS_STACK_BUFFER_OVERRUN"),
            0xC0000094: ("integer division by zero", "STATUS_INTEGER_DIVIDE_BY_ZERO"),
            0xC000001D: ("illegal instruction", "STATUS_ILLEGAL_INSTRUCTION"),
            0xC0000374: ("heap corruption", "STATUS_HEAP_CORRUPTION"),
            0xC0000135: ("a DLL the program needs was not found", "STATUS_DLL_NOT_FOUND"),
            0xC0000139: ("a function in a DLL was not found (DLL version mismatch)", "STATUS_ENTRYPOINT_NOT_FOUND"),
            0xC000007B: ("bad executable format (32/64-bit DLL mix-up)", "STATUS_INVALID_IMAGE_FORMAT")}


QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})


def plain_quotes(text: str) -> str:
    """GCC and ld print ‘curly’ quotes in UTF-8 locales; the patterns expect plain ones."""
    return text.translate(QUOTES)


# --------------------------------------------------------------------------
# paths
# --------------------------------------------------------------------------

def is_project_file(path: str, root: Optional[Path] = None) -> bool:
    if not path:
        return False
    p = path.replace("\\", "/")
    low = p.lower()
    if any(m.lower() in low for m in SYSTEM_MARKERS if m):
        if root is None or not low.startswith(str(root).replace("\\", "/").lower()):
            return False
    if not os.path.isabs(path) and not re.match(r"^[A-Za-z]:[\\/]", path):
        return True
    if root is None:
        return True
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False


def display_path(path: str, root: Optional[Path]) -> str:
    if not path or root is None:
        return path
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except (ValueError, OSError):
        return path


# --------------------------------------------------------------------------
# compiler output (gcc, clang-tidy, cppcheck)
# --------------------------------------------------------------------------

def _split_flag(msg: str) -> Tuple[str, str]:
    flag = ""
    while True:
        m = FLAGS.search(msg)
        if not m:
            break
        inner = m.group(1)
        if inner.startswith("CWE-"):
            msg = msg[:m.start()]
            continue
        if re.fullmatch(r"-[Wf][\w=+.-]+|[\w.+-]+(?:,[\w.+-]+)*", inner):
            flag = flag or inner
            msg = msg[:m.start()]
            continue
        break
    return msg.rstrip(), flag


def parse_compiler(lines: Iterable[str], root: Optional[Path] = None, tool: str = "gcc") -> List[Diagnostic]:
    diags: List[Diagnostic] = []
    context: List[str] = []
    chain: List[Tuple[str, int, int, str]] = []          # "required from" lines before the error
    current: Optional[Diagnostic] = None
    target_excerpt: Optional[List[str]] = None
    in_analyzer_path = False
    tu = ""                                              # the .cpp an "In file included from" chain starts at
    for raw in lines:
        line = plain_quotes(raw.rstrip("\n"))
        m = DIAG.match(line)
        if m:
            in_analyzer_path = False
            sev = m.group("sev")
            msg, flag = _split_flag(m.group("msg"))
            file, ln, col = m.group("file"), int(m.group("line")), int(m.group("col") or 0)
            if sev == "note" and current is not None:
                note = Note(msg, file, ln, col)
                current.notes.append(note)
                target_excerpt = note.excerpt
                continue
            if sev == "note":
                continue
            kind, severity, t = "compile", "error", tool
            if sev == "warning":
                severity = "warning"
            elif sev == "remark":
                severity = "note"
            elif sev == "runtime error":
                kind, t = "runtime", "ubsan"
            if tool in ("clang-tidy", "cppcheck"):
                kind = "lint"
                if flag.startswith("clang-diagnostic-") and severity != "error":
                    current, target_excerpt = None, None
                    continue
            current = Diagnostic(kind, severity, msg, file, ln, col, flag=flag, tool=t, context=list(context))
            if tu:
                current.extra["tu"] = tu
            if chain:
                current.context += [f"{w} ({f}:{l})" for f, l, c, w in chain]
                for f, l, c, w in reversed(chain):
                    if "required from here" in w and is_project_file(f, root):
                        current.user_frame = (f, l, c)
                        break
                else:
                    for f, l, c, w in chain:
                        if is_project_file(f, root):
                            current.user_frame = (f, l, c)
                            break
            if current.user_frame is None and not is_project_file(file, root):
                current.extra["in_library"] = True
            diags.append(current)
            target_excerpt = current.excerpt
            chain = []
            continue
        r = REQ.match(line)
        if r:
            chain.append((r.group("file"), int(r.group("line")), int(r.group("col") or 0), r.group("what")))
            current, target_excerpt = None, None
            continue
        c = CTX.match(line)
        if c:
            what = c.group("what")
            if what.startswith(("In instantiation", "In substitution")):
                context = [what]
            else:
                if c.group("file").endswith((".cpp", ".cc", ".cxx", ".c++", ".c")):
                    tu = c.group("file")
                context = [] if what.startswith("At ") else [what]
                chain = []
            current, target_excerpt = None, None
            continue
        if INCLUDED.match(line):
            inc = re.search(r"(?:In file included from|from)\s+(.+?):(\d+)[:,]\s*$", line)
            if inc and line.rstrip().endswith(":"):
                tu = inc.group(1)
            current, target_excerpt = None, None
            continue
        if ANALYZER_PATH.match(line) and current is not None and current.flag.startswith("-Wanalyzer"):
            in_analyzer_path = True
            continue
        if in_analyzer_path:
            continue
        if target_excerpt is not None and EXCERPT.match(line):
            target_excerpt.append(line)
    return diags


# --------------------------------------------------------------------------
# linker, build tools, cmake
# --------------------------------------------------------------------------

def parse_linker(lines: List[str]) -> List[Diagnostic]:
    diags: List[Diagnostic] = []
    fn = ""
    for line in map(plain_quotes, lines):
        f = LD_FUNC.search(line)
        if f and "undefined reference" not in line and "multiple definition" not in line:
            fn = f.group("fn")
            continue
        m = UNDEF.search(line)
        if m:
            file, ln = _source_before(line[:m.start()])
            d = Diagnostic("link", "error", f"undefined reference to `{m.group('sym')}'", file, ln, tool="ld",
                           extra={"symbol": m.group("sym"), "caller": fn})
            if fn:
                d.context.append(f"in function {fn}")
            diags.append(d)
            continue
        m = MULTI.search(line)
        if m:
            file, ln = _source_before(line[:m.start()])
            other = _source_before(line[m.end():])[0]
            d = Diagnostic("link", "error", f"multiple definition of `{m.group('sym')}'", file, ln, tool="ld",
                           extra={"symbol": m.group("sym"), "first_defined": other})
            diags.append(d)
            continue
        m = CANNOT_FIND.search(line)
        if m and ("ld" in line.split(":")[0] or "ld.exe" in line or line.startswith("/usr/bin/ld")):
            lib = m.group("lib") or m.group("path")
            diags.append(Diagnostic("link", "error", f"cannot find {'-l' + lib if m.group('lib') else lib}",
                                    tool="ld", extra={"library": lib}))
    # the same symbol reported from several places: keep one, remember the others
    merged: Dict[Tuple[str, str], Diagnostic] = {}
    out: List[Diagnostic] = []
    for d in diags:
        key = (d.message, "")
        if key in merged:
            merged[key].extra.setdefault("also", []).append(d.file)
            continue
        merged[key] = d
        out.append(d)
    return out


def _source_before(text: str) -> Tuple[str, int]:
    found = SRC_NAME.findall(text)
    if not found:
        return "", 0
    name, ln = found[-1]
    return name, int(ln) if ln else 0


def parse_cmake(lines: List[str]) -> List[Diagnostic]:
    diags: List[Diagnostic] = []
    i = 0
    while i < len(lines):
        m = next((f.match(lines[i]) for f in CMAKE_FORMS if f.match(lines[i])), None)
        if not m:
            i += 1
            continue
        body: List[str] = [m.group("rest")] if m.group("rest") else []
        i += 1
        while i < len(lines) and (lines[i].startswith(" ") or not lines[i].strip()):
            if lines[i].strip():
                body.append(lines[i].strip())
            elif body and body[-1] != "":
                body.append("")
            i += 1
        text = " ".join(b for b in body if b).strip()
        sev = "error" if m.group("sev") == "Error" else "warning"
        g = m.groupdict()
        d = Diagnostic("build", sev, text or lines[i - 1].strip(), g.get("file") or "", int(g.get("line") or 0),
                       tool="cmake", extra={"command": g.get("cmd") or "", "paragraphs": [p for p in body]})
        diags.append(d)
    return diags


# --------------------------------------------------------------------------
# a program that ran
# --------------------------------------------------------------------------

def exit_reason(code: int) -> Optional[Tuple[str, str]]:
    """(plain reason, name) for a crash exit code, on POSIX and Windows."""
    if code is None or code == 0:
        return None
    if code < 0 and -code in SIGNALS:
        return SIGNALS[-code]
    if 128 < code < 160 and code - 128 in SIGNALS:
        return SIGNALS[code - 128]
    unsigned = code & 0xFFFFFFFF
    if unsigned in NTSTATUS:
        return NTSTATUS[unsigned]
    return None


def _first_project_frame(frames: List[Tuple[str, str, int, int]], root: Optional[Path]):
    for fn, file, ln, col in frames:
        if is_project_file(file, root):
            return fn, file, ln, col
    return frames[0] if frames else None


def parse_runtime(lines: List[str], exit_code: int, root: Optional[Path] = None) -> List[Diagnostic]:
    lines = [re.sub(r"^~~(?:Dr\.M|\d+)~~ ?", "", plain_quotes(l)) for l in lines]   # Dr. Memory's line prefix
    diags: List[Diagnostic] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        m = TERMINATE.match(line)
        if m:
            what = ""
            if i + 1 < n and WHAT.match(lines[i + 1]):
                what = WHAT.match(lines[i + 1]).group("what")
                i += 1
            diags.append(Diagnostic("runtime", "error", f"uncaught exception {m.group('type')}"
                                    + (f": {what}" if what else ""), tool="runtime",
                                    extra={"exception": m.group("type"), "what": what}))
            i += 1
            continue
        if line.startswith("terminate called without an active exception"):
            diags.append(Diagnostic("runtime", "error", "std::terminate called without an active exception",
                                    tool="runtime", extra={"exception": ""}))
            i += 1
            continue
        m = ASSERT_GLIBC.match(line) or ASSERT_MINGW.match(line)
        if m:
            diags.append(Diagnostic("runtime", "error", f"assertion failed: {m.group('cond')}", m.group("file"),
                                    int(m.group("line")), tool="runtime", extra={"condition": m.group("cond")}))
            i += 1
            continue
        m = SAN.match(line)
        if m:
            san, what = m.group("san"), m.group("what")
            j = i + 1
            if san == "LeakSanitizer" or what == "detected memory leaks":
                while j < n and not lines[j].startswith("SUMMARY:"):
                    rec = LEAK_RECORD.match(lines[j])
                    if rec:
                        frames, j = _frames(lines, j + 1, SAN_FRAME)
                        top = _first_project_frame(frames, root)
                        d = Diagnostic("runtime", "error", f"{rec.group('kind').lower()} leak of {rec.group('bytes')} "
                                       f"bytes in {rec.group('n')} allocation(s)", tool="lsan", rule="leaks",
                                       extra={"bytes": int(rec.group("bytes")), "frames": frames})
                        if top:
                            d.extra["function"] = top[0]
                            d.file, d.line, d.col = top[1], top[2], top[3]
                        diags.append(d)
                        continue
                    j += 1
                i = j + 1
                continue
            frames, j = _frames(lines, j, SAN_FRAME, skip_other=True)
            top = _first_project_frame(frames, root)
            rest = re.split(r" on (?:unknown )?address| at pc | \(pc ", m.group("rest"))[0]
            d = Diagnostic("runtime", "error", f"{what}{rest}".strip(),
                           tool="asan" if san == "AddressSanitizer" else san.lower(), extra={"frames": frames})
            if top:
                d.file, d.line, d.col = top[1], top[2], top[3]
                d.extra["function"] = top[0]
            while j < n and not lines[j].startswith(("SUMMARY:", "==")):
                sec = SAN_SECTION.match(lines[j])
                if sec:
                    fr, j = _frames(lines, j + 1, SAN_FRAME)
                    t = _first_project_frame(fr, root)
                    if t:
                        d.notes.append(Note(f"{sec.group('what').split(' by')[0]} at {t[0]}", t[1], t[2], t[3]))
                    continue
                j += 1
            diags.append(d)
            i = j
            continue
        m = VG_START.match(line)
        if m:
            frames, j = _frames(lines, i + 1, VG_FRAME)
            top = _first_project_frame(frames, root)
            msg = m.group("msg")
            leak = " lost in loss record" in msg or "are definitely lost" in msg or "are possibly lost" in msg
            d = Diagnostic("runtime", "error" if "definitely" in msg or not leak else "warning",
                           re.sub(r" in loss record.*$", "", msg), tool="valgrind",
                           rule="leaks" if leak else "", extra={"frames": frames})
            if top:
                d.file, d.line, d.extra["function"] = top[1], top[2], top[0]
            diags.append(d)
            i = j
            continue
        m = DRM_START.match(line)
        if m:
            frames, j = _frames(lines, i + 1, DRM_FRAME)
            top = _first_project_frame(frames, root)
            what = m.group("what")
            leak = "LEAK" in what
            d = Diagnostic("runtime", "warning" if what.startswith(("POSSIBLE", "WARNING")) else "error",
                           f"{what.lower()}{m.group('rest')}".strip(), tool="drmemory",
                           rule="leaks" if leak else "", extra={"frames": frames})
            if top:
                d.file, d.line, d.extra["function"] = top[1], top[2], top[0]
            diags.append(d)
            i = j
            continue
        i += 1
    if exit_code and not any(d.severity == "error" for d in diags):
        reason = exit_reason(exit_code)
        if reason:
            d = Diagnostic("runtime", "error", f"the program crashed: {reason[0]}", tool="runtime",
                           extra={"signal": reason[1], "exit_code": exit_code})
            diags.append(d)
    return diags


def _frames(lines: List[str], j: int, pattern: "re.Pattern[str]", skip_other: bool = False):
    frames: List[Tuple[str, str, int, int]] = []
    n = len(lines)
    started = False
    while j < n:
        m = pattern.match(lines[j])
        if m:
            started = True
            col = int(m.groupdict().get("col") or 0)
            frames.append((m.group("fn"), m.group("file"), int(m.group("line")), col))
            j += 1
            continue
        if re.match(r"^\s+#\d+ 0x|^==\d+==\s+(?:at|by) 0x|^#\s*\d+\s", lines[j]):
            j += 1        # a frame without a source location
            started = True
            continue
        if not started and skip_other and lines[j].strip() and not SAN_SECTION.match(lines[j]):
            j += 1        # "READ of size 4 ..." before the stack
            continue
        break
    return frames, j


# --------------------------------------------------------------------------
# everything at once
# --------------------------------------------------------------------------

def parse_all(output: str, exit_code: int, phase: str, root: Optional[Path] = None) -> List[Diagnostic]:
    lines = plain_quotes(output.replace("\r\n", "\n")).split("\n")
    diags = parse_cmake(lines) + parse_compiler(lines, root) + parse_linker(lines)
    if phase == "run" or exit_reason(exit_code) or any(SAN.match(l) or TERMINATE.match(l) for l in lines):
        runtime = parse_runtime(lines, exit_code if phase == "run" else 0, root)
        seen = {(d.file, d.line, d.message) for d in diags}
        diags += [d for d in runtime if (d.file, d.line, d.message) not in seen]
    return diags


def source_line(excerpt: List[str]) -> str:
    """The code line from a GCC excerpt ('    4 |     std::vector<int> v;')."""
    for row in excerpt:
        m = re.match(r"^\s*\d+\s*\|(.*)$", row)
        if m:
            return m.group(1)
    return ""


def caret_span(excerpt: List[str]) -> Tuple[int, int]:
    """(start column, length) of GCC's ^~~~ marker, 1-based; (0, 0) if none."""
    for row in excerpt:
        m = re.match(r"^\s*\|(.*)$", row)
        if m and re.search(r"[\^~]", m.group(1)):
            body = m.group(1)
            start = len(body) - len(body.lstrip(" "))
            marks = re.match(r"[~^]+", body[start:])
            if marks:
                return start, len(marks.group(0))
    return 0, 0


def suggestion_line(excerpt: List[str]) -> str:
    """The replacement GCC prints under a 'did you mean' caret."""
    seen_caret = False
    for row in excerpt:
        m = re.match(r"^\s*\|(.*)$", row)
        if not m:
            continue
        if re.search(r"[\^~]", m.group(1)):
            seen_caret = True
            continue
        if seen_caret and m.group(1).strip():
            return m.group(1).strip()
    return ""


def include_fixit(excerpt: List[str]) -> Optional[str]:
    """'+++ |+#include <vector>' -> '#include <vector>'."""
    for row in excerpt:
        m = re.match(r"^\s*\+\+\+\s*\|\+(.*)$", row)
        if m:
            return m.group(1)
    return None
