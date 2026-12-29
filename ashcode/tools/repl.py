"""python: Ash-Context, a persistent Python REPL with llm_query / llm_batch.

The technique is from "Recursive Language Models" (arXiv 2512.24601): an input
too large to read whole stays in a variable; the model writes code to search,
slice and transform it, and sends pieces to itself with llm_query/llm_batch.
Each model call then needs only a small context, which is what costs time on a
local machine (prefill and KV cache), and on colibri a batch of sub-calls is
decoded together on separate KV slots, so one expert read serves all of them.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from .base import Tool, ToolContext, ToolError, ToolResult, truncate

WORKER = Path(__file__).with_name("_repl_worker.py")


class REPLError(Exception):
    pass


class PythonREPL:
    """One worker process per AshCode session; variables persist between calls."""

    def __init__(self, cwd: Path, config: Dict[str, Any]):
        self.cwd = cwd
        self.config = dict(config)
        self.proc: Optional[subprocess.Popen] = None
        self._replies: "queue.Queue" = queue.Queue()
        self._next = 0
        self._stored = 0
        self.restarts = 0

    # ---- process -------------------------------------------------------
    def start(self) -> None:
        if self.proc and self.proc.poll() is None:
            return
        env = dict(os.environ)
        env["ASH_REPL_CONFIG"] = json.dumps(self.config)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        kwargs: Dict[str, Any] = dict(cwd=str(self.cwd), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, env=env)
        if sys.platform == "win32":
            kwargs["creationflags"] = 0x00000200 | 0x08000000
        else:
            kwargs["start_new_session"] = True
        self.proc = subprocess.Popen([sys.executable, "-u", str(WORKER)], **kwargs)
        self._replies = queue.Queue()
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        threading.Thread(target=self._drain, args=(self.proc,), daemon=True).start()

    def _read(self, proc: subprocess.Popen) -> None:
        assert proc.stdout
        for raw in proc.stdout:
            try:
                self._replies.put(json.loads(raw.decode("utf-8", "replace")))
            except ValueError:
                continue
        self._replies.put(None)

    @staticmethod
    def _drain(proc: subprocess.Popen) -> None:
        assert proc.stderr
        for _ in proc.stderr:      # child processes' output; discard, it must not block
            pass

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                if sys.platform == "win32":
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    import signal
                    os.killpg(self.proc.pid, signal.SIGKILL)
            except Exception:
                self.proc.kill()
        if self.proc is not None:
            try:
                self.proc.wait(timeout=5)
            except Exception:
                pass
            for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                try:
                    if stream:
                        stream.close()
                except Exception:
                    pass
        self.proc = None

    def request(self, msg: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        self.start()
        assert self.proc and self.proc.stdin
        self._next += 1
        msg = dict(msg, id=self._next)
        try:
            self.proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            self.stop()
            raise REPLError("the Python REPL had stopped; it was restarted and its variables are gone")
        while True:
            try:
                reply = self._replies.get(timeout=timeout)
            except queue.Empty:
                self.stop()
                self.restarts += 1
                raise REPLError(f"the code ran longer than {timeout:.0f}s; the REPL was restarted "
                                "and its variables are gone")
            if reply is None:
                self.stop()
                self.restarts += 1
                raise REPLError("the Python REPL crashed; it was restarted and its variables are gone")
            if reply.get("id") == msg["id"]:
                return reply

    # ---- operations ----------------------------------------------------
    def run(self, code: str, timeout: float = 300) -> Dict[str, Any]:
        return self.request({"op": "exec", "code": code}, timeout)

    def store(self, value: str, prefix: str = "out") -> str:
        self._stored += 1
        name = f"{prefix}_{self._stored}"
        self.request({"op": "set", "name": name, "value": value}, 60)
        return name

    def set_var(self, name: str, value: Any) -> None:
        self.request({"op": "set", "name": name, "value": value}, 60)

    def reset_budget(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.request({"op": "reset_budget"}, 30)

    def update_config(self, config: Dict[str, Any]) -> None:
        self.config.update(config)
        if self.proc and self.proc.poll() is None:
            self.request({"op": "config", "config": config}, 30)


def preview(text: str, name: str, head: int = 1500, tail: int = 500) -> str:
    lines = text.count("\n") + 1
    shown = text[:head] + (f"\n...\n{text[-tail:]}" if len(text) > head + tail else text[head:])
    return (f"[The full output, {len(text):,} characters in {lines:,} lines, is in the python variable "
            f"`{name}`. Work on it with the python tool (slice it, search it with re, or analyze chunks "
            f"with llm_batch) instead of reading it all.]\n{shown}")


class Python(Tool):
    name = "python"
    kind = "exec"
    description = (
        "Run Python in a persistent REPL (variables persist). Use it for inputs too large to read whole: "
        "large tool outputs are stored here as variables (out_1, out_2...), and you can open files yourself. "
        "Helpers: llm_query(prompt) -> str asks the model about a piece of text; llm_batch([prompts]) -> [str] "
        "asks about many pieces in parallel (prefer it to loops of llm_query); chunks(text, size=40000) splits "
        "text. Typical: parts = chunks(open('big.log').read()); notes = llm_batch(['List the root-cause errors "
        "in this log part:\\n' + p for p in parts]); print(llm_query('Merge these findings:\\n' + '\\n'.join(notes))). "
        "Print only what you need: output is truncated.")
    parameters = {
        "type": "object",
        "properties": {
            "code": {"type": "string", "description": "Python code; the value of a final expression is printed"},
            "timeout": {"type": "integer", "description": "seconds (default 300, max 1800)"},
        },
        "required": ["code"],
    }

    def primary_arg(self, args: Dict[str, Any]) -> str:
        code = str(args.get("code", "")).strip()
        return code.splitlines()[0] if code else ""

    def preview(self, args: Dict[str, Any], ctx: ToolContext) -> Optional[str]:
        return str(args.get("code", ""))

    def run(self, args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
        code = str(args.get("code") or "")
        if not code.strip():
            raise ToolError("code is required")
        repl: Optional[PythonREPL] = getattr(ctx, "repl", None)
        if repl is None:
            raise ToolError("the Python REPL is turned off (settings: rlm.enabled)")
        limit = int(getattr(ctx, "rlm_max_iterations", 20))
        ctx.python_calls = getattr(ctx, "python_calls", 0) + 1
        if ctx.python_calls > limit:
            raise ToolError(f"python was already used {limit} times for this request (rlm.max_iterations); "
                            "finish with what you have")
        timeout = min(1800, max(5, int(args.get("timeout") or 300)))
        try:
            reply = repl.run(code, timeout)
        except REPLError as error:
            raise ToolError(str(error))
        out = reply.get("stdout") or ""
        limit_chars = int(getattr(ctx, "rlm_print_limit", 8000))
        if len(out) > limit_chars:
            out = truncate(out, limit_chars) + f"\n[printed output truncated to {limit_chars:,} characters]"
        parts = [out.rstrip()] if out.strip() else []
        if reply.get("error"):
            parts.append(reply["error"].rstrip())
        variables = reply.get("vars") or {}
        if variables:
            parts.append("[variables: " + "; ".join(f"{k} ({v})" for k, v in list(variables.items())[:20]) + "]")
        body = "\n".join(parts) or "(no output)"
        sub = int(reply.get("subcalls") or 0)
        summary = f"ran in {reply.get('seconds', 0)}s"
        if sub:
            summary += f", {sub} sub-call{'s' if sub != 1 else ''}"
        if reply.get("error"):
            summary += ", error"
        ctx.subcall_usage["prompt_tokens"] += int(reply.get("prompt_tokens") or 0)
        ctx.subcall_usage["completion_tokens"] += int(reply.get("completion_tokens") or 0)
        return ToolResult(body, summary, is_error=bool(reply.get("error")))
