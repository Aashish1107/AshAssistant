"""The persistent Python REPL behind AshCode's `python` tool (Ash-Context).

From "Recursive Language Models" (Zhang, Kraska, Khattab): a large input lives in
a variable the model works on with code, instead of in the prompt, and the model
can call itself on pieces with llm_query / llm_batch.

Protocol: one JSON object per line on stdin, one JSON reply per line on the
protocol stream (a duplicate of the original stdout). The process's own fd 1 is
pointed at stderr, so a subprocess the model starts cannot corrupt the protocol.
"""

import ast
import contextlib
import io
import json
import os
import re
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

_proto_fd = os.dup(1)
os.dup2(2, 1)
_proto = os.fdopen(_proto_fd, "w", encoding="utf-8", buffering=1)
sys.stdout = io.TextIOWrapper(os.fdopen(os.dup(2), "wb"), encoding="utf-8", line_buffering=True)

CONFIG = json.loads(os.environ.get("ASH_REPL_CONFIG") or "{}")
_lock = threading.Lock()
_budget = {"used": 0}
_THINK = re.compile(r"<think>.*?</think>", re.S)


class BudgetExceeded(RuntimeError):
    pass


def _take_budget(n):
    with _lock:
        limit = int(CONFIG.get("max_subcalls", 64))
        if _budget["used"] + n > limit:
            raise BudgetExceeded(
                f"sub-call budget exhausted ({_budget['used']}/{limit} used for this request); "
                "aggregate what you have, or use fewer, larger chunks")
        _budget["used"] += n


def _call(prompt, max_tokens=None, system=None, slot=None):
    prompt = str(prompt)
    limit = int(CONFIG.get("max_prompt_chars", 120000))
    if len(prompt) > limit:
        prompt = prompt[:limit] + "\n...[truncated by AshCode: send smaller chunks]"
    messages = [{"role": "system", "content": system or CONFIG.get(
        "subcall_system", "Answer the request using only the text given. Be concise and exact.")},
        {"role": "user", "content": prompt}]
    body = {"model": CONFIG.get("model", ""), "messages": messages, "stream": False,
            "max_tokens": int(max_tokens or CONFIG.get("subcall_max_tokens", 1024))}
    if CONFIG.get("temperature") is not None:
        body["temperature"] = CONFIG["temperature"]
    if CONFIG.get("colibri"):
        body["enable_thinking"] = bool(CONFIG.get("subcall_thinking", False))
        if slot is not None:
            body["cache_slot"] = int(slot)
    req = urllib.request.Request(
        CONFIG.get("base_url", "http://127.0.0.1:8000/v1").rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + CONFIG.get("api_key", "local")})
    try:
        with urllib.request.urlopen(req, timeout=float(CONFIG.get("subcall_timeout", 600))) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"llm_query failed: HTTP {error.code}: {detail}") from None
    except Exception as error:
        raise RuntimeError(f"llm_query failed: {error}") from None
    with _lock:
        usage = data.get("usage") or {}
        STATS["subcalls"] += 1
        STATS["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
        STATS["completion_tokens"] += int(usage.get("completion_tokens") or 0)
    choice = (data.get("choices") or [{}])[0]
    text = (choice.get("message") or {}).get("content") or ""
    answer = _THINK.sub("", text).strip()
    if CONFIG.get("log_path"):
        # Ash-mini learns from these (local distillation): the prompt and the answer.
        try:
            with _lock, open(CONFIG["log_path"], "a", encoding="utf-8") as handle:
                handle.write(json.dumps({"system": messages[0]["content"], "prompt": prompt, "answer": answer,
                                         "model": CONFIG.get("model", ""),
                                         "finish_reason": choice.get("finish_reason")}, ensure_ascii=False) + "\n")
        except OSError:
            pass
    return answer


def llm_query(prompt, max_tokens=None, system=None):
    """Ask the model one question about `prompt` (a string). Returns its answer."""
    _take_budget(1)
    slots = CONFIG.get("slots") or []
    return _call(prompt, max_tokens, system, slots[0] if slots else None)


def llm_batch(prompts, max_tokens=None, system=None):
    """Ask the model about several prompts at once; returns the answers in order.
    On colibri the requests run in parallel on separate KV slots, so each expert
    read from the disk serves the whole batch."""
    prompts = [str(p) for p in prompts]
    if not prompts:
        return []
    _take_budget(len(prompts))
    slots = CONFIG.get("slots") or []
    workers = max(1, len(slots) or int(CONFIG.get("parallel", 4)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_call, p, max_tokens, system, slots[i % len(slots)] if slots else None)
                   for i, p in enumerate(prompts)]
        return [f.result() for f in futures]


def chunks(text, size=None, overlap=0):
    """Split a string into pieces of about `size` characters, on line breaks when possible."""
    size = int(size or CONFIG.get("chunk_chars", 40000))
    out, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            cut = text.rfind("\n", start + size // 2, end)
            end = cut + 1 if cut > 0 else end
        out.append(text[start:end])
        start = max(end - overlap, start + 1) if end < len(text) else end
    return out


STATS = {"subcalls": 0, "prompt_tokens": 0, "completion_tokens": 0}
NAMESPACE = {"__name__": "__ash__", "llm_query": llm_query, "llm_batch": llm_batch,
             "chunks": chunks, "STATS": STATS}


def _describe(value):
    if isinstance(value, str):
        return f"str, {len(value):,} chars, {value.count(chr(10)) + 1:,} lines"
    if isinstance(value, (list, tuple, dict, set)):
        return f"{type(value).__name__}, {len(value):,} items"
    return type(value).__name__


def _vars():
    return {k: _describe(v) for k, v in NAMESPACE.items()
            if not k.startswith("_") and k not in ("llm_query", "llm_batch", "chunks", "STATS")
            and not callable(v) and not isinstance(v, type(sys))}


def _exec(code):
    out = io.StringIO()
    error = ""
    started = time.monotonic()
    before = dict(STATS)
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            # Like a notebook cell: run the statements, then print the value of a
            # final expression.
            tree = ast.parse(code, "<ash>", "exec")
            last = None
            if tree.body and isinstance(tree.body[-1], ast.Expr):
                last = ast.Expression(tree.body.pop().value)
            if tree.body:
                exec(compile(tree, "<ash>", "exec"), NAMESPACE)
            if last is not None:
                value = eval(compile(last, "<ash>", "eval"), NAMESPACE)
                if value is not None:
                    print(value if isinstance(value, str) else repr(value))
        except BudgetExceeded as exc:
            error = f"BudgetExceeded: {exc}"
        except BaseException:
            error = traceback.format_exc(limit=6)
    return {"ok": not error, "stdout": out.getvalue(), "error": error,
            "seconds": round(time.monotonic() - started, 2),
            "subcalls": STATS["subcalls"] - before["subcalls"],
            "prompt_tokens": STATS["prompt_tokens"] - before["prompt_tokens"],
            "completion_tokens": STATS["completion_tokens"] - before["completion_tokens"]}


def main():
    sys.path.insert(0, os.getcwd())
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        op = msg.get("op")
        if op == "exec":
            reply = _exec(msg.get("code", ""))
        elif op == "set":
            NAMESPACE[msg["name"]] = msg.get("value")
            reply = {"ok": True}
        elif op == "reset_budget":
            with _lock:
                _budget["used"] = 0
            reply = {"ok": True}
        elif op == "vars":
            reply = {"ok": True, "vars": _vars()}
        elif op == "config":
            CONFIG.update(msg.get("config") or {})
            reply = {"ok": True}
        else:
            reply = {"ok": False, "error": f"unknown op {op!r}"}
        reply["id"] = msg.get("id")
        reply["vars"] = reply.get("vars") or _vars()
        _proto.write(json.dumps(reply) + "\n")
        _proto.flush()


if __name__ == "__main__":
    main()
