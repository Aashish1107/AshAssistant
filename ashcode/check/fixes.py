"""Fixes Ash-Check can propose without a model, and the check that a fix compiles.

A fix is verified by compiling a scratch copy of the translation unit (syntax only) with the
project's own compile command, from compile_commands.json (CMake) or the g++ command that ran.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .gcc import caret_span, include_fixit, is_project_file, parse_compiler, source_line
from .model import Diagnostic, Edit, Fix

CPP_EXT = (".cpp", ".cc", ".cxx", ".c++", ".c")
HDR_EXT = (".h", ".hh", ".hpp", ".hxx", ".ipp", ".inl")
CS_PROJECT_EXT = (".cs", ".csproj", ".props", ".targets", ".sln")
SKIP_DIRS = {".git", ".svn", ".hg", "node_modules", ".ash", "_deps", ".cache", ".vs", ".vscode", ".idea"}


class Context:
    """What fixes need: the project root, where the command ran, and cached file reads."""

    def __init__(self, root: Path, cwd: Path, command: str = ""):
        self.root = Path(root).resolve()
        self.cwd = Path(cwd).resolve()
        self.command = command
        self._text: Dict[str, Optional[str]] = {}
        self._files: Optional[List[Path]] = None
        self._db: Optional[List[dict]] = None
        self._db_loaded = False

    # ---- files ---------------------------------------------------------
    def project_files(self) -> List[Path]:
        if self._files is None:
            found: List[Path] = []
            for folder, dirs, files in os.walk(self.root):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(("build", "cmake-build"))
                           and not (d in ("bin", "obj") and any(f.endswith(".csproj") for f in files))
                           and not (Path(folder) / d / "CMakeCache.txt").exists()]
                for name in files:
                    if name.endswith(CPP_EXT + HDR_EXT + CS_PROJECT_EXT) or name == "CMakeLists.txt":
                        found.append(Path(folder) / name)
                if len(found) > 20000:
                    break
            self._files = found
        return self._files

    def resolve(self, name: str) -> Optional[Path]:
        if not name:
            return None
        for base in (self.cwd, self.root):
            p = Path(name) if os.path.isabs(name) else base / name
            if p.is_file():
                return p
        base = Path(name.replace("\\", "/")).name
        hits = [p for p in self.project_files() if p.name == base]
        if len(hits) == 1:
            return hits[0]
        tail = name.replace("\\", "/").lstrip("./")
        hits = [p for p in hits if p.as_posix().endswith(tail)]
        return hits[0] if len(hits) == 1 else None

    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root.resolve()).as_posix()
        except (ValueError, OSError):
            return str(path)

    def text(self, path: Path) -> Optional[str]:
        key = str(path)
        if key not in self._text:
            try:
                self._text[key] = path.read_text("utf-8", "replace")
            except OSError:
                self._text[key] = None
        return self._text[key]

    def lines(self, path: Optional[Path]) -> List[str]:
        if path is None:
            return []
        t = self.text(path)
        return t.split("\n") if t is not None else []

    # ---- compile commands ----------------------------------------------
    def build_dirs(self) -> List[Path]:
        dirs: List[Path] = []
        try:
            words = shlex.split(self.command, posix=sys.platform != "win32")
        except ValueError:
            words = self.command.split()
        for i, w in enumerate(words):
            if w in ("--build", "-B") and i + 1 < len(words):
                dirs.append(self.cwd / words[i + 1])
            elif w.startswith("-B") and len(w) > 2:
                dirs.append(self.cwd / w[2:])
        for name in ("build", "out", "cmake-build-debug", "cmake-build-release", "bin"):
            dirs.append(self.root / name)
        dirs += sorted(self.root.glob("cmake-build-*")) + sorted(self.root.glob("out/build/*")) + \
            sorted(self.root.glob("build/*"))
        return dirs

    def compile_db(self) -> List[dict]:
        if not self._db_loaded:
            self._db_loaded = True
            for d in self.build_dirs():
                f = d / "compile_commands.json"
                if f.is_file():
                    try:
                        self._db = json.loads(f.read_text("utf-8"))
                        self.db_path = f
                        break
                    except (OSError, ValueError):
                        continue
        return self._db or []

    def compile_command(self, source: Path) -> Optional[Tuple[List[str], Path]]:
        """(argv, working dir) that compiles `source`."""
        target = _norm(source)
        for entry in self.compile_db():
            f = Path(entry.get("file", ""))
            if not f.is_absolute():
                f = Path(entry.get("directory", ".")) / f
            if _norm(f) == target:
                args = entry.get("arguments") or _split(entry.get("command", ""))
                return list(args), Path(entry.get("directory", str(self.cwd)))
        words = _split(self.command)
        if words and re.search(r"(?:^|[\\/])(?:g\+\+|c\+\+|gcc|clang\+\+|clang|cc)(?:-\d+)?(?:\.exe)?$", words[0]):
            sources = [w for w in words if w.endswith(CPP_EXT)]
            for w in sources:
                if _norm(self.cwd / w) == target:
                    others = set(sources) - {w}
                    return [x for x in words if x not in others], self.cwd
        return None


def _split(command: str) -> List[str]:
    try:
        return shlex.split(command, posix=sys.platform != "win32")
    except ValueError:
        return command.split()


def _norm(p: Path) -> str:
    try:
        return os.path.normcase(str(Path(p).resolve()))
    except OSError:
        return os.path.normcase(str(p))


# --------------------------------------------------------------------------
# applying and verifying edits
# --------------------------------------------------------------------------

def apply_edits(text: str, edits: List[Edit]) -> Optional[str]:
    """The text with the edits applied, or None when one does not fit."""
    lines = text.split("\n")
    for e in edits:
        if e.line:
            i = e.line - 1
            if not 0 <= i < len(lines):
                return None
            row = lines[i]
            if e.old == "":
                if e.col:
                    lines[i] = row[:e.col - 1] + e.new + row[e.col - 1:]
                else:
                    lines[i:i] = e.new.split("\n")[:-1] if e.new.endswith("\n") else [e.new + row]
                    if not e.new.endswith("\n"):
                        del lines[i + 1]
                continue
            if e.col:
                if row[e.col - 1:e.col - 1 + len(e.old)] != e.old:
                    return None
                lines[i] = row[:e.col - 1] + e.new + row[e.col - 1 + len(e.old):]
            else:
                if e.old not in row:
                    return None
                lines[i] = row.replace(e.old, e.new, 1)
            continue
        joined = "\n".join(lines)
        if joined.count(e.old) != 1:
            return None
        lines = joined.replace(e.old, e.new, 1).split("\n")
    return "\n".join(lines)


def patched_files(fix: Fix, ctx: Context) -> Optional[Dict[Path, str]]:
    by_file: Dict[str, List[Edit]] = {}
    for e in fix.edits:
        by_file.setdefault(e.file, []).append(e)
    out: Dict[Path, str] = {}
    for name, edits in by_file.items():
        path = ctx.resolve(name)
        if path is None:
            return None
        text = ctx.text(path)
        if text is None:
            return None
        new = apply_edits(text, sorted(edits, key=lambda e: (-e.line, -e.col)))
        if new is None:
            return None
        out[path] = new
    return out


def verify(fix: Fix, tu: Optional[Path], ctx: Context, diag: Optional[Diagnostic] = None,
           timeout: float = 90) -> Fix:
    """Compile a patched scratch copy. Sets fix.verified and fix.verify_note."""
    if any(Path(e.file).name == "CMakeLists.txt" for e in fix.edits) or (diag and diag.kind == "link"):
        fix.verified, fix.verify_note = None, "rebuild to check"
        return fix
    patched = patched_files(fix, ctx)
    if patched is None:
        fix.verified, fix.verify_note = False, "does not apply to the current file"
        return fix
    if tu is None:
        tu = next((p for p in patched if p.suffix in CPP_EXT), None)
    cmd = ctx.compile_command(tu) if tu else None
    if not cmd:
        fix.verified, fix.verify_note = None, "not checked (no compile command)"
        return fix
    argv, workdir = cmd
    with tempfile.TemporaryDirectory(prefix="ashcheck-") as tmp:
        tmpdir = Path(tmp)
        for path, text in patched.items():
            (tmpdir / path.name).write_text(text, encoding="utf-8")
        scratch = tmpdir / tu.name
        if not scratch.exists():
            shutil.copyfile(tu, scratch)
        args = rewrite_compile_args(argv, tu, scratch, workdir)
        try:
            proc = subprocess.run(args, cwd=str(workdir), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            fix.verified, fix.verify_note = None, f"not checked ({type(error).__name__})"
            return fix
        out = proc.stdout.decode("utf-8", "replace")
    if proc.returncode == 0:
        fix.verified, fix.verify_note = True, "compiles"
        return fix
    if diag is not None:
        still = [d for d in parse_compiler(out.splitlines()) if d.severity == "error"
                 and d.message == diag.message and d.line == diag.line]
        if not still:
            fix.verified, fix.verify_note = True, "fixes this error (others remain)"
            return fix
    fix.verified, fix.verify_note = False, "did not compile"
    return fix


def rewrite_compile_args(argv: List[str], source: Path, scratch: Path, workdir: Path) -> List[str]:
    out: List[str] = []
    skip = False
    src = _norm(source)
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("-o", "-MF", "-MT", "-MQ"):
            skip = True
            continue
        if a in ("-MD", "-MMD", "-M", "-MM", "-c") or a.startswith(("-o", "-MF", "-MT", "-MQ")) and len(a) > 3 \
                and a[:3] in ("-MF", "-MT", "-MQ"):
            continue
        if a.startswith("-fdiagnostics-color"):
            continue
        p = Path(a) if os.path.isabs(a) else workdir / a
        if a.endswith(CPP_EXT) and _norm(p) == src:
            out.append(str(scratch))
            continue
        out.append(a)
    return out + ["-fsyntax-only", "-fdiagnostics-color=never", "-iquote", str(Path(source).resolve().parent)]


# --------------------------------------------------------------------------
# before matching: values the catalog's texts use
# --------------------------------------------------------------------------

def prepare(d: Diagnostic, ctx: Context) -> None:
    f, l, c = d.where
    path = ctx.resolve(f) if f else None
    if path is not None:
        d.extra["path"] = path
    lines = ctx.lines(path)
    if d.kind == "compile" and l and lines and 0 < l <= len(lines):
        row = lines[l - 1]
        before = row[:max(0, c - 1)] if c else ""
        if c and before.strip():
            d.extra["prev_line"] = l
        else:
            j = l - 2
            while j >= 0 and (not lines[j].strip() or lines[j].strip().startswith("//")):
                j -= 1
            d.extra["prev_line"] = j + 1 if j >= 0 else l
        m = re.search(r"std::sort\s*\(\s*(\w+)\.begin\(\)", row)
        if m:
            d.extra["container"] = m.group(1)
    if d.kind == "runtime":
        d.extra.setdefault("program", ctx.command.split("&&")[-1].strip() or "<program>")


# --------------------------------------------------------------------------
# the strategies
# --------------------------------------------------------------------------

def _line(ctx: Context, d: Diagnostic, frame: bool = True) -> Tuple[Optional[Path], int, str]:
    f, l, c = d.where if frame else (d.file, d.line, d.col)
    path = ctx.resolve(f)
    lines = ctx.lines(path)
    if path is None or not 0 < l <= len(lines):
        return None, 0, ""
    return path, l, lines[l - 1]


def fix_include(d: Diagnostic, ctx: Context) -> Optional[Fix]:
    header = d.extra.get("values", {}).get("header")
    if not header:
        return None
    for note in d.notes:
        text = include_fixit(note.excerpt)
        path = ctx.resolve(note.file)
        if text and path is not None and note.line:
            return Fix(f"add `{text.strip()}`", [Edit(ctx.rel(path), "", text + "\n", note.line)])
    path, _, _ = _line(ctx, d)
    if path is None:
        return None
    lines = ctx.lines(path)
    last = max((i for i, t in enumerate(lines) if t.lstrip().startswith("#include")), default=-1)
    return Fix(f"add `#include {header}`", [Edit(ctx.rel(path), "", f"#include {header}\n", last + 2)])


def fix_rename(d: Diagnostic, ctx: Context) -> Optional[Fix]:
    v = d.extra.get("values", {})
    old, new = v.get("name", "").split("::")[-1], v.get("suggest", "").split("::")[-1]
    path, l, row = _line(ctx, d)
    if not (old and new and path):
        return None
    c = d.where[2]
    if c and row[c - 1:c - 1 + len(old)] == old:
        return Fix(f"rename `{old}` to `{new}`", [Edit(ctx.rel(path), old, new, l, c)])
    if re.search(rf"\b{re.escape(old)}\b", row):
        return Fix(f"rename `{old}` to `{new}`", [Edit(ctx.rel(path), old, new, l)])
    return None


def fix_semicolon(d: Diagnostic, ctx: Context) -> Optional[Fix]:
    path, l, row = _line(ctx, d)
    if path is None:
        return None
    target = int(d.extra.get("prev_line", l - 1))
    lines = ctx.lines(path)
    if target == l and d.col:
        return Fix(f"add `;` on line {l}", [Edit(ctx.rel(path), "", ";", l, d.col)])
    if not 0 < target <= len(lines):
        return None
    text = lines[target - 1]
    code = text
    comment = ""
    idx = _comment_start(text)
    if idx >= 0:
        code, comment = text[:idx], text[idx:]
    stripped = code.rstrip()
    if not stripped or stripped.endswith((";", "{", ",", "(")):
        return None
    pad = code[len(stripped):]
    return Fix(f"add `;` at the end of line {target}",
               [Edit(ctx.rel(path), text, stripped + ";" + pad + comment, target)])


def _comment_start(text: str) -> int:
    quote = None
    for i, ch in enumerate(text):
        if quote:
            if ch == quote and text[i - 1] != "\\":
                quote = None
            continue
        if ch in "\"'":
            quote = ch
        elif text.startswith("//", i):
            return i
    return -1


def fix_const_member(d: Diagnostic, ctx: Context) -> Optional[Fix]:
    note = next((n for n in d.notes if "in call to" in n.message), None)
    member = d.extra.get("values", {}).get("member", "").rstrip("()")
    if not note or not member:
        return None
    path = ctx.resolve(note.file)
    lines = ctx.lines(path)
    if path is None or not 0 < note.line <= len(lines):
        return None
    row = lines[note.line - 1]
    m = re.search(rf"\b{re.escape(member)}\s*\(", row)
    if not m:
        return None
    close = _matching_paren(row, m.end() - 1)
    if close < 0 or re.match(r"\s*const\b", row[close + 1:]):
        return None
    edits = [Edit(ctx.rel(path), "", " const", note.line, close + 2)]
    cls = re.search(r"in call to '(?:.*?\s)?(?P<cls>[\w:]+)::" + re.escape(member), note.message)
    if cls:   # the out-of-class definition needs const too
        qual = f"{cls.group('cls').split('::')[-1]}::{member}"
        for p in ctx.project_files():
            if p.suffix not in CPP_EXT:
                continue
            for i, t in enumerate(ctx.lines(p)):
                mm = re.search(rf"\b{re.escape(qual)}\s*\(", t)
                if mm and ";" not in t[mm.end():]:
                    cc = _matching_paren(t, mm.end() - 1)
                    if cc >= 0 and not re.match(r"\s*const\b", t[cc + 1:]):
                        edits.append(Edit(ctx.rel(p), "", " const", i + 1, cc + 2))
                    break
    return Fix(f"mark `{member}()` const", edits)


def _matching_paren(text: str, open_idx: int) -> int:
    depth = 0
    for i in range(open_idx, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    return -1


def fix_move_unique(d: Diagnostic, ctx: Context) -> Optional[Fix]:
    path, l, row = _line(ctx, d)
    if path is None:
        return None
    m = re.search(r"(\b(?:push_back|emplace_back|insert|push|emplace)\s*\(\s*)(\w+)(\s*\))", row)
    if m:
        new = row[:m.start(2)] + f"std::move({m.group(2)})" + row[m.end(2):]
        return Fix(f"move `{m.group(2)}` into the container with std::move", [Edit(ctx.rel(path), row, new, l)])
    m = re.search(r"=\s*(\w+)\s*;", row)
    if m:
        new = row[:m.start(1)] + f"std::move({m.group(1)})" + row[m.end(1):]
        return Fix(f"move `{m.group(1)}` with std::move", [Edit(ctx.rel(path), row, new, l)])
    return None


def fix_list_sort(d: Diagnostic, ctx: Context) -> Optional[Fix]:
    path, l, row = _line(ctx, d)
    if path is None:
        return None
    m = re.search(r"std::sort\s*\(\s*(\w+)\.begin\(\)\s*,\s*\1\.end\(\)\s*\)", row)
    if not m:
        return None
    return Fix(f"use `{m.group(1)}.sort()`", [Edit(ctx.rel(path), m.group(0), f"{m.group(1)}.sort()", l)])


def fix_size_t_index(d: Diagnostic, ctx: Context) -> Optional[Fix]:
    path, l, row = _line(ctx, d)
    if path is None:
        return None
    m = re.search(r"for\s*\(\s*(?:int|long|short)\s+(\w+)\s*=", row)
    if not m:
        return None
    old = m.group(0)
    new = re.sub(r"(?:int|long|short)\s+", "std::size_t ", old, count=1)
    return Fix(f"make `{m.group(1)}` a std::size_t", [Edit(ctx.rel(path), old, new, l)])


def fix_virtual_dtor(d: Diagnostic, ctx: Context) -> Optional[Fix]:
    v = d.extra.get("values", {})
    base = (v.get("base") or v.get("base2") or "").split("::")[-1]
    if not base:
        return None
    candidates = [ctx.resolve(d.file)] + [p for p in ctx.project_files() if p.suffix in HDR_EXT]
    for path in [p for p in candidates if p is not None]:
        text = ctx.text(path) or ""
        m = re.search(rf"\b(class|struct)\s+{re.escape(base)}\b[^;{{]*\{{", text)
        if not m:
            continue
        depth, i = 0, m.end() - 1
        while i < len(text):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        if depth != 0:
            return None
        line = text.count("\n", 0, i) + 1
        col = i - (text.rfind("\n", 0, i) + 1) + 1
        one_line = text.count("\n", m.start(), i) == 0
        insert = f" virtual ~{base}() = default; " if m.group(1) == "struct" else f" public: virtual ~{base}() = default; "
        if not one_line:
            insert = ("    " if m.group(1) == "struct" else "public:\n    ") + f"virtual ~{base}() = default;\n"
        return Fix(f"give `{base}` a virtual destructor", [Edit(ctx.rel(path), "}", insert + "}", line, col)])
    return None


def fix_inline_header(d: Diagnostic, ctx: Context) -> Optional[Fix]:
    sym = d.extra.get("symbol") or d.extra.get("values", {}).get("sym", "")
    m = re.match(r"(?P<qual>(?:[\w~]+::)*~?\w+)\s*\(", sym)
    if not m:
        return None
    qual = m.group("qual")
    pat = re.compile(rf"^(?P<indent>\s*)(?!inline\b)(?P<sig>[^\n;()#]*\b{re.escape(qual)}\s*\([^;\n]*\)\s*"
                     rf"(?:const\s*)?(?:noexcept\s*)?)\{{", re.M)
    for path in ctx.project_files():
        if path.suffix not in HDR_EXT:
            continue
        text = ctx.text(path) or ""
        mm = pat.search(text)
        if not mm:
            continue
        line = text.count("\n", 0, mm.start()) + 1
        includers = [p for p in ctx.project_files() if p.suffix in CPP_EXT
                     and re.search(rf'#include\s+"[^"]*{re.escape(path.name)}"', ctx.text(p) or "")]
        d.extra["multiple_why"] = (f"`{sym}` has its body in the header {ctx.rel(path)}:{line}, which "
                                   f"{len(includers) or 'several'} .cpp file{'s' if len(includers) != 1 else ''} "
                                   "include; each gets its own copy.")
        d.why = d.extra["multiple_why"]
        return Fix(f"mark `{qual}` inline in {ctx.rel(path)}",
                   [Edit(ctx.rel(path), "", "inline ", line, len(mm.group("indent")) + 1)])
    return None


WINDOWS_LIBS = {"WSA": "ws2_32", "socket": "ws2_32", "connect": "ws2_32", "timeGetTime": "winmm",
                "PlaySound": "winmm", "CoInitialize": "ole32", "GetOpenFileName": "comdlg32",
                "SHGetFolderPath": "shell32", "ShellExecute": "shell32", "Reg": "advapi32", "GetUserName": "advapi32",
                "pthread_": "Threads::Threads", "dlopen": "${CMAKE_DL_LIBS}", "glfw": "glfw", "gl": "OpenGL::GL"}


def fix_undefined(d: Diagnostic, ctx: Context) -> Optional[Fix]:
    sym = d.extra.get("symbol", "")
    m = re.match(r"(?:__imp_)?(?P<qual>(?:[\w~]+::)*(?P<name>~?\w+))(?:\((?P<params>.*)\))?", sym)
    if not m:
        return None
    name, qual = m.group("name"), m.group("qual")
    decl_re = re.compile(rf"\b{re.escape(name)}\s*\([^;{{)]*\)\s*(?:const\s*)?(?:noexcept\s*)?;")
    def_re = re.compile(rf"\b(?:[\w~]+::)?{re.escape(name)}\s*\([^;{{)]*\)\s*(?:const\s*)?(?:noexcept\s*)?\{{")
    decls: List[Tuple[Path, int]] = []
    defs: List[Tuple[Path, int]] = []
    for path in ctx.project_files():
        if path.name == "CMakeLists.txt":
            continue
        for i, row in enumerate(ctx.lines(path)):
            if row.lstrip().startswith(("//", "#")):
                continue
            if def_re.search(row) and path.suffix in CPP_EXT:
                defs.append((path, i + 1))
            elif decl_re.search(row) and not re.search(r"\breturn\b|=", row.split(name)[0]):
                decls.append((path, i + 1))
    cmake_files = [p for p in ctx.project_files() if p.name == "CMakeLists.txt"]
    listed = " ".join(ctx.text(p) or "" for p in cmake_files)
    if defs:
        missing = [(p, l) for p, l in defs if p.name not in listed and ctx.rel(p) not in listed]
        if missing and cmake_files:
            p, l = missing[0]
            d.extra["undefined_why"] = (f"`{sym}` is defined in {ctx.rel(p)}:{l}, but {ctx.rel(p)} is not part of "
                                        "the build (it is missing from add_executable/add_library).")
            d.extra["undefined_help"] = f"add {ctx.rel(p)} to the target's sources in CMakeLists.txt"
            return _add_source_fix(ctx, cmake_files, p, d)
        where = ", ".join(f"{ctx.rel(p)}:{l}" for p, l in defs[:2])
        d.extra["undefined_why"] = (f"A function named `{name}` is defined at {where}, but with a different "
                                    f"signature (parameters, const or namespace) than the call needs: `{sym}`.")
        d.extra["undefined_help"] = "make the declaration and the definition match exactly"
        return None
    if decls:
        p, l = decls[0]
        stem_cpp = next((q for q in ctx.project_files() if q.stem == p.stem and q.suffix in CPP_EXT), None)
        d.extra["undefined_why"] = f"`{sym}` is declared in {ctx.rel(p)}:{l}, but no .cpp in the project defines it."
        d.extra["undefined_help"] = (f"write its body in {ctx.rel(stem_cpp) if stem_cpp else 'a .cpp that is built'}"
                                     f", e.g. `{_decl_text(ctx, p, l)} {{ … }}`")
        return None
    lib = next((v for k, v in WINDOWS_LIBS.items() if name.startswith(k)), "")
    d.extra["undefined_why"] = (f"`{name}` is not declared anywhere in the project, so it must come from a library "
                                "that the target does not link.")
    d.extra["undefined_help"] = (f"link it: target_link_libraries(<target> PRIVATE {lib})" if lib else
                                 "find which library provides it and add target_link_libraries(<target> PRIVATE "
                                 "<library>)")
    return None


def _decl_text(ctx: Context, path: Path, line: int) -> str:
    rows = ctx.lines(path)
    return rows[line - 1].strip().rstrip(";") if 0 < line <= len(rows) else "…"


def _add_source_fix(ctx: Context, cmake_files: List[Path], source: Path, d: Diagnostic) -> Optional[Fix]:
    caller = Path(d.file).name if d.file else ""
    for cm in cmake_files:
        text = ctx.text(cm) or ""
        for m in re.finditer(r"add_(?:executable|library)\s*\(([^)]*)\)", text):
            if caller and caller not in m.group(1):
                continue
            rel = os.path.relpath(source, cm.parent).replace("\\", "/")
            close = m.end() - 1
            line = text.count("\n", 0, close) + 1
            col = close - (text.rfind("\n", 0, close) + 1) + 1
            return Fix(f"add {rel} to {m.group(1).split()[0]} in {ctx.rel(cm)}",
                       [Edit(ctx.rel(cm), ")", f" {rel})", line, col)])
    return None


STRATEGIES: Dict[str, Callable[[Diagnostic, Context], Optional[Fix]]] = {
    "include": fix_include, "rename": fix_rename, "semicolon": fix_semicolon, "const_member": fix_const_member,
    "move_unique": fix_move_unique, "list_sort": fix_list_sort, "size_t_index": fix_size_t_index,
    "virtual_dtor": fix_virtual_dtor, "inline_header": fix_inline_header, "undefined": fix_undefined,
}


def propose(d: Diagnostic, ctx: Context, check: bool = True) -> Optional[Fix]:
    strategy = STRATEGIES.get(d.extra.get("fix_strategy", ""))
    if strategy is None:
        return None
    try:
        fix = strategy(d, ctx)
    except Exception:
        return None
    if fix is None:
        return None
    if check:
        tu = _translation_unit(d, ctx)
        verify(fix, tu, ctx, d)
    d.fix = fix
    return fix


def _translation_unit(d: Diagnostic, ctx: Context) -> Optional[Path]:
    for name in (d.extra.get("tu"), d.where[0], d.file):
        if name:
            p = ctx.resolve(name)
            if p is not None and p.suffix in CPP_EXT:
                return p
    return None
