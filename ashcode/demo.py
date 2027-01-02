"""`ashcode --demo`: try AshCode before a model is installed.

A scripted stand-in model (not an LLM) speaks the same OpenAI-compatible
streaming API as colibri, and a tiny sample project with one failing test is
created in a temporary folder. Everything else is the real AshCode: the
screen, the tools, permissions, diffs and commands.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

MODEL_ID = "ash-demo"

FILES = {
    "cart.py": '''"""A tiny shopping cart (AshCode's demo project)."""


def total(prices):
    """The sum of the prices, in dollars."""
    result = 0
    for price in prices:
        result += price
    return result


def apply_discount(amount, percent):
    """Take `percent` off `amount`."""
    return amount * (1 - percent / 100)
''',
    "test_cart.py": '''import unittest

from cart import apply_discount, total


class CartTests(unittest.TestCase):
    def test_total(self):
        self.assertEqual(total([0.1, 0.2]), 0.3)

    def test_empty_cart(self):
        self.assertEqual(total([]), 0)

    def test_discount(self):
        self.assertEqual(apply_discount(50, 10), 45)


if __name__ == "__main__":
    unittest.main()
''',
    "README.md": "# Shop\n\nA tiny cart for trying AshCode.\n\nRun the tests: `python -m unittest`\n",
}

MOVES = """I'm AshCode's **demo model**: a short script, not a real LLM, so I only know a few moves:

- `explain cart.py`: read a file and explain it
- `fix the failing test`: plan, run the tests, edit, run them again
- `where are discounts applied?`: search the project
- `write a long answer`: a slow reply, to try **esc**
- `/init`: write an ASH.md for this project

Everything around me is the real AshCode: the screen, the tools, the permission prompts, the diffs and every `/command`. Once the local AI is installed (`ashcode setup`), the real model answers instead."""

EXPLAIN = """## What `cart.py` does

Two small functions for a shopping cart:

- **`total(prices)`** adds the prices with a loop and returns the sum.
- **`apply_discount(amount, percent)`** takes a percentage off.

One thing to watch: prices are floats, so `total([0.1, 0.2])` gives `0.30000000000000004`, not `0.3`:

```python
>>> 0.1 + 0.2
0.30000000000000004
```

That is why `test_total` in `test_cart.py` fails. Ask me to **fix the failing test** and I'll round the total to cents."""

LONG = """## The whole project, in detail

This answer streams slowly on purpose. Press **esc** at any moment: AshCode stops the model, keeps what was written so far, and asks what to do instead.

**cart.py** holds the logic. `total()` walks the list of prices and keeps a running sum in `result`. It does not round, so floating-point error shows up in the last digits. `apply_discount()` multiplies by `1 - percent / 100`, so 10% off 50 is 45.

**test_cart.py** has three tests. `test_total` checks that 0.1 + 0.2 comes out as 0.3, `test_empty_cart` checks that an empty cart costs nothing, and `test_discount` checks the discount maths.

**README.md** says how to run the tests.

A real model would go further here: how the pieces fit, what could break, what to test next. This demo just keeps talking so there is time to try esc. Still here? Press esc now, or wait for the end.

Money in floats is a classic source of bugs. The usual fixes are to round at the edges, to count in cents as integers, or to use `decimal.Decimal`. For a cart this small, rounding to two places in `total()` is enough."""


def _python() -> str:
    """The Python command the demo's test runs use on this machine."""
    names = ("python", "py", "python3") if sys.platform == "win32" else ("python3", "python")
    for name in names:
        if shutil.which(name):
            return name
    exe = sys.executable
    return f'& "{exe}"' if sys.platform == "win32" else f'"{exe}"'


def _clean(text: str) -> str:
    return re.split(r"\n\n<(?:file|directory) path=", text)[0]


class Brain:
    """Decides the next reply from the conversation so far."""

    def __init__(self) -> None:
        self.py = _python()

    def reply(self, messages: List[Dict[str, Any]]) -> Dict[str, Any]:
        idx = -1
        for i, m in enumerate(messages):
            c = m.get("content")
            if m.get("role") == "user" and isinstance(c, str) and not c.startswith("[Request interrupted"):
                idx = i
        if idx < 0:
            return {"content": MOVES}
        ask = _clean(messages[idx]["content"])
        low = ask.lower()
        after = messages[idx + 1:]
        step = sum(1 for m in after if m.get("role") == "assistant" and m.get("tool_calls"))
        results = [str(m.get("content") or "") for m in after if m.get("role") == "tool"]
        last = results[-1] if results else ""
        if "rejected this call" in last or last.startswith("Permission denied"):
            said = last.split("said:", 1)[1].strip() if "said:" in last else ""
            return {"content": f"Okay, I won't do that. {'You said: *' + said + '*. ' if said else ''}"
                               "Tell me what you'd like instead."}
        if "analyze this codebase and create an ash.md" in low:
            return self.init(step)
        if re.search(r"\b(fix|failing|broken|bug)\b", low):
            return self.fix(step, last)
        if re.search(r"\b(long|detail|whole project|everything)\b", low):
            return {"content": LONG, "reasoning": "A long answer, streamed slowly.\n", "slow": 0.045}
        if re.search(r"\b(where|find|search|grep)\b", low):
            return self.search(step, last)
        if re.search(r"\b(explain|what does|how does|read|describe|cart\.py)\b", low):
            return self.explain(step, attached="<file path=" in messages[idx]["content"])
        if re.search(r"\b(thanks|thank you|thx|cheers)\b", low):
            return {"content": "You're welcome! Anything else? (`/help` lists the commands, `?` the keys.)"}
        if re.search(r"\b(what changed|summary|summarize)\b", low):
            return {"content": "I changed one line in `cart.py`: `total()` now returns `round(result, 2)`, so "
                               "prices add up to whole cents. All three tests pass."}
        return {"content": MOVES, "reasoning": "Not one of my scripted moves; say what I can do.\n"}

    # ---- the scripted moves --------------------------------------------
    def explain(self, step: int, attached: bool) -> Dict[str, Any]:
        if step == 0 and not attached:
            return {"reasoning": "They want cart.py explained. Read it first.\n",
                    "tool_calls": [{"name": "read_file", "arguments": {"path": "cart.py"}}]}
        return {"content": EXPLAIN, "reasoning": "I have the file. Explain both functions and the float issue.\n"}

    def search(self, step: int, last: str) -> Dict[str, Any]:
        if step == 0:
            return {"reasoning": "Search the project for discount.\n",
                    "tool_calls": [{"name": "grep", "arguments": {"pattern": "discount", "path": "."}}]}
        return {"content": "Discounts live in **`cart.py`**: `apply_discount(amount, percent)` multiplies by "
                           "`1 - percent / 100`. The only caller is `test_discount` in `test_cart.py`, which "
                           "checks that 10% off 50 is 45."}

    def fix(self, step: int, last: str) -> Dict[str, Any]:
        run = f"{self.py} -m unittest"
        todos = ["Run the tests", "Find the cause", "Fix it", "Run the tests again"]

        def plan(done: int) -> Dict[str, Any]:
            items = [{"content": c, "status": "completed" if i < done else ("in_progress" if i == done else "pending")}
                     for i, c in enumerate(todos)]
            return {"name": "todo_write", "arguments": {"todos": items}}

        if step == 0:
            return {"reasoning": "Plan it: run the tests, find the cause, fix, run again.\n",
                    "tool_calls": [plan(0)]}
        if step == 1:
            return {"tool_calls": [{"name": "bash", "arguments": {"command": run, "description": "Run the tests"}}]}
        if step == 2:
            if "FAILED" not in last and "Error" not in last:
                return {"content": "All the tests pass already, so there is nothing to fix."}
            return {"content": "`test_total` fails: it expects `0.3` and gets `0.30000000000000004`. "
                               "Let me look at `total()`.",
                    "tool_calls": [plan(1), {"name": "read_file", "arguments": {"path": "cart.py"}}]}
        if step == 3:
            return {"content": "Floats can't store 0.1 exactly, so the sum needs rounding to cents.",
                    "reasoning": "Round the result to 2 places in total().\n",
                    "tool_calls": [plan(2), {"name": "edit_file", "arguments": {
                        "path": "cart.py", "old_string": "    return result\n",
                        "new_string": "    return round(result, 2)\n"}}]}
        if step == 4:
            if last.startswith("Error"):
                return {"content": f"The edit did not apply: {last[:200]}"}
            return {"tool_calls": [plan(3), {"name": "bash", "arguments": {"command": run,
                                                                           "description": "Run the tests again"}}]}
        if step == 5:
            return {"tool_calls": [plan(4)]}
        return {"content": "Fixed. `total()` now returns `round(result, 2)`, so `0.1 + 0.2` adds up to `0.3`, "
                           "and all **3 tests pass**.\n\nThe change is one line in `cart.py`; try `/rewind` "
                           "(or esc esc) to go back to an earlier message."}

    def init(self, step: int) -> Dict[str, Any]:
        if step == 0:
            return {"tool_calls": [{"name": "list_dir", "arguments": {"path": "."}}]}
        if step == 1:
            body = ("# ASH.md\n\nA tiny shopping cart used to try AshCode.\n\n## Commands\n\n"
                    f"- Run the tests: `{self.py} -m unittest`\n\n## Layout\n\n"
                    "- `cart.py`: `total()` and `apply_discount()`\n- `test_cart.py`: unittest tests\n")
            return {"tool_calls": [{"name": "write_file", "arguments": {"path": "ASH.md", "content": body}}]}
        return {"content": "Wrote **ASH.md** with the test command and the layout. AshCode reads it at the "
                           "start of every session in this folder."}


class DemoServer:
    """An OpenAI-compatible endpoint that streams the Brain's replies like a local model."""

    def __init__(self, speed: float = 1.0):
        self.brain = Brain()
        self.speed = speed
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a: Any) -> None:
                pass

            def _json(self, code: int, payload: Any) -> None:
                body = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                if self.path.rstrip("/") in ("/v1/models", "/models"):
                    self._json(200, {"object": "list", "data": [
                        {"id": MODEL_ID, "object": "model", "context_length": 65536}]})
                else:
                    self._json(404, {"error": {"message": "not found"}})

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                messages = body.get("messages") or []
                if not body.get("stream"):
                    text = "Summary: the user tried AshCode's demo project." if any(
                        "summar" in str(m.get("content", "")).lower() for m in messages[-1:]) else "(demo answer)"
                    self._json(200, {"id": "demo", "object": "chat.completion", "model": MODEL_ID,
                                     "choices": [{"index": 0, "finish_reason": "stop",
                                                  "message": {"role": "assistant", "content": text}}],
                                     "usage": {"prompt_tokens": 100, "completion_tokens": 10}})
                    return
                reply = owner.brain.reply(messages)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                try:
                    owner.stream(self.wfile, reply, messages)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass   # AshCode interrupted the reply (esc)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def stream(self, out: Any, reply: Dict[str, Any], messages: List[Dict[str, Any]]) -> None:
        base = {"id": "demo", "object": "chat.completion.chunk", "model": MODEL_ID}

        def send(delta: Dict[str, Any], finish: Optional[str] = None, usage: Optional[Dict[str, int]] = None) -> None:
            obj: Dict[str, Any] = {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            if usage:
                obj["usage"] = usage
            out.write(b"data: " + json.dumps(obj).encode() + b"\n\n")
            out.flush()

        out.write(b": keepalive\n\n")
        out.flush()
        time.sleep(0.5 * self.speed)   # a local model reads the prompt first
        send({"role": "assistant"})
        pause = float(reply.get("slow", 0.02)) * self.speed
        written = 0
        for key, text in (("reasoning_content", reply.get("reasoning", "")), ("content", reply.get("content", ""))):
            for i in range(0, len(text), 4):
                send({key: text[i:i + 4]})
                written += 1
                time.sleep(pause if key == "content" else 0.012 * self.speed)
        for n, call in enumerate(reply.get("tool_calls") or []):
            args = json.dumps(call.get("arguments", {}))
            send({"tool_calls": [{"index": n, "id": f"call_{n}_{int(time.time() * 1000)}", "type": "function",
                                  "function": {"name": call["name"], "arguments": ""}}]})
            for i in range(0, len(args), 24):
                send({"tool_calls": [{"index": n, "function": {"arguments": args[i:i + 24]}}]})
                time.sleep(0.004 * self.speed)
        prompt = len(json.dumps(messages)) // 4
        done = (len(reply.get("content", "")) + len(reply.get("reasoning", ""))) // 4 + 20
        send({}, "tool_calls" if reply.get("tool_calls") else "stop",
             {"prompt_tokens": prompt, "completion_tokens": done})
        out.write(b"data: [DONE]\n\n")
        out.flush()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def start(self) -> "DemoServer":
        self.thread.start()
        return self

    def stop(self) -> None:
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:
            pass


def make_project(folder: Optional[Path] = None) -> Path:
    """The sample project: a cart with one failing test."""
    folder = folder or Path(tempfile.mkdtemp(prefix="ashcode-demo-"))
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in FILES.items():
        (folder / name).write_text(text, encoding="utf-8")
    (folder / ".ash").mkdir(exist_ok=True)   # marks the project root
    return folder


def start(folder: Optional[Path] = None, speed: Optional[float] = None) -> Dict[str, Any]:
    import os
    if speed is None:   # ASHCODE_DEMO_SPEED=0 answers at once (tests); 2 is slower
        speed = float(os.environ.get("ASHCODE_DEMO_SPEED", "1") or 1)
    project = make_project(folder)
    server = DemoServer(speed).start()
    return {"folder": project, "server": server, "base_url": server.base_url}


def main(argv: Optional[List[str]] = None) -> int:
    """`ashcode demo [options]`: the real AshCode against the stand-in model, in a sample project."""
    import os
    from . import cli
    info = start()
    os.environ["ASHCODE_DEMO"] = "1"
    os.chdir(info["folder"])
    try:
        return cli.main(["--base-url", info["base_url"], "--model", MODEL_ID, "--no-auto-start"] + list(argv or []))
    finally:
        info["server"].stop()
        print(f"The demo project is in {info['folder']} (delete it when you like).")
