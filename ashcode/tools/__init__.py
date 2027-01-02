"""The tools AshCode gives the model."""

from __future__ import annotations

from typing import Dict, List

from .base import Tool, ToolContext, ToolError, ToolResult, truncate
from .files import EditFile, ReadFile, WriteFile
from .search import Glob, Grep, ListDir
from .shell import Bash
from .todo import TodoWrite
from .web import WebFetch


def default_tools(python: bool = False, search: bool = False) -> List[Tool]:
    tools: List[Tool] = [ReadFile(), WriteFile(), EditFile(), Bash(), Glob(), Grep(), ListDir(),
                         WebFetch(), TodoWrite()]
    if search:
        from .semantic import SearchCode
        tools.insert(4, SearchCode())
    if python:
        from .repl import Python
        tools.append(Python())
    return tools


class ToolRegistry:
    def __init__(self, tools: List[Tool]):
        self.tools: Dict[str, Tool] = {t.name: t for t in tools}
        # Names local models tend to use for the same tools.
        self.aliases = {
            "read": "read_file", "cat": "read_file", "view": "read_file", "open_file": "read_file",
            "write": "write_file", "create_file": "write_file",
            "edit": "edit_file", "str_replace": "edit_file", "replace": "edit_file",
            "multi_edit": "edit_file", "str_replace_editor": "edit_file",
            "shell": "bash", "terminal": "bash", "run": "bash", "run_command": "bash",
            "execute": "bash", "exec": "bash", "powershell": "bash", "cmd": "bash",
            "find": "glob", "find_files": "glob", "search": "grep", "search_files": "grep",
            "semantic_search": "search_code", "codebase_search": "search_code", "code_search": "search_code",
            "ls": "list_dir", "list": "list_dir", "list_files": "list_dir",
            "fetch": "web_fetch", "todo": "todo_write", "todowrite": "todo_write",
            "repl": "python", "python_repl": "python", "ipython": "python", "code_interpreter": "python",
        }

    def get(self, name: str):
        key = (name or "").strip()
        if key in self.tools:
            return self.tools[key]
        lowered = key.lower()
        return self.tools.get(self.aliases.get(lowered, lowered))

    def schemas(self) -> List[dict]:
        return [t.schema() for t in self.tools.values()]

    def names(self) -> List[str]:
        return list(self.tools)


__all__ = ["Tool", "ToolContext", "ToolError", "ToolResult", "ToolRegistry", "default_tools", "truncate"]
