"""todo_write: the model's visible plan for multi-step work."""

from __future__ import annotations

from typing import Any, Dict, List

from .base import Tool, ToolContext, ToolError, ToolResult

MARKS = {"pending": "[ ]", "in_progress": "[~]", "completed": "[x]"}


def render_todos(todos: List[Dict[str, Any]]) -> str:
    return "\n".join(f"{MARKS.get(t.get('status'), '[ ]')} {t.get('content', '')}" for t in todos)


class TodoWrite(Tool):
    name = "todo_write"
    kind = "read"
    description = ("Record the plan for a multi-step task as a todo list (replaces the previous "
                   "list). Keep exactly one item in_progress while working; mark items completed "
                   "as soon as they are done. Skip it for single-step requests.")
    parameters = {
        "type": "object",
        "properties": {
            "todos": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string"},
                        "status": {"type": "string", "enum": ["pending", "in_progress", "completed"]},
                    },
                    "required": ["content", "status"],
                },
            }
        },
        "required": ["todos"],
    }

    def primary_arg(self, args: Dict[str, Any]) -> str:
        todos = args.get("todos") or []
        done = sum(1 for t in todos if isinstance(t, dict) and t.get("status") == "completed")
        return f"{done}/{len(todos)} done"

    def run(self, args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
        todos = args.get("todos")
        if not isinstance(todos, list):
            raise ToolError("todos must be a list of {content, status}")
        clean = []
        for item in todos:
            if isinstance(item, str):
                item = {"content": item, "status": "pending"}
            if not isinstance(item, dict) or not item.get("content"):
                continue
            status = item.get("status", "pending")
            if status not in MARKS:
                status = "pending"
            clean.append({"content": str(item["content"]), "status": status})
        ctx.todos = clean
        rendered = render_todos(clean)
        return ToolResult("Todo list updated:\n" + rendered, f"{len(clean)} todos", display=rendered)
