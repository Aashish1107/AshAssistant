"""glob, grep, list_dir."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .base import Tool, ToolContext, ToolError, ToolResult, truncate

IGNORED_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv",
                ".mypy_cache", ".pytest_cache", ".tox", ".ruff_cache", ".gradle", ".idea",
                ".next", ".cache"}
MAX_RESULTS = 200


def _expand_braces(pattern: str) -> List[str]:
    match = re.search(r"\{([^{}]*)\}", pattern)
    if not match:
        return [pattern]
    out: List[str] = []
    for option in match.group(1).split(","):
        out.extend(_expand_braces(pattern[:match.start()] + option + pattern[match.end():]))
    return out


def glob_to_regex(pattern: str) -> "re.Pattern[str]":
    pattern = pattern.replace("\\", "/")
    i, out = 0, ""
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
            continue
        if pattern.startswith("**", i):
            out += ".*"
            i += 2
            continue
        if c == "*":
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        elif c == "[":
            end = pattern.find("]", i + 1)
            if end == -1:
                out += re.escape(c)
            else:
                body = pattern[i + 1:end]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out += f"[{body}]"
                i = end
        else:
            out += re.escape(c)
        i += 1
    return re.compile(out + r"\Z", re.IGNORECASE if os.name == "nt" else 0)


def walk_files(root: Path) -> Iterator[Path]:
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
        for name in files:
            yield Path(folder) / name


class Glob(Tool):
    name = "glob"
    kind = "read"
    description = ("Find files by name pattern, e.g. '**/*.py' or 'src/**/*.{ts,tsx}'. Returns paths, "
                   "newest first. Skips .git, node_modules and similar folders.")
    parameters = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string"},
            "path": {"type": "string", "description": "folder to search (default: working directory)"},
        },
        "required": ["pattern"],
    }

    def run(self, args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
        pattern = (args.get("pattern") or "").strip()
        if not pattern:
            raise ToolError("pattern is required")
        root = ctx.resolve(args.get("path") or ".")
        if not root.is_dir():
            raise ToolError(f"not a directory: {ctx.display_path(root)}")
        patterns = _expand_braces(pattern.lstrip("./") if pattern.startswith("./") else pattern)

        def search(pats: List[str]) -> List[Path]:
            regexes = [glob_to_regex(p) for p in pats]
            found = []
            for file in walk_files(root):
                rel = file.relative_to(root).as_posix()
                if any(r.match(rel) for r in regexes):
                    found.append(file)
            return found

        found = search(patterns)
        note = ""
        if not found and "/" not in pattern:
            found = search(["**/" + p for p in patterns])
            if found:
                note = f"(no match at the top level; showing matches for **/{pattern})\n"
        found.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
        total = len(found)
        shown = [ctx.display_path(p) for p in found[:MAX_RESULTS]]
        if not shown:
            return ToolResult("No files found.", "No files found")
        body = note + "\n".join(shown)
        if total > MAX_RESULTS:
            body += f"\n... and {total - MAX_RESULTS} more; narrow the pattern"
        return ToolResult(body, f"Found {total} file{'s' if total != 1 else ''}")


class Grep(Tool):
    name = "grep"
    kind = "read"
    description = ("Search file contents with a regular expression (ripgrep syntax). output_mode: "
                   "'content' (matching lines with numbers, default), 'files' (paths only) or 'count'.")
    parameters = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "regular expression"},
            "path": {"type": "string", "description": "file or folder (default: working directory)"},
            "glob": {"type": "string", "description": "only files matching this glob, e.g. '*.py'"},
            "ignore_case": {"type": "boolean"},
            "context": {"type": "integer", "description": "lines of context around each match"},
            "output_mode": {"type": "string", "enum": ["content", "files", "count"]},
        },
        "required": ["pattern"],
    }

    def run(self, args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
        pattern = args.get("pattern") or ""
        if not pattern:
            raise ToolError("pattern is required")
        target = ctx.resolve(args.get("path") or ".")
        if not target.exists():
            raise ToolError(f"no such path: {ctx.display_path(target)}")
        mode = args.get("output_mode") or "content"
        rg = shutil.which("rg")
        if rg:
            lines = self._ripgrep(rg, pattern, target, args, mode, ctx)
        else:
            lines = self._python(pattern, target, args, mode, ctx)
        if not lines:
            return ToolResult("No matches.", "No matches")
        total = len(lines)
        limit = MAX_RESULTS if mode != "content" else MAX_RESULTS * 2
        body = "\n".join(lines[:limit])
        if total > limit:
            body += f"\n... {total - limit} more lines; narrow the search"
        body = truncate(body, ctx.output_limit)
        unit = {"files": "file", "count": "file"}.get(mode, "line")
        return ToolResult(body, f"Found {total} {unit}{'s' if total != 1 else ''}")

    def _ripgrep(self, rg: str, pattern: str, target: Path, args: Dict[str, Any], mode: str,
                 ctx: ToolContext) -> List[str]:
        cmd = [rg, "--color", "never", "--no-heading", "--hidden"]
        for d in IGNORED_DIRS:
            cmd += ["--glob", f"!{d}/"]
        if args.get("ignore_case"):
            cmd.append("-i")
        if args.get("glob"):
            cmd += ["--glob", str(args["glob"])]
        if mode == "files":
            cmd.append("--files-with-matches")
        elif mode == "count":
            cmd.append("--count")
        else:
            cmd.append("--line-number")
            if args.get("context"):
                cmd += ["-C", str(int(args["context"]))]
        cmd += ["--", pattern, str(target)]
        proc = subprocess.run(cmd, cwd=str(ctx.cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if proc.returncode == 2 and proc.stderr:
            raise ToolError(proc.stderr.decode("utf-8", "replace").strip()[:500])
        out = proc.stdout.decode("utf-8", "replace").splitlines()
        cwd = str(ctx.cwd) + os.sep
        return [l[len(cwd):] if l.startswith(cwd) else l for l in out]

    def _python(self, pattern: str, target: Path, args: Dict[str, Any], mode: str,
                ctx: ToolContext) -> List[str]:
        try:
            regex = re.compile(pattern, re.IGNORECASE if args.get("ignore_case") else 0)
        except re.error as error:
            raise ToolError(f"bad regular expression: {error}")
        file_filter = glob_to_regex(args["glob"]) if args.get("glob") else None
        files = [target] if target.is_file() else walk_files(target)
        context = int(args.get("context") or 0)
        out: List[str] = []
        for file in files:
            if file_filter and not (file_filter.match(file.name) or
                                    file_filter.match(file.as_posix())):
                continue
            try:
                data = file.read_bytes()
            except OSError:
                continue
            if b"\x00" in data[:4096]:
                continue
            lines = data.decode("utf-8", "replace").splitlines()
            hits = [i for i, line in enumerate(lines) if regex.search(line)]
            if not hits:
                continue
            name = ctx.display_path(file)
            if mode == "files":
                out.append(name)
            elif mode == "count":
                out.append(f"{name}:{len(hits)}")
            else:
                shown = set()
                for i in hits:
                    for j in range(max(0, i - context), min(len(lines), i + context + 1)):
                        if j not in shown:
                            shown.add(j)
                            sep = ":" if j == i or j in hits else "-"
                            out.append(f"{name}{sep}{j + 1}{sep}{lines[j]}")
        return out


class ListDir(Tool):
    name = "list_dir"
    kind = "read"
    description = "List a folder's entries (folders first). depth 2 also lists one level below."
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "folder (default: working directory)"},
            "depth": {"type": "integer", "description": "1 (default) or 2"},
        },
    }

    def run(self, args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
        root = ctx.resolve(args.get("path") or ".")
        if not root.is_dir():
            raise ToolError(f"not a directory: {ctx.display_path(root)}")
        depth = 2 if int(args.get("depth") or 1) >= 2 else 1
        lines: List[str] = [f"{root}{os.sep}"]
        count = 0

        def listing(folder: Path, indent: str, level: int) -> None:
            nonlocal count
            try:
                entries = sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            except OSError as error:
                lines.append(f"{indent}[cannot list: {error}]")
                return
            for entry in entries:
                if count >= 500:
                    return
                count += 1
                if entry.is_dir():
                    if entry.name in IGNORED_DIRS:
                        lines.append(f"{indent}{entry.name}/ (skipped)")
                        continue
                    lines.append(f"{indent}{entry.name}/")
                    if level < depth:
                        listing(entry, indent + "  ", level + 1)
                else:
                    try:
                        size = entry.stat().st_size
                    except OSError:
                        size = 0
                    lines.append(f"{indent}{entry.name} ({_human(size)})")

        listing(root, "  ", 1)
        if count >= 500:
            lines.append("  ... (truncated at 500 entries)")
        return ToolResult("\n".join(lines), f"Listed {count} entries")


def _human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"
