"""read_file, write_file, edit_file."""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any, Dict, List, Optional

from .base import Tool, ToolContext, ToolError, ToolResult

MAX_LINES = 2000
MAX_LINE_CHARS = 2000


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    if b"\x00" in data[:8192]:
        raise ToolError(f"{path.name} looks like a binary file")
    for encoding in ("utf-8", "utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _newline_of(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def make_diff(old: str, new: str, name: str, context: int = 3) -> str:
    lines = difflib.unified_diff(old.splitlines(), new.splitlines(),
                                 fromfile=f"a/{name}", tofile=f"b/{name}",
                                 lineterm="", n=context)
    return "\n".join(lines)


def _diff_stats(diff: str) -> str:
    added = sum(1 for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))
    removed = sum(1 for l in diff.splitlines() if l.startswith("-") and not l.startswith("---"))
    return f"+{added} -{removed}"


class ReadFile(Tool):
    name = "read_file"
    kind = "read"
    description = ("Read a text file. Returns numbered lines (cat -n style). Use offset/limit "
                   "for big files. Always read a file before editing it.")
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "file path, absolute or relative to the working directory"},
            "offset": {"type": "integer", "description": "first line to read, 1-based"},
            "limit": {"type": "integer", "description": f"number of lines (default {MAX_LINES})"},
        },
        "required": ["path"],
    }

    def run(self, args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
        path = ctx.resolve(args.get("path") or args.get("file_path", ""))
        if path.is_dir():
            raise ToolError(f"{ctx.display_path(path)} is a directory; use list_dir")
        if not path.exists():
            raise ToolError(f"no such file: {ctx.display_path(path)}")
        text = _read_text(path)
        lines = text.splitlines()
        offset = max(1, int(args.get("offset") or 1))
        limit = max(1, int(args.get("limit") or MAX_LINES))
        chunk = lines[offset - 1: offset - 1 + limit]
        ctx.note_read(path)
        if not lines:
            return ToolResult("(empty file)", f"Read {ctx.display_path(path)} (empty)")
        width = len(str(offset + len(chunk)))
        out = []
        for number, line in enumerate(chunk, start=offset):
            if len(line) > MAX_LINE_CHARS:
                line = line[:MAX_LINE_CHARS] + " ...[line truncated]"
            out.append(f"{number:>{width}}\t{line}")
        body = "\n".join(out)
        end = offset + len(chunk) - 1
        if end < len(lines):
            body += f"\n\n[showing lines {offset}-{end} of {len(lines)}; pass offset={end + 1} to continue]"
        return ToolResult(body, f"Read {len(chunk)} lines from {ctx.display_path(path)}")


class WriteFile(Tool):
    name = "write_file"
    kind = "edit"
    description = ("Create a file or replace its whole content. For changes to an existing "
                   "file prefer edit_file. An existing file must be read first.")
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string", "description": "the complete new content"},
        },
        "required": ["path", "content"],
    }

    def preview(self, args: Dict[str, Any], ctx: ToolContext) -> Optional[str]:
        path = ctx.resolve(args.get("path", ""))
        new = args.get("content", "")
        if path.exists() and path.is_file():
            try:
                return make_diff(_read_text(path), new, ctx.display_path(path))
            except (ToolError, OSError):
                return None
        lines = new.splitlines()
        shown = "\n".join("+" + l for l in lines[:40])
        if len(lines) > 40:
            shown += f"\n... ({len(lines) - 40} more lines)"
        return f"new file {ctx.display_path(path)}\n{shown}"

    def run(self, args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
        path = ctx.resolve(args.get("path") or args.get("file_path", ""))
        content = args.get("content")
        if content is None:
            raise ToolError("content is required")
        if path.is_dir():
            raise ToolError(f"{ctx.display_path(path)} is a directory")
        ctx.check_fresh(path)
        old = _read_text(path) if path.exists() else None
        if old is not None and "\r\n" in old and "\r\n" not in content:
            content = content.replace("\n", "\r\n")
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        ctx.note_read(path)
        name = ctx.display_path(path)
        if old is None:
            n = len(content.splitlines())
            return ToolResult(f"Created {name} ({n} lines).", f"Created {name} ({n} lines)")
        diff = make_diff(old, content, name)
        return ToolResult(f"Wrote {name}.", f"Wrote {name} ({_diff_stats(diff)})", display=diff)


class EditFile(Tool):
    name = "edit_file"
    kind = "edit"
    description = ("Replace exact text in a file. old_string must match the file exactly "
                   "(whitespace included) and be unique unless replace_all is true. For several "
                   "changes in one file pass `edits`: a list of {old_string, new_string}.")
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "old_string": {"type": "string", "description": "exact text to replace"},
            "new_string": {"type": "string", "description": "replacement text"},
            "replace_all": {"type": "boolean", "description": "replace every occurrence"},
            "edits": {"type": "array", "description": "several replacements, applied in order",
                      "items": {"type": "object", "properties": {
                          "old_string": {"type": "string"}, "new_string": {"type": "string"},
                          "replace_all": {"type": "boolean"}}}},
        },
        "required": ["path"],
    }

    @staticmethod
    def _edits(args: Dict[str, Any]) -> List[Dict[str, Any]]:
        edits = args.get("edits")
        if isinstance(edits, list) and edits:
            return edits
        if "old_string" not in args:
            raise ToolError("old_string and new_string are required (or a list in `edits`)")
        return [{"old_string": args.get("old_string", ""), "new_string": args.get("new_string", ""),
                 "replace_all": args.get("replace_all", False)}]

    def _apply(self, text: str, edits: List[Dict[str, Any]], name: str) -> str:
        for number, edit in enumerate(edits, start=1):
            old = edit.get("old_string", "")
            new = edit.get("new_string", "")
            where = f" (edit {number})" if len(edits) > 1 else ""
            if old == "":
                if text == "":
                    text = new
                    continue
                raise ToolError(f"old_string is empty{where}; to rewrite the file use write_file")
            if old == new:
                raise ToolError(f"old_string and new_string are the same{where}")
            count = text.count(old)
            if count == 0:
                # Tolerate a CRLF file edited with LF strings.
                if "\r\n" in text and text.count(old.replace("\n", "\r\n")):
                    old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
                    count = text.count(old)
                else:
                    hint = _closest_hint(text, old)
                    raise ToolError(f"old_string not found in {name}{where}.{hint} "
                                    "Read the file again and copy the text exactly.")
            if count > 1 and not edit.get("replace_all"):
                raise ToolError(f"old_string occurs {count} times in {name}{where}; add surrounding "
                                "lines to make it unique, or set replace_all")
            text = text.replace(old, new) if edit.get("replace_all") else text.replace(old, new, 1)
        return text

    def preview(self, args: Dict[str, Any], ctx: ToolContext) -> Optional[str]:
        try:
            path = ctx.resolve(args.get("path", ""))
            old = _read_text(path)
            new = self._apply(old, self._edits(args), ctx.display_path(path))
            return make_diff(old, new, ctx.display_path(path))
        except (ToolError, OSError):
            return None

    def run(self, args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
        path = ctx.resolve(args.get("path") or args.get("file_path", ""))
        name = ctx.display_path(path)
        edits = self._edits(args)
        if not path.exists():
            if len(edits) == 1 and edits[0].get("old_string", "") == "":
                return WriteFile().run({"path": str(path), "content": edits[0].get("new_string", "")}, ctx)
            raise ToolError(f"no such file: {name}")
        ctx.check_fresh(path)
        old = _read_text(path)
        new = self._apply(old, edits, name)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(new)
        ctx.note_read(path)
        diff = make_diff(old, new, name)
        return ToolResult(f"Edited {name}.", f"Edited {name} ({_diff_stats(diff)})", display=diff)


def _closest_hint(text: str, needle: str) -> str:
    first = next((l.strip() for l in needle.splitlines() if l.strip()), "")
    if not first:
        return ""
    lines = text.splitlines()
    match = difflib.get_close_matches(first, [l.strip() for l in lines], n=1, cutoff=0.6)
    if not match:
        return ""
    for number, line in enumerate(lines, start=1):
        if line.strip() == match[0]:
            return f" The closest line is {number}: {line.strip()[:120]!r}."
    return ""
