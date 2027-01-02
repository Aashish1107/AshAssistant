"""OpenAI's models, through OpenAI's official Python package.

AshCode's conversation is already in OpenAI's chat format, so this client only swaps the
transport (the SDK instead of urllib) and keeps requests to parameters OpenAI accepts: local
extras (enable_thinking, cache slots, reasoning_content) are dropped, max_tokens becomes
max_completion_tokens, and AshCode's effort setting becomes reasoning_effort. A parameter a
model refuses is dropped and the request sent again.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from ..llm import ChatClient, LLMError
from . import sdk

ALLOWED = {"model", "messages", "tools", "tool_choice", "stream", "stream_options", "max_completion_tokens",
           "temperature", "top_p", "reasoning_effort", "parallel_tool_calls", "seed", "stop"}
MESSAGE_KEYS = {"role", "content", "tool_calls", "tool_call_id", "name"}
NOT_CHAT = re.compile(r"embed|tts|whisper|dall-e|image|moderation|audio|realtime|transcri|search|davinci|babbage|"
                      r"computer-use|codex-mini-latest|sora", re.I)


def sanitize(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for m in messages:
        clean = {k: v for k, v in m.items() if k in MESSAGE_KEYS}
        if clean.get("role") != "tool":
            clean.pop("tool_call_id", None)
            if clean.get("role") != "user":
                clean.pop("name", None)
        else:
            clean.pop("name", None)
        if clean.get("role") == "assistant" and clean.get("tool_calls") and not clean.get("content"):
            clean["content"] = None
        out.append(clean)
    return out


class OpenAIClient(ChatClient):
    provider = "openai"

    def __init__(self, model: str = "", api_key: Optional[str] = None, base_url: Optional[str] = None,
                 timeout: float = 3600, effort: str = "", prices: Optional[Dict[str, Any]] = None,
                 context_window: int = 0):
        openai = sdk.load("openai")
        self.errors = openai
        if not api_key:
            import os
            if not os.environ.get("OPENAI_API_KEY"):
                e = LLMError("OpenAI is not connected: no API key (/connect openai)", 401)
                e.auth = True
                raise e
        self.sdk = openai.OpenAI(api_key=api_key or None, base_url=base_url or None, timeout=timeout, max_retries=2)
        super().__init__(base_url or "https://api.openai.com/v1", "openai", model, timeout, provider="openai")
        self.effort = effort
        self.prices = prices
        self.window = context_window
        self._refused: set = set()

    def provider_label(self) -> str:
        return "OpenAI"

    def supports_system_messages(self) -> bool:
        return True

    def _error(self, error: Exception) -> LLMError:
        o = self.errors
        if isinstance(error, (o.AuthenticationError, o.PermissionDeniedError)):
            e = LLMError(f"OpenAI refused the key: {getattr(error, 'message', error)} (/connect openai)", 401)
            e.auth = True
            return e
        if isinstance(error, o.APIStatusError):
            import json
            try:
                body = json.dumps(error.body) if error.body is not None else ""
            except (TypeError, ValueError):
                body = str(error.body)
            return LLMError(f"HTTP {error.status_code}: {getattr(error, 'message', error)}"[:600],
                            error.status_code, body)
        if isinstance(error, o.APIConnectionError):
            return LLMError(f"cannot reach OpenAI: {error}")
        return LLMError(f"OpenAI request failed: {type(error).__name__}: {error}")

    def _body(self, messages, tools, options) -> Dict[str, Any]:
        body = super()._body(sanitize(messages), tools, options)
        if "max_tokens" in body:
            body["max_completion_tokens"] = body.pop("max_tokens")
        effort = (options or {}).get("effort") or self.effort
        if effort:
            body["reasoning_effort"] = {"max": "high", "xhigh": "high"}.get(effort, effort)
        body = {k: v for k, v in body.items() if k in ALLOWED and k not in self._refused}
        return body

    def _events(self, body: Dict[str, Any], holder: Dict[str, Any]):
        for attempt in range(3):
            try:
                stream = self.sdk.chat.completions.create(**body)
                break
            except self.errors.BadRequestError as error:
                text = str(getattr(error, "message", error))
                dropped = [k for k in ("reasoning_effort", "temperature", "top_p", "parallel_tool_calls", "stream_options")
                           if k in body and k in text]
                if not dropped or attempt == 2:
                    raise self._error(error) from None
                for key in dropped:
                    self._refused.add(key)
                    body.pop(key, None)
            except Exception as error:
                raise self._error(error) from None
        holder["resp"] = stream
        try:
            for chunk in stream:
                yield ("chunk", chunk.model_dump(exclude_none=True))
        except self.errors.OpenAIError as error:
            raise self._error(error) from None

    def list_models(self, timeout: float = 10) -> List[Dict[str, Any]]:
        try:
            page = self.sdk.with_options(timeout=timeout).models.list()
            models = [{"id": m.id, "created": getattr(m, "created", 0) or 0, "owned_by": getattr(m, "owned_by", "")}
                      for m in page if not NOT_CHAT.search(m.id)]
        except Exception as error:
            raise self._error(error) from None
        models.sort(key=lambda m: -int(m["created"]))
        self._models_cache = models
        return models

    def server_info(self, timeout: float = 3) -> Dict[str, Any]:
        return {"colibri": False}

    def context_length(self) -> int:
        return self.window or 128_000
