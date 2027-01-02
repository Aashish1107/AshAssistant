"""What the model may do without asking.

Modes:
  default       read-only tools run freely; edits, commands and fetches ask first
  accept-edits  edits inside the project run freely; commands still ask
  plan          read-only: nothing is changed, the model investigates and proposes
  yolo          everything runs without asking (use in a sandbox or a throwaway copy)

Rules (settings "permissions": {"allow": [...], "deny": [...]}):
  "bash"                      every command
  "bash(git status)"          exactly that command
  "bash(npm run test:*)"      commands starting with "npm run test"
  "edit_file(src/**)"         edits under src/ (paths relative to the project root)
  "web_fetch(domain:python.org)"
"""

from __future__ import annotations

import re
import shlex
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from .tools.base import Tool, ToolContext
from .tools.search import glob_to_regex

# Commands that only look at things. Allowed without asking when the command
# line has no chaining, redirection or substitution.
SAFE_PREFIXES = (
    "pwd", "ls", "dir", "tree", "echo", "whoami", "hostname", "date", "which", "where", "type",
    "cat", "head", "tail", "wc", "file", "stat", "du", "df", "uname", "env", "printenv",
    "git status", "git diff", "git log", "git show", "git branch", "git remote", "git rev-parse",
    "git ls-files", "git blame", "git describe", "git tag",
    "python --version", "python3 --version", "py --version", "node --version", "npm --version",
    "pip list", "pip show", "pip --version", "cargo --version", "go version", "rustc --version",
    "get-childitem", "get-content", "get-location", "get-item", "test-path", "select-string",
)
CHAIN = re.compile(r"[;&|<>`\n]|\$\(|\$\{")

TWO_WORD = {"git", "npm", "pnpm", "yarn", "cargo", "go", "pip", "pip3", "docker", "make", "uv",
            "dotnet", "poetry", "kubectl", "npx", "bun", "deno", "mvn", "gradle", "python", "python3", "py"}


def is_safe_command(command: str) -> bool:
    cmd = command.strip()
    if not cmd or CHAIN.search(cmd):
        return False
    low = re.sub(r"\s+", " ", cmd.lower())
    return any(low == p or low.startswith(p + " ") for p in SAFE_PREFIXES)


def suggest_bash_rule(command: str) -> str:
    try:
        words = shlex.split(command, posix=True)
    except ValueError:
        words = command.split()
    if not words:
        return "bash"
    prefix = words[:2] if words[0] in TWO_WORD and len(words) > 1 else words[:1]
    if prefix[0] in ("python", "python3", "py") and len(words) > 2 and words[1] == "-m":
        prefix = words[:3]
    return f"bash({' '.join(prefix)}:*)"


def _parse_rule(rule: str) -> Tuple[str, Optional[str]]:
    match = re.match(r"^\s*([\w\-]+)\s*(?:\((.*)\))?\s*$", rule, re.S)
    if not match:
        return rule.strip(), None
    return match.group(1), match.group(2)


def rule_matches(rule: str, tool: Tool, args: Dict[str, Any], ctx: ToolContext) -> bool:
    name, spec = _parse_rule(rule)
    if name != tool.name:
        return False
    if spec is None or spec.strip() in ("", "*"):
        return True
    spec = spec.strip()
    if tool.kind == "exec":
        command = re.sub(r"\s+", " ", str(args.get("command", "")).strip())
        if spec.endswith(":*"):
            prefix = spec[:-2].strip()
            return command == prefix or command.startswith(prefix + " ")
        if spec.endswith("*"):
            return command.startswith(spec[:-1])
        return command == spec
    if tool.kind == "network":
        host = urlparse(str(args.get("url", ""))).hostname or ""
        if spec.startswith("domain:"):
            domain = spec[len("domain:"):].lower()
            return host == domain or host.endswith("." + domain)
        return str(args.get("url", "")).startswith(spec)
    path_arg = args.get("path") or args.get("file_path")
    if not path_arg:
        return False
    path = ctx.resolve(str(path_arg))
    try:
        rel = path.resolve().relative_to(ctx.project_root.resolve()).as_posix()
    except ValueError:
        rel = path.as_posix()
    return bool(glob_to_regex(spec).match(rel))


# The UI's answer to a permission question.
ASK_YES, ASK_ALWAYS, ASK_NO = "yes", "always", "no"
AskFn = Callable[[Tool, Dict[str, Any], Optional[str], str], Tuple[str, str]]


class Permissions:
    def __init__(self, mode: str, allow: List[str], deny: List[str],
                 on_always_rule: Optional[Callable[[str], None]] = None):
        self.mode = mode
        self.allow = list(allow)
        self.deny = list(deny)
        self.on_always_rule = on_always_rule

    def decide(self, tool: Tool, args: Dict[str, Any], ctx: ToolContext) -> Tuple[str, str]:
        """("allow" | "ask" | "deny", reason)."""
        for rule in self.deny:
            if rule_matches(rule, tool, args, ctx):
                return "deny", f"denied by the rule {rule!r}"
        if self.mode == "yolo":
            return "allow", ""
        if tool.kind == "read":
            return "allow", ""
        for rule in self.allow:
            if rule_matches(rule, tool, args, ctx):
                return "allow", ""
        safe = tool.kind == "exec" and is_safe_command(str(args.get("command", "")))
        if self.mode == "plan":
            if safe:
                return "allow", ""
            if tool.kind == "network":
                return "ask", ""
            return "deny", ("plan mode is read-only: investigate with read-only tools, then present "
                            "the plan to the user instead of changing anything")
        if tool.kind == "edit":
            path = ctx.resolve(str(args.get("path") or args.get("file_path") or "."))
            if self.mode == "accept-edits" and ctx.inside_project(path):
                return "allow", ""
            return "ask", ""
        if safe:
            return "allow", ""
        return "ask", ""

    def always_rule_for(self, tool: Tool, args: Dict[str, Any]) -> Optional[str]:
        """What "always allow" means for this call (None: switch to accept-edits)."""
        if tool.kind == "exec":
            return suggest_bash_rule(str(args.get("command", "")))
        if tool.kind == "network":
            host = urlparse(str(args.get("url", ""))).hostname
            return f"web_fetch(domain:{host})" if host else "web_fetch"
        return None

    def remember(self, tool: Tool, args: Dict[str, Any]) -> str:
        """Apply an "always" answer; returns a description for the user."""
        rule = self.always_rule_for(tool, args)
        if rule is None:
            self.mode = "accept-edits"
            return "edits are now accepted for this session (mode: accept-edits)"
        self.allow.append(rule)
        if self.on_always_rule:
            self.on_always_rule(rule)
        return f"saved the rule {rule} for this project (.ash/settings.local.json)"
