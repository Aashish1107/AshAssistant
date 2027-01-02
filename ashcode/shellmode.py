"""Is a line a shell command or a message for AshCode? Decided as you type, so no `!` is needed.

A line is a command when it starts with something you would run (a shell built-in, a PowerShell
cmdlet, a program on PATH, a path to a program) and does not read like a sentence. Words that are
both English and commands (make, find, type, start, code...) count as commands only with
command-like arguments: `make clean` runs, "make the total round to cents" goes to AshCode.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import sys
from typing import Callable, Dict, List, Optional

BUILTINS = {
    "cd", "chdir", "dir", "ls", "cls", "clear", "pwd", "echo", "copy", "cp", "move", "mv", "del", "erase", "rm",
    "rmdir", "rd", "mkdir", "md", "ren", "rename", "set", "setx", "which", "where", "cat", "type", "gci", "gc",
    "sl", "pushd", "popd", "touch", "chmod", "ni", "ri", "mi", "cpi", "sls", "start", "wsl", "tree", "more",
}
# English words that are also commands: commands only when followed by command-like arguments
AMBIGUOUS = {
    "make", "find", "sort", "more", "type", "start", "test", "time", "date", "where", "open", "tree", "less",
    "man", "kill", "run", "build", "check", "show", "list", "print", "read", "write", "go", "code", "say",
    "look", "see", "try", "add", "remove", "install", "update", "format", "clean", "new", "set", "get", "fix",
    "move", "copy", "rename", "touch", "cat", "watch", "compare", "diff", "patch", "merge", "split", "join",
    "paste", "cut", "head", "tail", "top", "who", "echo", "trace", "debug", "explain", "review", "do",
}
# First words that always start a message
MESSAGE_FIRST = {
    "what", "why", "how", "when", "which", "can", "could", "should", "would", "will", "is", "are", "does",
    "please", "hi", "hello", "hey", "thanks", "thank", "ok", "okay", "yes", "no", "tell", "describe",
    "create", "implement", "refactor", "improve", "optimize", "optimise", "rewrite", "summarize", "summarise",
    "i", "i'm", "im", "we", "let's", "lets", "it", "this", "that", "there", "the", "a", "an", "my", "our",
}
STOPWORDS = {
    "the", "a", "an", "to", "it", "its", "this", "that", "these", "those", "my", "me", "i", "you", "your", "for",
    "of", "in", "on", "with", "and", "or", "is", "are", "was", "be", "so", "please", "why", "how", "what",
    "when", "can", "could", "would", "should", "into", "from", "about", "all", "some", "any", "there", "here",
    "then", "than", "because", "if", "but", "not", "just", "also", "only", "we", "our", "us", "them", "they",
    "he", "she", "at", "by", "as", "way", "thing", "things", "make", "sure", "using", "use", "like",
}
SHELL_SYNTAX = re.compile(r"\|\s*\S|&&|\|\||(?<![=<])>>?|<\s*\S|;\s*\S|\$env:|\$\(|\$\w+|`\w|\*\.\w")
VERB_NOUN = re.compile(r"^[A-Z][a-z]+-[A-Z][A-Za-z]+$")          # Get-ChildItem, Select-String
IS_WINDOWS = sys.platform == "win32"

_which_cache: Dict[str, bool] = {}


def on_path(name: str, which: Callable[[str], Optional[str]] = shutil.which) -> bool:
    key = name.lower() if IS_WINDOWS else name
    if key not in _which_cache:
        try:
            _which_cache[key] = which(name) is not None
        except (OSError, ValueError):
            _which_cache[key] = False
    return _which_cache[key]


def _words(text: str) -> List[str]:
    try:
        return shlex.split(text, posix=not IS_WINDOWS)
    except ValueError:
        return text.split()


def _path_like(word: str) -> bool:
    return bool(re.match(r"^(?:\.{1,2}[\\/]|~[\\/]|[A-Za-z]:[\\/]|\\\\)", word)) or \
        word.lower().endswith((".exe", ".bat", ".cmd", ".ps1", ".sh", ".py", ".out")) and ("/" in word or "\\" in word)


def _arg_like(word: str, exists: Callable[[str], bool]) -> bool:
    if not word:
        return True
    if word.startswith("-") or (IS_WINDOWS and re.match(r"^/[A-Za-z?]", word)):
        return True
    if any(c in word for c in "./\\:*=@$%") or word.isdigit():
        return True
    try:
        return exists(word)
    except (OSError, ValueError):
        return False


def _plain_words(text: str) -> List[str]:
    """Words outside quotes that look like English (letters only)."""
    unquoted = re.sub(r"\"[^\"]*\"|'[^']*'", " ", text)
    return [w for w in re.findall(r"[A-Za-z']+", unquoted)]


def classify(text: str, which: Callable[[str], Optional[str]] = shutil.which,
             exists: Callable[[str], bool] = os.path.exists) -> str:
    """command | message | slash | memory | exit | help."""
    t = text.strip()
    if not t:
        return "message"
    if t.startswith("!"):
        return "command"
    if t.startswith("/"):
        first = t.split()[0]
        if first.count("/") > 1 and exists(first):        # /usr/bin/foo on POSIX
            return "command"
        return "slash"
    if t.startswith("#"):
        return "memory"
    low_all = t.lower()
    if low_all in ("exit", "quit"):
        return "exit"
    if low_all == "help":
        return "help"
    if t.endswith("?"):
        return "message"
    words = _words(t)
    if not words:
        return "message"
    first = words[0]
    low = first.lower()
    rest = words[1:]
    if low in MESSAGE_FIRST:
        return "message"
    shellish = bool(SHELL_SYNTAX.search(t))
    plain_rest = _plain_words(t)[1:]
    stop = sum(1 for w in plain_rest if w.lower() in STOPWORDS)
    sentence = stop >= 2 or (len(plain_rest) >= 5 and not shellish and
                             not any(_arg_like(w, exists) for w in rest))
    raw_first = t.split()[0]          # before shell-style unquoting, which can eat backslashes
    if _path_like(raw_first) or (("/" in raw_first or "\\" in raw_first) and exists(raw_first)):
        return "command"
    if VERB_NOUN.match(first):
        return "message" if sentence else "command"
    known = low in BUILTINS or on_path(first, which)
    if not known:
        return "message"
    if low in AMBIGUOUS:
        english = [w for w in rest if re.fullmatch(r"[A-Za-z']+", w) and not _arg_like(w, exists)]
        if sentence or len(english) > 1 or (english and english[0].lower() in STOPWORDS):
            return "message"
        return "command"
    return "message" if sentence else "command"


def prompt_glyph(shell_kind: str) -> str:
    return {"powershell": "PS>", "cmd": ">", "bash": "$", "sh": "$"}.get(shell_kind, "$")


# --------------------------------------------------------------------------
# programs that need the keyboard: AshCode hands the window over to them
# --------------------------------------------------------------------------

INTERACTIVE = {"vim", "vi", "nvim", "gvim", "nano", "micro", "emacs", "hx", "helix", "kak", "less", "most", "man",
               "top", "htop", "btop", "ssh", "telnet", "ftp", "sftp", "mysql", "psql", "sqlite3", "mongosh",
               "redis-cli", "gdb", "lldb", "ipython", "irb", "ghci", "tig", "lazygit", "fzf", "ncdu", "mc", "vifm",
               "ranger", "nnn", "tmux", "screen", "edit"}
SHELLS = {"powershell", "pwsh", "cmd", "bash", "zsh", "sh", "fish", "wsl", "nu"}
REPLS = {"python", "python3", "py", "node", "lua", "julia", "deno", "bun", "ruby", "php", "r", "scala", "clojure"}
SHELL_COMMAND_FLAGS = {"-c", "-command", "-file", "-encodedcommand", "-f", "/c", "-e", "--command", "--exec"}
DB_COMMAND_FLAGS = {"-c", "-e", "--command", "--execute", "-batch", "-cmd", "--eval", "-f", "--file"}


def _exe(word: str) -> str:
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def is_interactive(command: str) -> bool:
    """Does this command need the keyboard (an editor, a REPL, a password prompt)?"""
    words = _words(command.strip())
    if not words:
        return False
    first, args = _exe(words[0]), words[1:]
    flags = [a for a in args if a.startswith("-") or (IS_WINDOWS and a.startswith("/"))]
    lower = [a.lower() for a in args]
    if first in SHELLS:
        if first == "cmd" and "/k" in lower:
            return True
        return all(a.startswith(("-", "/")) for a in args) and not any(a in SHELL_COMMAND_FLAGS for a in lower)
    if first in ("mysql", "psql", "sqlite3", "mongosh", "redis-cli"):
        return not any(a in DB_COMMAND_FLAGS for a in lower) and not (first == "sqlite3" and len(args) >= 2)
    if first in INTERACTIVE:
        return True
    if first in REPLS:
        if "-i" in lower or ("-a" in lower and first == "php"):
            return True
        positional = [a for a in args if not a.startswith("-")]
        if first == "py":
            positional = [a for a in positional if not re.fullmatch(r"-?\d(\.\d+)?", a)]
        return not positional and not any(a in ("-c", "-m", "-e", "--eval", "-p", "--print") for a in lower)
    if first == "git" and args:
        sub = next((a for a in args if not a.startswith("-")), "")
        rest = args[args.index(sub) + 1:] if sub in args else []
        rlow = [a.lower() for a in rest]
        if sub == "commit":
            gives_message = any(a in ("-m", "--message", "-f", "--file", "--no-edit", "-c", "--reuse-message")
                                or a.startswith(("--message=", "--file=", "--fixup", "--squash=")) or
                                (re.fullmatch(r"-[a-z]*m[a-z]*", a) is not None) for a in rlow)
            return not gives_message
        if sub == "rebase":
            return any(a in ("-i", "--interactive", "--continue", "--edit-todo") for a in rlow)
        if sub in ("add", "checkout", "reset", "stash", "restore", "commit"):
            return any(a in ("-p", "--patch", "-i", "--interactive") for a in rlow)
        if sub == "tag":
            return any(a in ("-a", "-s", "--annotate") for a in rlow) and not any(a in ("-m", "-f") for a in rlow)
        return False
    if first in ("npm", "yarn", "pnpm") and "init" in lower:
        return not any(a in ("-y", "--yes") for a in lower)
    if first in ("docker", "podman", "kubectl"):
        return any(a in ("-it", "-ti", "--interactive") or re.fullmatch(r"-[a-z]*i[a-z]*t[a-z]*|-[a-z]*t[a-z]*i[a-z]*", a)
                   is not None for a in lower)
    return False
