"""Claude, through Anthropic's Messages API and Anthropic's official Python package.

AshCode keeps its conversation in one shape for every model (OpenAI-style messages). This
client turns it into Messages API requests and turns Claude's answers back into AssistantTurns.
What Claude needs that the other models do not:

- Its content blocks (thinking, progress updates, compaction and fallback blocks) are kept on
  the assistant message and sent back unchanged, so a turn is never rebuilt from text.
- The history only grows. Claude checks that earlier turns were not edited; AshCode's agent
  keeps its instructions fixed for a conversation and appends changes as system messages.
- Old context is summarized by the API itself (server-side compaction), not by AshCode.
- If a safety classifier declines, the API hands the request to another Claude model
  (server-side fallback, "default" routing); AshCode says when that happened.
- Tool inputs stream as they are written (eager input streaming), so AshCode checks each input
  against the tool's schema before running it.
"""

from __future__ import annotations

import json
import queue
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..llm import AssistantTurn, InterruptedTurn, LLMError, ToolCall
from . import sdk
from .prices import cost as price_cost

DEFAULT_MODEL = "claude-opus-5-6"
# offered in the model picker when the account's list cannot be read
KNOWN_MODELS = ["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5", "claude-fable-5-2",
                "claude-opus-5-5", "claude-sonnet-5-5"]
NOTES = {
    "claude-opus-5-6": "the default; needs 30-day data retention on your Anthropic organization",
    "claude-fable-5-2": "Anthropic's most capable model, at a higher price; needs 30-day data retention",
    "claude-sonnet-5-6": "half Opus's price",
    "claude-haiku-5-5": "the fastest and cheapest",
}

BETA_UPDATES = "thinking-display-updates-2026-08-18"
BETA_FALLBACK = "server-side-fallback-2026-07-01"
BETA_COMPACT = "compact-2026-01-12"
BETA_BINDING = "thinking-binding-controls-2026-08-01"

SAFETY_NOTE = ("Your response above was stopped by a safety classifier - this is not a tool or API error. "
               "The rest of it was withheld, and tool calls in it that had not finished did not run. "
               "Do not produce that content again, even reworded. Assume the stop was right. Tell the person "
               "that an automated safety check stopped the response and don't guess why it happened.")


# --------------------------------------------------------------------------
# what each model takes
# --------------------------------------------------------------------------

def _version(model: str) -> Tuple[str, float]:
    m = re.match(r"claude-(fable|mythos|opus|sonnet|haiku)-(\d+)(?:-(\d{1,2}))?(?![\d])", model.lower())
    if not m:
        return "", 0.0
    minor = m.group(3)
    return m.group(1), float(m.group(2)) + (float(minor) / 10 if minor else 0.0)


def capabilities(model: str) -> Dict[str, Any]:
    family, v = _version(model)
    # an id newer than this table (not an old "claude-3-…" one): assume the newest behaviour
    newest = not family and model.lower().startswith("claude-") and not re.match(r"claude-\d", model.lower())
    caps = {"thinking": "adaptive", "display": "summarized", "updates": False, "fallbacks": False,
            "compaction": True, "system_messages": True, "effort": True, "xhigh": True,
            "max_output": 128_000}
    if newest:
        caps.update(updates=True)
        return caps
    if family == "haiku" and v < 5:               # Haiku 4.5: older thinking API, none of the betas
        caps.update(thinking=None, compaction=False, system_messages=False, effort=False, max_output=64_000)
    elif v < 4.6 and family in ("opus", "sonnet"):
        caps.update(thinking=None, compaction=False, system_messages=False, effort=False, max_output=64_000)
    if family in ("opus", "sonnet") and 4.6 <= v < 4.7:
        caps.update(system_messages=False, xhigh=False)
    if family == "sonnet" and v == 5.0:
        caps.update(system_messages=False)
    if family in ("fable", "mythos") or (family in ("opus", "sonnet") and v >= 5.5):
        caps["updates"] = True                     # notes between tool calls come back as thinking blocks
    if family in ("fable", "mythos") and v >= 5.1 or family == "opus" and v >= 5.0 or \
            family == "sonnet" and v >= 5.5:
        caps["fallbacks"] = True
    if family == "mythos" and v == 5.0:
        caps["fallbacks"] = False                   # Mythos 5 runs no classifiers
    return caps


# --------------------------------------------------------------------------
# AshCode's messages -> Messages API messages
# --------------------------------------------------------------------------

def to_anthropic(messages: List[Dict[str, Any]], system_messages: bool = True) -> Tuple[str, List[Dict[str, Any]]]:
    """(system prompt, messages). A pure function of the history, so an unchanged history gives
    byte-identical requests: Claude's prompt cache and its history check both depend on that."""
    system = ""
    out: List[Dict[str, Any]] = []
    tool_group: Optional[List[Dict[str, Any]]] = None
    for index, m in enumerate(messages):
        role = m.get("role")
        if role != "tool":
            tool_group = None
        if role == "system":
            text = str(m.get("content") or "")
            if index == 0:
                system = text
            elif system_messages and out and out[-1]["role"] == "user":
                out.append({"role": "system", "content": text})
            else:
                out.append({"role": "user", "content": [{"type": "text", "text": "[AshCode] " + text}]})
            continue
        if role == "assistant":
            raw = m.get("anthropic_content")
            if raw:
                out.append({"role": "assistant", "content": raw})
                continue
            blocks: List[Dict[str, Any]] = []
            text = str(m.get("content") or "").strip()
            if text:
                blocks.append({"type": "text", "text": text})
            for call in m.get("tool_calls") or []:
                fn = call.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    args = {}
                blocks.append({"type": "tool_use", "id": _tool_id(call.get("id")), "name": fn.get("name", ""),
                               "input": args if isinstance(args, dict) else {}})
            if not blocks:
                blocks.append({"type": "text", "text": "(no answer)"})
            out.append({"role": "assistant", "content": blocks})
            continue
        if role == "tool":
            block: Dict[str, Any] = {"type": "tool_result", "tool_use_id": _tool_id(m.get("tool_call_id")),
                                     "content": str(m.get("content") or "") or "(no output)"}
            if m.get("is_error"):
                block["is_error"] = True
            if tool_group is None:
                tool_group = []
                out.append({"role": "user", "content": tool_group})
            tool_group.append(block)
            continue
        content = m.get("content")
        if isinstance(content, list):
            out.append({"role": "user", "content": content})
        else:
            out.append({"role": "user", "content": str(content or "") or "(empty message)"})
    return system, out


def _tool_id(value: Any) -> str:
    """Tool ids from other models (call_…) are fine as long as they match Claude's pattern."""
    text = re.sub(r"[^a-zA-Z0-9_-]", "_", str(value or "call"))
    return text[:64] or "call"


def to_anthropic_tools(tools: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    out = []
    for t in tools or []:
        fn = t.get("function", t)
        out.append({"name": fn["name"], "description": fn.get("description", ""),
                    "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
                    "eager_input_streaming": True})
    return out


_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def check_input(value: Any, schema: Dict[str, Any]) -> str:
    """'' when `value` fits the tool's schema (required fields, top-level types), else why not.
    With eager input streaming the API no longer validates tool inputs, so AshCode does."""
    if not isinstance(value, dict):
        return "the input is not a JSON object"
    for name in schema.get("required") or []:
        if name not in value:
            return f"the required field '{name}' is missing"
    for name, spec in (schema.get("properties") or {}).items():
        if name not in value or not isinstance(spec, dict):
            continue
        kinds = spec.get("type")
        kinds = kinds if isinstance(kinds, list) else [kinds] if kinds else []
        if kinds and value[name] is not None and not any(
                isinstance(value[name], _TYPES.get(k, object)) and not (k in ("integer", "number") and
                                                                        isinstance(value[name], bool))
                for k in kinds):
            return f"'{name}' should be {' or '.join(kinds)}"
    return ""


# --------------------------------------------------------------------------
# the client
# --------------------------------------------------------------------------

class _BadToolJSON(Exception):
    pass


class ClaudeClient:
    provider = "anthropic"
    cloud = True
    append_only = True
    server_compaction = True

    def __init__(self, model: str = "", api_key: Optional[str] = None, base_url: Optional[str] = None,
                 timeout: float = 3600, effort: str = "", prices: Optional[Dict[str, Any]] = None):
        anthropic = sdk.load("anthropic")
        self.errors = anthropic
        kwargs: Dict[str, Any] = {"timeout": timeout, "max_retries": 2}
        if api_key:
            kwargs["api_key"] = api_key
        if base_url:
            kwargs["base_url"] = base_url
        self.sdk = anthropic.Anthropic(**kwargs)
        self.model = model or DEFAULT_MODEL
        self.base_url = base_url or "https://api.anthropic.com"
        self.api_key = "anthropic"
        self.timeout = timeout
        self.effort = effort
        self.prices = prices
        self._models: Optional[List[Dict[str, Any]]] = None
        self._info: Dict[str, Dict[str, Any]] = {}
        self._drop_blocks: Any = None      # the conversation (its first message) sent with "drop_block"

    # ---- what AshCode asks every client ------------------------------------
    def provider_label(self) -> str:
        return "Anthropic"

    def supports_system_messages(self) -> bool:
        return capabilities(self.model)["system_messages"]

    def server_info(self, timeout: float = 3) -> Dict[str, Any]:
        return {"colibri": False}

    def resolve_model(self) -> str:
        return self.model

    def _error(self, error: Exception) -> LLMError:
        a = self.errors
        if isinstance(error, getattr(a, "CredentialsError", ())) or isinstance(error, a.AuthenticationError):
            e = LLMError("Claude is not connected: no valid Anthropic sign-in or API key (/connect claude)", 401)
            e.auth = True
            return e
        if isinstance(error, a.PermissionDeniedError):
            e = LLMError(f"Anthropic refused this key or account: {getattr(error, 'message', error)}", 403)
            e.auth = True
            return e
        if isinstance(error, a.NotFoundError):
            return LLMError(f"Anthropic does not know the model {self.model} (or this account cannot use it)", 404)
        if isinstance(error, a.APIStatusError):
            body = ""
            try:
                body = json.dumps(error.body) if error.body is not None else ""
            except (TypeError, ValueError):
                body = str(error.body)
            return LLMError(f"HTTP {error.status_code}: {getattr(error, 'message', error)}"[:600],
                            error.status_code, body)
        if isinstance(error, a.APIConnectionError):
            return LLMError(f"cannot reach Anthropic: {error}")
        return LLMError(f"Claude request failed: {type(error).__name__}: {error}")

    def list_models(self, timeout: float = 10) -> List[Dict[str, Any]]:
        try:
            page = self.sdk.with_options(timeout=timeout).models.list(limit=100)
            models = []
            for m in page:
                info = {"id": m.id, "display_name": getattr(m, "display_name", "") or m.id,
                        "context_length": getattr(m, "max_input_tokens", None),
                        "max_tokens": getattr(m, "max_tokens", None)}
                self._info[m.id] = info
                models.append(info)
        except Exception as error:   # the SDK's errors, mapped
            raise self._error(error) from None
        self._models = models
        return models

    def reachable(self, timeout: float = 5) -> bool:
        try:
            self.list_models(timeout=timeout)
            return True
        except LLMError:
            return False

    def _model_info(self) -> Dict[str, Any]:
        if self.model not in self._info:
            try:
                m = self.sdk.with_options(timeout=10).models.retrieve(self.model)
                self._info[self.model] = {"id": m.id, "context_length": getattr(m, "max_input_tokens", None),
                                          "max_tokens": getattr(m, "max_tokens", None)}
            except Exception:
                self._info[self.model] = {}
        return self._info[self.model]

    def context_length(self) -> int:
        value = self._model_info().get("context_length")
        if isinstance(value, int) and value > 0:
            return value
        family, v = _version(self.model)
        return 200_000 if family == "haiku" and v < 5 else 1_000_000

    def output_limit(self, requested: Optional[int]) -> int:
        caps = capabilities(self.model)
        top = self._model_info().get("max_tokens") or caps["max_output"]
        # Agentic coding gets room to think and write (thinking counts toward the limit).
        want = requested if requested and requested >= 16_000 else (128_000 if self.model.startswith("claude-opus-5-6")
                                                                   else 64_000)
        return int(min(want, top))

    def turn_cost(self, usage: Dict[str, Any]) -> Optional[float]:
        return price_cost(self.model, usage, self.prices)

    # ---- one request -------------------------------------------------------
    def request(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]],
                options: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """The keyword arguments for client.beta.messages.stream()."""
        options = options or {}
        caps = capabilities(self.model)
        system, wire = to_anthropic(messages, caps["system_messages"])
        params: Dict[str, Any] = {"model": self.model, "messages": wire,
                                  "max_tokens": self.output_limit(options.get("max_tokens")),
                                  "cache_control": {"type": "ephemeral"}}
        betas: List[str] = []
        if system:
            params["system"] = system
        if tools:
            params["tools"] = to_anthropic_tools(tools)
        if caps["thinking"]:
            thinking: Dict[str, Any] = {"type": "adaptive", "display": "updates" if caps["updates"] else "summarized"}
            if caps["updates"]:
                betas.append(BETA_UPDATES)
            if self._drop_blocks is not None and len(messages) > 1 and messages[1] is self._drop_blocks:
                thinking["block_binding"] = {"prefix_mismatch_behavior": "drop_block"}
                betas.append(BETA_BINDING)
            params["thinking"] = thinking
        effort = options.get("effort") or self.effort
        if effort and caps["effort"]:
            if effort == "xhigh" and not caps["xhigh"]:
                effort = "high"
            params["output_config"] = {"effort": effort}
        if caps["fallbacks"]:
            params["fallbacks"] = "default"
            betas.append(BETA_FALLBACK)
        if caps["compaction"] and options.get("compaction", True) and tools:
            params["context_management"] = {"edits": [{"type": "compact_20260112"}]}
            betas.append(BETA_COMPACT)
        if betas:
            params["betas"] = betas
        return params

    def chat(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]] = None,
             options: Optional[Dict[str, Any]] = None,
             on_event: Optional[Callable[[str, Any], None]] = None) -> AssistantTurn:
        for attempt in range(3):
            try:
                return self._chat_once(messages, tools, options, on_event)
            except _BadToolJSON as error:
                if attempt == 2:
                    raise LLMError(f"Claude wrote a tool call that could not be read, three times: {error}") from None
        raise LLMError("unreachable")

    def _chat_once(self, messages, tools, options, on_event) -> AssistantTurn:
        try:
            return self._chat(messages, tools, options, on_event)
        except LLMError as error:
            text = (error.body or str(error)).lower()
            first = messages[1] if len(messages) > 1 else None
            # An edited history (a resumed session, a changed file of instructions): carry on
            # without the thinking blocks that no longer match, for the rest of this conversation.
            if error.status == 400 and "thinking" in text and first is not None and self._drop_blocks is not first:
                self._drop_blocks = first
                return self._chat(messages, tools, options, on_event)
            raise

    def _chat(self, messages, tools, options, on_event) -> AssistantTurn:
        params = self.request(messages, tools, options)
        schemas = {t["name"]: t["input_schema"] for t in params.get("tools", [])}
        updates = params.get("thinking", {}).get("display") == "updates"
        events: "queue.Queue" = queue.Queue()
        holder: Dict[str, Any] = {}

        def reader() -> None:
            try:
                with self.sdk.beta.messages.stream(**params) as stream:
                    holder["stream"] = stream
                    current: Dict[int, str] = {}
                    for event in stream:
                        if holder.get("closed"):
                            break
                        kind = getattr(event, "type", "")
                        if kind == "content_block_start":
                            block = event.content_block
                            current[event.index] = block.type
                            if block.type == "tool_use":
                                events.put(("tool", block.name))
                            elif block.type == "compaction":
                                events.put(("compaction", {}))
                        elif kind == "content_block_delta":
                            delta = event.delta
                            if delta.type == "text_delta" and delta.text:
                                events.put(("text", delta.text))
                            elif delta.type == "thinking_delta" and delta.thinking:
                                events.put(("progress" if updates else "reasoning", delta.thinking))
                            else:
                                events.put(("keepalive", None))
                        elif kind == "content_block_stop":
                            if current.get(event.index) == "thinking" and updates:
                                events.put(("progress_end", None))
                        else:
                            events.put(("keepalive", None))
                    if not holder.get("closed"):
                        events.put(("final", stream.get_final_message()))
            except ValueError as error:
                # Tool input the SDK could not parse at all (eager streaming sends it unchecked).
                # It failed before the block completed, so there is no tool call to answer.
                kind = "error" if isinstance(error, self.errors.AnthropicError) else "bad_json"
                events.put((kind, error))
            except Exception as error:   # SDK errors are mapped on the main thread
                events.put(("error", error))

        turn = AssistantTurn(provider="anthropic")
        started = time.monotonic()
        thread = threading.Thread(target=reader, name="ashcode-claude", daemon=True)
        thread.start()
        progress = ""

        def emit(kind: str, data: Any) -> None:
            if on_event:
                on_event(kind, data)

        final = None
        try:
            while True:
                try:
                    kind, payload = events.get(timeout=0.1)
                except queue.Empty:
                    continue
                if kind == "error":
                    if isinstance(payload, LLMError):
                        raise payload
                    raise self._error(payload)
                if kind == "bad_json":
                    raise _BadToolJSON(str(payload))
                if kind == "final":
                    final = payload
                    break
                if turn.first_token_seconds is None and kind in ("text", "progress", "reasoning", "tool"):
                    turn.first_token_seconds = time.monotonic() - started
                if kind == "text":
                    turn.content += payload
                    emit("text", payload)
                elif kind == "progress":
                    # a note between tool calls ("Found it in cart.py; fixing the rounding next")
                    progress += payload
                    emit("text", payload)
                elif kind == "progress_end":
                    if progress.strip() and not progress.endswith("\n"):
                        emit("text", "\n")
                    progress = ""
                elif kind == "reasoning":
                    turn.reasoning += payload
                    emit("reasoning", payload)
                elif kind == "tool":
                    emit("tool", payload)
                elif kind == "compaction":
                    turn.notices.append("Claude summarized the earlier part of this conversation to make room.")
                    emit("keepalive", None)
                else:
                    emit("keepalive", None)
        except KeyboardInterrupt:
            holder["closed"] = True
            stream = holder.get("stream")
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            turn.finish_reason = "interrupted"
            turn.seconds = time.monotonic() - started
            raise InterruptedTurn(turn) from None

        self._absorb(final, turn, schemas)
        turn.seconds = time.monotonic() - started
        return turn

    def _absorb(self, message: Any, turn: AssistantTurn, schemas: Dict[str, Dict[str, Any]]) -> None:
        """The final message: its blocks (kept to send back), tool calls, stop reason, usage, cost."""
        blocks = [b.to_dict(mode="json", exclude_none=True) for b in message.content]
        turn.provider_content = blocks
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        turn.content = text or turn.content
        for b in blocks:
            if b.get("type") == "tool_use":
                call = ToolCall(id=b["id"], name=b.get("name", ""), arguments=json.dumps(b.get("input", {})))
                why = check_input(b.get("input"), schemas.get(call.name, {}))
                if why:
                    call.error = ("INVALID_JSON: the input did not match the tool's schema (" + why +
                                  "). Input received: " + json.dumps(b.get("input"))[:2000])
                turn.tool_calls.append(call)
            elif b.get("type") == "fallback":
                src = (b.get("from") or {}).get("model", "the model")
                dst = (b.get("to") or {}).get("model", "another model")
                turn.notices.append(f"{src} declined part of this request; {dst} continued it.")
        reason = message.stop_reason or ""
        turn.finish_reason = {"end_turn": "stop", "tool_use": "tool_calls", "max_tokens": "length",
                              "model_context_window_exceeded": "length", "stop_sequence": "stop",
                              "refusal": "refusal", "pause_turn": "pause",
                              "schema_enforcement_failed": "schema_failed"}.get(reason, reason or "stop")
        if reason == "refusal":
            details = getattr(message, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            turn.refusal = "an automated safety check stopped the response" + (f" ({category})" if category else "")
        u = message.usage
        read = int(getattr(u, "cache_read_input_tokens", 0) or 0)
        write = int(getattr(u, "cache_creation_input_tokens", 0) or 0)
        fresh = int(getattr(u, "input_tokens", 0) or 0)
        out = int(getattr(u, "output_tokens", 0) or 0)
        usage = {"input_tokens": fresh, "cache_read_tokens": read, "cache_write_tokens": write, "output_tokens": out}
        served = getattr(message, "model", None) or self.model
        turn.cost = price_cost(served, usage, self.prices)
        turn.usage = {"prompt_tokens": fresh + read + write, "completion_tokens": out,
                      "cache_read_tokens": read, "cache_write_tokens": write, "model": served}

    def complete_text(self, messages: List[Dict[str, Any]], options: Optional[Dict[str, Any]] = None) -> str:
        opts = {k: v for k, v in (options or {}).items() if k in ("effort", "max_tokens")}
        opts["compaction"] = False
        return self.chat(messages, tools=None, options=opts).content
