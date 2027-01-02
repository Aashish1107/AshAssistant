"""A small OpenAI-compatible chat client (standard library only).

Works with colibri's `coli serve`, and with any other OpenAI-compatible server
(llama.cpp's llama-server, Ollama, LM Studio, vLLM...). Streaming responses are
read on a background thread so Ctrl+C stays responsive on every platform,
including Windows, where a blocking socket read cannot be interrupted.
"""

from __future__ import annotations

import json
import queue
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

EventCallback = Callable[[str, Any], None]


class LLMError(Exception):
    def __init__(self, message: str, status: int = 0, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body

    @property
    def context_exceeded(self) -> bool:
        text = (self.body or str(self)).lower()
        return "context_length_exceeded" in text or "context length" in text or "too long" in text

    @property
    def tools_rejected(self) -> bool:
        text = (self.body or str(self)).lower()
        return self.status == 400 and ("tool" in text) and not self.context_exceeded


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str = ""          # raw JSON text, as the model wrote it
    error: str = ""              # set when the input failed validation: answered with this, not run

    def parsed_arguments(self) -> Dict[str, Any]:
        return parse_arguments(self.arguments)


@dataclass
class AssistantTurn:
    content: str = ""
    reasoning: str = ""
    tool_calls: List[ToolCall] = field(default_factory=list)
    finish_reason: Optional[str] = None
    usage: Dict[str, Any] = field(default_factory=dict)
    first_token_seconds: Optional[float] = None
    seconds: float = 0.0
    # What a cloud provider adds: its own content blocks (Claude's thinking, compaction and
    # fallback blocks, sent back unchanged), what the turn cost, and notes for the user.
    provider_content: Optional[List[Dict[str, Any]]] = None
    provider: str = ""
    cost: Optional[float] = None
    notices: List[str] = field(default_factory=list)
    refusal: str = ""

    def to_message(self) -> Dict[str, Any]:
        message: Dict[str, Any] = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            message["tool_calls"] = [
                {"id": c.id, "type": "function",
                 "function": {"name": c.name, "arguments": c.arguments or "{}"}}
                for c in self.tool_calls
            ]
        if self.provider_content is not None and self.provider:
            message[self.provider + "_content"] = self.provider_content
        return message


# --------------------------------------------------------------------------
# Argument parsing tolerant of what local models actually write
# --------------------------------------------------------------------------

def parse_arguments(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            return value
        if isinstance(value, str):          # double-encoded
            return parse_arguments(value)
    except ValueError:
        pass
    # Common slips: code fences, trailing commas, single quotes.
    cleaned = re.sub(r"^```(?:json)?|```$", "", text).strip()
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
    try:
        value = json.loads(cleaned)
        if isinstance(value, dict):
            return value
    except ValueError:
        pass
    try:
        import ast
        value = ast.literal_eval(cleaned)
        if isinstance(value, dict):
            return value
    except (ValueError, SyntaxError):
        pass
    raise ValueError(f"tool arguments are not a JSON object: {text[:200]}")


_TOOL_CALL_BLOCK = re.compile(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|$)", re.S)
_FUNCTION_BLOCK = re.compile(
    r"<function=([\w.\-]+)>\s*(.*?)\s*</function>", re.S)
_PARAMETER_BLOCK = re.compile(r"<parameter=([\w.\-]+)>\s*(.*?)\s*</parameter>", re.S)


def extract_text_tool_calls(text: str) -> tuple:
    """Find tool calls a model wrote as text.

    Understands the Hermes/Qwen JSON form
        <tool_call>{"name": "...", "arguments": {...}}</tool_call>
    and the Qwen3-Coder XML form
        <tool_call><function=name><parameter=p>value</parameter></function></tool_call>
    Returns (text_without_calls, [ToolCall]).
    """
    calls: List[ToolCall] = []
    if "<tool_call>" not in text and "<function=" not in text:
        return text, calls

    def from_body(body: str) -> Optional[ToolCall]:
        body = body.strip()
        fn = _FUNCTION_BLOCK.search(body)
        if fn:
            params = {}
            for name, value in _PARAMETER_BLOCK.findall(fn.group(2)):
                value = value.strip()
                try:
                    params[name] = json.loads(value)
                except ValueError:
                    params[name] = value
            return ToolCall(id=_new_id(), name=fn.group(1), arguments=json.dumps(params))
        body = re.sub(r"^```(?:json)?|```$", "", body).strip()
        try:
            data = parse_arguments(body)
        except ValueError:
            return None
        name = data.get("name") or (data.get("function") or {}).get("name")
        args = data.get("arguments", data.get("parameters", data.get("input", {})))
        if not name:
            return None
        if isinstance(args, str):
            try:
                args = parse_arguments(args)
            except ValueError:
                args = {}
        return ToolCall(id=_new_id(), name=str(name), arguments=json.dumps(args))

    remaining = text
    for match in list(_TOOL_CALL_BLOCK.finditer(text)):
        call = from_body(match.group(1))
        if call:
            calls.append(call)
            remaining = remaining.replace(match.group(0), "")
    if not calls:
        for match in list(_FUNCTION_BLOCK.finditer(text)):
            call = from_body(match.group(0))
            if call:
                calls.append(call)
                remaining = remaining.replace(match.group(0), "")
    return remaining.strip(), calls


def _new_id() -> str:
    return "call_" + uuid.uuid4().hex[:12]


# --------------------------------------------------------------------------
# The client
# --------------------------------------------------------------------------

def is_local_url(url: str) -> bool:
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host.endswith(".local") or \
        host.startswith("192.168.") or host.startswith("10.")


class ChatClient:
    provider = "local"          # local | server (any OpenAI-compatible URL) | openai | anthropic
    append_only = False         # True: earlier messages must never change (Claude checks its history)
    server_compaction = False   # True: the provider summarizes old context itself
    prices: Optional[Dict[str, Any]] = None

    def __init__(self, base_url: str, api_key: str = "local", model: str = "",
                 timeout: float = 3600, provider: str = ""):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or "local"
        self.model = model
        self.timeout = timeout
        self._models_cache: Optional[List[Dict[str, Any]]] = None
        if provider:
            self.provider = provider

    @property
    def cloud(self) -> bool:
        """The conversation leaves this computer."""
        return not is_local_url(self.base_url)

    def provider_label(self) -> str:
        return "this computer" if not self.cloud else (self.base_url.split("//")[-1].split("/")[0])

    def supports_system_messages(self) -> bool:
        """System messages after the first one (many local chat templates reject them)."""
        return False

    def turn_cost(self, usage: Dict[str, Any]) -> Optional[float]:
        """Dollars for one response, when the price of the model is known."""
        if not self.prices:
            return None
        from .providers.prices import cost
        details = usage.get("prompt_tokens_details") or {}
        cached = int(details.get("cached_tokens") or 0)
        prompt = int(usage.get("prompt_tokens") or 0)
        return cost(self.model, {"input_tokens": max(0, prompt - cached), "cache_read_tokens": cached,
                                 "output_tokens": int(usage.get("completion_tokens") or 0)}, self.prices)

    # ---- plumbing --------------------------------------------------------
    def _headers(self) -> Dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "text/event-stream, application/json",
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": "ashcode",
        }

    def _request(self, method: str, path: str, body: Optional[Dict[str, Any]] = None,
                 timeout: Optional[float] = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, method=method,
                                     headers=self._headers())
        try:
            return urllib.request.urlopen(req, timeout=timeout or self.timeout)
        except urllib.error.HTTPError as error:
            text = ""
            try:
                text = error.read().decode("utf-8", "replace")
            except Exception:
                pass
            message = text
            try:
                payload = json.loads(text)
                err = payload.get("error", payload)
                message = err.get("message", text) if isinstance(err, dict) else str(err)
            except ValueError:
                pass
            raise LLMError(f"HTTP {error.code}: {message[:500]}", error.code, text) from None
        except (urllib.error.URLError, ConnectionError, OSError) as error:
            reason = getattr(error, "reason", error)
            raise LLMError(f"cannot reach {self.base_url}: {reason}") from None

    # ---- discovery -------------------------------------------------------
    def list_models(self, timeout: float = 5) -> List[Dict[str, Any]]:
        with self._request("GET", "/models", timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        models = payload.get("data", payload if isinstance(payload, list) else [])
        self._models_cache = [m for m in models if isinstance(m, dict)]
        return self._models_cache

    def reachable(self, timeout: float = 3) -> bool:
        try:
            self.list_models(timeout=timeout)
            return True
        except LLMError:
            return False

    def server_info(self, timeout: float = 3) -> Dict[str, Any]:
        """What the server says about itself. colibri's /health gives its family
        ("arch") and its KV slots; other servers return {} here."""
        if getattr(self, "_server_info", None) is not None:
            return self._server_info
        info: Dict[str, Any] = {}
        root = self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url
        req = urllib.request.Request(root + "/health", headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace") or "{}")
                if isinstance(data, dict):
                    info = data
        except (urllib.error.URLError, OSError, ValueError):
            info = {}
        owned = [m.get("owned_by") for m in (self._models_cache or [])]
        info["colibri"] = bool(info.get("arch")) or "colibri" in owned
        self._server_info = info
        return info

    def resolve_model(self) -> str:
        if self.model:
            return self.model
        models = self._models_cache or self.list_models()
        if not models:
            raise LLMError("the server lists no models")
        self.model = str(models[0].get("id"))
        return self.model

    def context_length(self) -> int:
        """The context the server holds for our model, when it says (colibri does)."""
        try:
            models = self._models_cache or self.list_models()
        except LLMError:
            return 0
        for entry in models:
            if not self.model or entry.get("id") == self.model:
                for key in ("context_length", "max_model_len", "context_window",
                            "max_context_length"):
                    value = entry.get(key) or (entry.get("meta") or {}).get(key)
                    if isinstance(value, int) and value > 0:
                        return value
        return 0

    # ---- chat ------------------------------------------------------------
    def _body(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]],
              options: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        body: Dict[str, Any] = {"model": self.resolve_model(), "messages": messages, "stream": True,
                                "stream_options": {"include_usage": True}}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        for key, value in (options or {}).items():
            if value is not None and key not in self.CLIENT_OPTIONS:
                body[key] = value
        return body

    # options the agent passes that are for the client, not the server
    CLIENT_OPTIONS = ("effort", "compaction")

    def _events(self, body: Dict[str, Any], holder: Dict[str, Any]):
        """One request: ("chunk", dict), ("json", dict) or ("keepalive", None) items."""
        resp = self._request("POST", "/chat/completions", body)
        holder["resp"] = resp
        ctype = resp.headers.get("Content-Type", "")
        if "text/event-stream" not in ctype:
            yield ("json", json.loads(resp.read().decode("utf-8", "replace")))
            return
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line or line.startswith(":"):
                yield ("keepalive", None)
                continue
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                yield ("chunk", json.loads(data))
            except ValueError:
                continue

    def chat(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]] = None,
             options: Optional[Dict[str, Any]] = None,
             on_event: Optional[EventCallback] = None) -> AssistantTurn:
        """Stream one assistant turn. Events: ("text", str), ("reasoning", str),
        ("tool", name), ("compaction", dict). Ctrl+C aborts the request."""
        body = self._body(messages, tools, options)
        events: "queue.Queue" = queue.Queue()
        holder: Dict[str, Any] = {}

        def reader() -> None:
            try:
                for item in self._events(body, holder):
                    events.put(item)
                events.put(("end", None))
            except LLMError as error:
                events.put(("error", error))
            except Exception as error:  # connection dropped mid-stream, etc.
                if holder.get("closed"):
                    events.put(("end", None))
                else:
                    events.put(("error", LLMError(f"stream failed: {error}")))

        turn = AssistantTurn()
        started = time.monotonic()
        partial: Dict[int, ToolCall] = {}
        thread = threading.Thread(target=reader, name="ashcode-llm", daemon=True)
        thread.start()

        def emit(kind: str, data: Any) -> None:
            if on_event:
                on_event(kind, data)

        try:
            while True:
                try:
                    kind, payload = events.get(timeout=0.1)
                except queue.Empty:
                    continue
                if kind == "error":
                    raise payload
                if kind == "end":
                    break
                if kind == "keepalive":
                    emit("keepalive", None)
                    continue
                if kind == "json":
                    self._absorb_full_response(payload, turn, emit)
                    break
                chunk = payload
                if chunk.get("error"):
                    err = chunk["error"]
                    msg = err.get("message") if isinstance(err, dict) else str(err)
                    raise LLMError(f"server error: {msg}", 500, json.dumps(chunk))
                if chunk.get("compaction"):
                    emit("compaction", chunk["compaction"])
                if chunk.get("usage"):
                    turn.usage = chunk["usage"]
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                    if reasoning:
                        if turn.first_token_seconds is None:
                            turn.first_token_seconds = time.monotonic() - started
                        turn.reasoning += reasoning
                        emit("reasoning", reasoning)
                    text = delta.get("content")
                    if text:
                        if turn.first_token_seconds is None:
                            turn.first_token_seconds = time.monotonic() - started
                        turn.content += text
                        emit("text", text)
                    for tc in delta.get("tool_calls") or []:
                        index = tc.get("index", len(partial))
                        call = partial.get(index)
                        fn = tc.get("function") or {}
                        if call is None:
                            call = ToolCall(id=tc.get("id") or _new_id(), name=fn.get("name") or "")
                            partial[index] = call
                            if turn.first_token_seconds is None:
                                turn.first_token_seconds = time.monotonic() - started
                        if tc.get("id"):
                            call.id = tc["id"]
                        if fn.get("name") and not call.name:
                            call.name = fn["name"]
                        if fn.get("arguments"):
                            args = fn["arguments"]
                            call.arguments += args if isinstance(args, str) else json.dumps(args)
                        if call.name and not getattr(call, "_announced", False):
                            setattr(call, "_announced", True)
                            emit("tool", call.name)
                    if choice.get("finish_reason"):
                        turn.finish_reason = choice["finish_reason"]
        except KeyboardInterrupt:
            holder["closed"] = True
            resp = holder.get("resp")
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass
            turn.tool_calls = [c for _, c in sorted(partial.items()) if c.name]
            turn.finish_reason = "interrupted"
            turn.seconds = time.monotonic() - started
            raise InterruptedTurn(turn) from None
        finally:
            if not holder.get("closed"):
                resp = holder.get("resp")
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:
                        pass

        if partial:
            turn.tool_calls.extend(c for _, c in sorted(partial.items()) if c.name)
        turn.seconds = time.monotonic() - started
        if turn.usage:
            turn.cost = self.turn_cost(turn.usage)
        return turn

    def _absorb_full_response(self, payload: Dict[str, Any], turn: AssistantTurn,
                              emit: Callable[[str, Any], None]) -> None:
        """A server that ignored stream=true and answered with one JSON body."""
        if payload.get("error"):
            err = payload["error"]
            raise LLMError(str(err.get("message") if isinstance(err, dict) else err), 500,
                           json.dumps(payload))
        turn.usage = payload.get("usage") or {}
        for choice in payload.get("choices") or []:
            message = choice.get("message") or {}
            reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
            if reasoning:
                turn.reasoning += reasoning
                emit("reasoning", reasoning)
            if message.get("content"):
                turn.content += message["content"]
                emit("text", message["content"])
            for tc in message.get("tool_calls") or []:
                fn = tc.get("function") or {}
                args = fn.get("arguments", "")
                turn.tool_calls.append(ToolCall(
                    id=tc.get("id") or _new_id(), name=fn.get("name", ""),
                    arguments=args if isinstance(args, str) else json.dumps(args)))
                emit("tool", fn.get("name", ""))
            turn.finish_reason = choice.get("finish_reason")

    def hidden_state(self, messages: List[Dict[str, Any]], pooling: str = "last",
                     options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """The model's pooled final hidden state for `messages` (colibri with Ash's
        engine patch: x_colibri_hidden). {"pooling", "dim", "rows", "embedding"}."""
        body: Dict[str, Any] = {"model": self.resolve_model(), "messages": messages, "stream": False,
                                "max_tokens": 1, "x_colibri_hidden": pooling}
        body.update({k: v for k, v in (options or {}).items() if v is not None})
        with self._request("POST", "/chat/completions", body) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        hidden = data.get("hidden")
        if not isinstance(hidden, dict) or not hidden.get("embedding"):
            raise LLMError("the server returned no hidden state (colibri needs Ash's engine patch)")
        return hidden

    def complete_text(self, messages: List[Dict[str, Any]], options: Optional[Dict[str, Any]] = None) -> str:
        """A whole answer as one string (used for summaries and shell translation)."""
        return self.chat(messages, tools=None, options=options).content


class InterruptedTurn(Exception):
    """Ctrl+C during generation; carries what was produced so far."""

    def __init__(self, turn: AssistantTurn):
        super().__init__("interrupted")
        self.turn = turn
