"""search_code: find code by meaning and keywords (Ash-Sense)."""

from __future__ import annotations

from typing import Any, Dict, Optional

from .base import Tool, ToolContext, ToolError, ToolResult


class SearchCode(Tool):
    name = "search_code"
    kind = "read"
    description = ("Find the code most relevant to a question in plain words or identifiers (\"where is the "
                   "retry backoff set\", \"parse_config\"). Ranks code chunks by meaning and keywords and returns "
                   "path:lines with a short snippet; read_file the best hits. Use it first in an unfamiliar "
                   "repository; use grep for exact text.")
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "k": {"type": "integer", "description": "results (default 8)"},
            "path": {"type": "string", "description": "only under this folder"},
            "glob": {"type": "string", "description": "only files matching, e.g. '*.py'"},
        },
        "required": ["query"],
    }

    def primary_arg(self, args: Dict[str, Any]) -> str:
        return str(args.get("query", ""))

    def run(self, args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
        query = str(args.get("query") or "").strip()
        if not query:
            raise ToolError("query is required")
        index = getattr(ctx, "code_index", None)
        if index is None:
            make = getattr(ctx, "make_code_index", None)
            if make is None:
                raise ToolError("code search is turned off (settings: sense.enabled)")
            index = ctx.code_index = make()
        stats = index.refresh()
        k = max(1, min(25, int(args.get("k") or 8)))
        hits = index.search(query, k=k, path_prefix=str(args.get("path") or ""), glob=str(args.get("glob") or ""))
        mode = "meaning + keywords" if index.embedder and index.embedder.available() else "keywords only"
        if not hits:
            return ToolResult(f"No matches ({stats['files']} files indexed, {mode}).", "No matches")
        blocks = [f"{h['path']}:{h['start']}-{h['end']}\n{index.snippet(h, query)}" for h in hits]
        body = f"[{len(hits)} best of {stats['files']} files, ranked by {mode}]\n\n" + "\n\n".join(blocks)
        return ToolResult(body, f"{len(hits)} results ({mode})")
