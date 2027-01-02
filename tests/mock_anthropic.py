"""A stand-in for Anthropic's Messages API, for tests: streams scripted answers as SSE and
records every request, so tests can check what AshCode sent (and that the history only grew)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List


def text(t: str) -> Dict[str, Any]:
    return {"type": "text", "text": t}


def thinking(t: str = "", signature: str = "sig") -> Dict[str, Any]:
    return {"type": "thinking", "thinking": t, "signature": signature}


def tool_use(name: str, args: Dict[str, Any], id: str = "toolu_01") -> Dict[str, Any]:
    return {"type": "tool_use", "id": id, "name": name, "input": args}


class MockAnthropic:
    """answers: a list of {"content": [blocks], "stop_reason": str, "usage": {...}} used in order
    (the last one repeats). models: what GET /v1/models lists."""

    def __init__(self, answers: List[Dict[str, Any]], models: List[str] = ("claude-opus-5-6",),
                 status: int = 200, error: str = "", responder=None):
        self.answers = list(answers)
        self.responder = responder      # optional: body -> answer (or None for the scripted one)
        self._scripted = 0
        self._lock = threading.Lock()
        self.models = list(models)
        self.requests: List[Dict[str, Any]] = []
        self.headers: List[Dict[str, str]] = []
        self.status = status
        self.error = error
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send_json(self, code: int, payload: Any) -> None:
                data = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                path = self.path.split("?")[0]
                if path.startswith("/v1/models/"):
                    mid = path.rsplit("/", 1)[1]
                    self._send_json(200, outer._model(mid))
                elif path.rstrip("/") == "/v1/models":
                    self._send_json(200, {"data": [outer._model(m) for m in outer.models], "has_more": False,
                                          "first_id": outer.models[0] if outer.models else None,
                                          "last_id": outer.models[-1] if outer.models else None})
                else:
                    self._send_json(404, {"type": "error", "error": {"type": "not_found_error", "message": "no"}})

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                outer.requests.append(body)
                outer.headers.append({k.lower(): v for k, v in self.headers.items()})
                if outer.status != 200:
                    self._send_json(outer.status, {"type": "error", "error": {
                        "type": "invalid_request_error", "message": outer.error or "bad request"}})
                    outer.status = 200
                    return
                answer = outer.responder(body) if outer.responder else None
                if answer is None:
                    with outer._lock:
                        index = min(outer._scripted, len(outer.answers) - 1)
                        outer._scripted += 1
                    answer = outer.answers[index]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for event in outer._events(body, answer):
                    self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
                    self.wfile.flush()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def _model(self, mid: str) -> Dict[str, Any]:
        return {"type": "model", "id": mid, "display_name": mid, "created_at": "2026-12-01T00:00:00Z",
                "max_input_tokens": 1000000, "max_tokens": 128000}

    def _events(self, body: Dict[str, Any], answer: Dict[str, Any]):
        usage = {"input_tokens": 100, "output_tokens": 1, "cache_read_input_tokens": 0,
                 "cache_creation_input_tokens": 0}
        usage.update(answer.get("usage", {}))
        yield {"type": "message_start", "message": {
            "id": "msg_01", "type": "message", "role": "assistant", "model": answer.get("model", body.get("model")),
            "content": [], "stop_reason": None, "stop_sequence": None, "usage": usage}}
        for i, block in enumerate(answer["content"]):
            kind = block["type"]
            if kind == "text":
                yield {"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}}
                for piece in _pieces(block["text"]):
                    yield {"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": piece}}
            elif kind == "thinking":
                yield {"type": "content_block_start", "index": i,
                       "content_block": {"type": "thinking", "thinking": "", "signature": ""}}
                if block["thinking"]:
                    yield {"type": "content_block_delta", "index": i,
                           "delta": {"type": "thinking_delta", "thinking": block["thinking"]}}
                yield {"type": "content_block_delta", "index": i,
                       "delta": {"type": "signature_delta", "signature": block["signature"]}}
            elif kind == "tool_use":
                yield {"type": "content_block_start", "index": i, "content_block": {
                    "type": "tool_use", "id": block["id"], "name": block["name"], "input": {}}}
                raw = block.get("raw_json", json.dumps(block["input"]))
                for piece in _pieces(raw, 12):
                    yield {"type": "content_block_delta", "index": i,
                           "delta": {"type": "input_json_delta", "partial_json": piece}}
            else:   # compaction, fallback: whole blocks
                yield {"type": "content_block_start", "index": i, "content_block": block}
            yield {"type": "content_block_stop", "index": i}
        delta = {"stop_reason": answer.get("stop_reason", "end_turn"), "stop_sequence": None}
        if answer.get("stop_details"):
            delta["stop_details"] = answer["stop_details"]
        yield {"type": "message_delta", "delta": delta,
               "usage": {"output_tokens": answer.get("usage", {}).get("output_tokens", 20)}}
        yield {"type": "message_stop"}

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def _pieces(text: str, size: int = 5):
    for i in range(0, len(text), size):
        yield text[i:i + size]
