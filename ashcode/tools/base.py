"""Tool plumbing: the base class, the shared context and results."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


class ToolError(Exception):
    """A failure the model should see and recover from (bad path, no match...)."""


@dataclass
class ToolResult:
    output: str                      # what goes back to the model
    summary: str = ""                # one line for the terminal
    is_error: bool = False
    display: Optional[str] = None    # optional extra block for the terminal (a diff)


@dataclass
class ToolContext:
    cwd: Path
    project_root: Path
    output_limit: int = 30000
    shell: str = "auto"
    # path -> mtime when the model last read (or wrote) it: an edit of a file the
    # model never read, or that changed on disk since, is refused.
    read_files: Dict[str, float] = field(default_factory=dict)
    todos: List[Dict[str, Any]] = field(default_factory=list)
    # Ash-Context (RLM): the session's Python REPL, its per-request limits and the
    # tokens its sub-calls used.
    repl: Any = None
    python_calls: int = 0
    rlm_max_iterations: int = 20
    rlm_print_limit: int = 8000
    subcall_usage: Dict[str, int] = field(default_factory=lambda: {"prompt_tokens": 0, "completion_tokens": 0})
    # Ash-Sense: the code index search_code uses, built on first use by make_code_index.
    code_index: Any = None
    make_code_index: Any = None

    def resolve(self, path: str) -> Path:
        if not path:
            raise ToolError("a path is required")
        p = Path(os.path.expandvars(os.path.expanduser(str(path))))
        if not p.is_absolute():
            p = self.cwd / p
        return Path(os.path.normpath(str(p)))

    def inside_project(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.project_root.resolve())
            return True
        except ValueError:
            return False

    def display_path(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self.cwd.resolve()))
        except ValueError:
            return str(path)

    def note_read(self, path: Path) -> None:
        try:
            self.read_files[str(path.resolve())] = path.stat().st_mtime
        except OSError:
            pass

    def check_fresh(self, path: Path) -> None:
        """Refuse to overwrite a file the model has not read, or that changed since."""
        if not path.exists():
            return
        key = str(path.resolve())
        if key not in self.read_files:
            raise ToolError(f"read {self.display_path(path)} with read_file before changing it")
        if path.stat().st_mtime > self.read_files[key] + 1e-6:
            raise ToolError(f"{self.display_path(path)} changed on disk since it was read; read it again")


def truncate(text: str, limit: int) -> str:
    """Keep the head and the tail of a long output."""
    if limit <= 0 or len(text) <= limit:
        return text
    head = int(limit * 0.6)
    tail = limit - head
    cut = len(text) - head - tail
    return f"{text[:head]}\n\n... [{cut} characters omitted] ...\n\n{text[-tail:]}"


class Tool:
    name: str = ""
    description: str = ""
    parameters: Dict[str, Any] = {"type": "object", "properties": {}}
    # read: never changes anything; edit: changes files; exec: runs commands;
    # network: reaches the internet.
    kind: str = "read"

    def schema(self) -> Dict[str, Any]:
        return {"type": "function",
                "function": {"name": self.name, "description": self.description,
                             "parameters": self.parameters}}

    def primary_arg(self, args: Dict[str, Any]) -> str:
        """The argument permission rules match against."""
        for key in ("command", "path", "file_path", "url", "pattern"):
            if args.get(key):
                return str(args[key])
        return ""

    def label(self, args: Dict[str, Any]) -> str:
        """How a call is shown: name(primary argument)."""
        arg = self.primary_arg(args).replace("\n", " ")
        if len(arg) > 90:
            arg = arg[:87] + "..."
        return f"{self.name}({arg})"

    def preview(self, args: Dict[str, Any], ctx: ToolContext) -> Optional[str]:
        """What the permission prompt shows before running (a diff, a command)."""
        return None

    def run(self, args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
        raise NotImplementedError
