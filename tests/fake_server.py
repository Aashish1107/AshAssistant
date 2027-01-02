"""A scripted OpenAI-compatible server that streams like colibri's gateway."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Union

Reply = Union[Dict[str, Any], Callable[[Dict[str, Any]], Dict[str, Any]]]


class FakeLLM:
    def __init__(self, replies: List[Reply], context_length: int = 32768,
                 reject_tools: bool = False, model_id: str = "fake-model", chunk: int = 7,
                 reasoning: str = "", health: Optional[Dict[str, Any]] = None):
        self.replies = list(replies)
        self.requests: List[Dict[str, Any]] = []
        self.context_length = context_length
        self.reject_tools = reject_tools
        self.model_id = model_id
        self.chunk = chunk
        self.reasoning = reasoning
        self.health = health
        self.lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, code: int, payload: Any) -> None:
                body = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.rstrip("/") == "/health" and owner.health is not None:
                    self._json(200, owner.health)
                    return
                if self.path.rstrip("/") == "/v1/models":
                    self._json(200, {"object": "list", "data": [
                        {"id": owner.model_id, "object": "model", "context_length": owner.context_length}]})
                else:
                    self._json(404, {"error": {"message": "not found"}})

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                with owner.lock:
                    owner.requests.append(body)
                if owner.reject_tools and body.get("tools"):
                    self._json(400, {"error": {"message": "tool calling is not supported by this engine",
                                               "type": "invalid_request_error"}})
                    return
                if body.get("stream") is False and owner.subcall is not None:
                    reply = owner.subcall(body)
                else:
                    with owner.lock:
                        item = owner.replies.pop(0) if owner.replies else {"content": "(no more scripted replies)"}
                    reply = item(body) if callable(item) else item
                if body.get("stream") is False and not reply.get("status"):
                    self._json(200, {"id": "chatcmpl-1", "object": "chat.completion", "model": owner.model_id,
                                     "choices": [{"index": 0, "finish_reason": "stop",
                                                  "message": {"role": "assistant", "content": reply.get("content", "")}}],
                                     "usage": {"prompt_tokens": 50, "completion_tokens": 10},
                                     **({"hidden": reply["hidden"]} if reply.get("hidden") else {})})
                    return
                if reply.get("status"):
                    self._json(reply["status"], {"error": {"message": reply.get("error", "error"),
                                                           "code": reply.get("code", "")}})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()

                def send(obj: Any) -> None:
                    self.wfile.write(b"data: " + json.dumps(obj).encode() + b"\n\n")
                    self.wfile.flush()

                base = {"id": "chatcmpl-1", "object": "chat.completion.chunk", "model": owner.model_id}
                self.wfile.write(b": keepalive\n\n")
                send({**base, "choices": [{"index": 0, "delta": {"role": "assistant"}}]})
                reasoning = reply.get("reasoning", owner.reasoning)
                for i in range(0, len(reasoning), owner.chunk):
                    send({**base, "choices": [{"index": 0, "delta": {"reasoning_content": reasoning[i:i + owner.chunk]}}]})
                text = reply.get("content", "")
                for i in range(0, len(text), owner.chunk):
                    send({**base, "choices": [{"index": 0, "delta": {"content": text[i:i + owner.chunk]}}]})
                    if reply.get("slow"):
                        time.sleep(reply["slow"])
                for n, call in enumerate(reply.get("tool_calls", [])):
                    args = call.get("arguments", {})
                    args_text = args if isinstance(args, str) else json.dumps(args)
                    send({**base, "choices": [{"index": 0, "delta": {"tool_calls": [
                        {"index": n, "id": f"call_{n}_{len(owner.requests)}", "type": "function",
                         "function": {"name": call["name"], "arguments": ""}}]}}]})
                    for i in range(0, len(args_text), owner.chunk):
                        send({**base, "choices": [{"index": 0, "delta": {"tool_calls": [
                            {"index": n, "function": {"arguments": args_text[i:i + owner.chunk]}}]}}]})
                finish = "tool_calls" if reply.get("tool_calls") else reply.get("finish", "stop")
                send({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                      "usage": {"prompt_tokens": reply.get("prompt_tokens", 100), "completion_tokens": 20}})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        # Non-streaming requests (the python tool's llm_query/llm_batch) go here when set.
        self.subcall: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def __enter__(self) -> "FakeLLM":
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()
