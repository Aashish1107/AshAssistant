"""The system prompt.

Kept short on purpose: a local model reads (prefills) the whole prompt before
its first word, at tens of tokens a second on a CPU. The prompt is also kept
byte-identical across turns so the server's KV prefix cache (colibri reuses it)
only has to read what is new.
"""

from __future__ import annotations

import datetime
import json
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

MEMORY_FILES = ("ASH.md", "AGENTS.md", "CLAUDE.md")

BASE_PROMPT = """You are AshCode, a coding agent running in the user's terminal on their own PC. You help with software engineering: fixing bugs, adding features, refactoring, explaining code, running builds and tests.

# How to work
- Be concise and direct. Answer in plain text (Markdown is fine). No preamble, no flattery.
- Use the tools to look before you answer: find files with glob/grep, read them with read_file. Never guess at code you have not read.
- Change code with edit_file (exact, unique old_string copied from read_file output, without the line-number prefix) or write_file for new files. Keep changes minimal and match the existing style. Do not add comments explaining your change.
- After a change, verify it when you can: run the tests, the build or the script with bash.
- For a task with several steps, keep a plan with todo_write and update it as you go.
- When a tool fails, read the error, fix the cause and retry; do not repeat the same failing call.
- Never run destructive commands (rm -rf, git reset --hard, force push, dropping data) unless the user asked. Do not commit or push unless asked.
- Do not invent URLs, APIs or file contents. If something is unclear and matters, ask the user.
- When done, say briefly what you changed and how you verified it. Refer to code as path:line."""

TEXT_TOOLS_PROMPT = """# Tools
You can call these tools. To call one, write a block exactly like this (one block per call, JSON arguments):
<tool_call>
{{"name": "read_file", "arguments": {{"path": "src/main.py"}}}}
</tool_call>
After your tool calls, stop and wait: the results come back in the next message inside <tool_response> blocks. Only write a final answer without tool calls when the task is done.

Available tools (JSON schema):
{schemas}"""


def _git_info(cwd: Path) -> str:
    try:
        branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(cwd),
                                capture_output=True, text=True, timeout=5)
        if branch.returncode != 0:
            return "no"
        status = subprocess.run(["git", "status", "--short"], cwd=str(cwd),
                                capture_output=True, text=True, timeout=5)
        changed = len([l for l in status.stdout.splitlines() if l.strip()])
        return f"yes (branch {branch.stdout.strip()}, {changed} changed files)"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def load_memory(project_root: Path, home: Path) -> List[Dict[str, str]]:
    """Project instructions: ~/.ashcode/ASH.md, then the project's ASH.md (or AGENTS.md / CLAUDE.md)."""
    found = []
    user_file = home / "ASH.md"
    if user_file.is_file():
        found.append({"path": str(user_file), "text": user_file.read_text("utf-8", "replace")})
    for name in MEMORY_FILES:
        f = project_root / name
        if f.is_file():
            found.append({"path": str(f), "text": f.read_text("utf-8", "replace")})
            break
    local = project_root / "ASH.local.md"
    if local.is_file():
        found.append({"path": str(local), "text": local.read_text("utf-8", "replace")})
    return found


PYTHON_HINT = ("- For inputs too large to read whole (big logs, many files, long command output), use the "
               "python tool: load or slice them with code, analyze pieces in parallel with llm_batch, then "
               "aggregate. Outputs too long for the conversation are stored there as variables (out_1, ...).")


def build_system_prompt(cwd: Path, project_root: Path, home: Path, shell_kind: str,
                        model: str, text_tools: Optional[List[Dict[str, Any]]] = None,
                        python_tool: bool = False, where: str = "") -> str:
    os_name = {"win32": "Windows", "darwin": "macOS"}.get(sys.platform, platform.system() or sys.platform)
    env = [
        "# Environment",
        f"- Working directory: {cwd}",
        f"- Project root: {project_root}",
        f"- Git repository: {_git_info(cwd)}",
        f"- OS: {os_name} {platform.release()}; shell for the bash tool: {shell_kind}",
        f"- Today's date: {datetime.date.today().isoformat()}",
        f"- Model: {model or 'local model'}" + (f" ({where})" if where else " (running on this PC)"),
    ]
    parts = [BASE_PROMPT + ("\n" + PYTHON_HINT if python_tool else ""), "\n".join(env)]
    for memory in load_memory(project_root, home):
        text = memory["text"].strip()
        if text:
            if len(text) > 12000:
                text = text[:12000] + "\n...[truncated]"
            parts.append(f"# Project instructions from {memory['path']}\n{text}")
    try:
        from .rules import active, prompt_section
        section = prompt_section(active(project_root, home))
        if section:
            parts.append(section)
    except Exception:   # a broken rules file never stops AshCode
        pass
    if text_tools:
        compact = json.dumps([t["function"] for t in text_tools], separators=(",", ":"))
        parts.append(TEXT_TOOLS_PROMPT.format(schemas=compact))
    return "\n\n".join(parts)


INIT_PROMPT = """Analyze this codebase and create an ASH.md file in the project root. It will be given to future AshCode sessions as instructions. Include:
1. The commands to build, lint and run the tests (and a single test).
2. The high-level architecture: the parts that need reading several files to understand.
3. Conventions that are not obvious (style, naming, error handling) found in the code.
Be concise (under 60 lines), do not list every file, do not invent information. If ASH.md already exists, improve it instead. Start by looking at README files, build files and the folder structure."""

COMPACT_PROMPT = """Summarize our conversation so far so the work can continue from the summary alone. Include:
- the user's requests and goals, in their own words where it matters;
- what was done: files read and changed (with paths), commands run and their results;
- key facts learned about the code (names, signatures, decisions, errors and their fixes);
- what is still pending and the immediate next step.
Write it as a compact structured summary. Do not call tools."""
