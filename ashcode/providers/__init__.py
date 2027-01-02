"""Which model AshCode talks to: the local AI, Claude, OpenAI, or any OpenAI-compatible server.

Settings (~/.ashcode/settings.json):
    "provider": "local" | "anthropic" | "openai" | "server:<name>"
    "providers": {"anthropic": {"model": "claude-opus-5-6"}, "openai": {"model": "..."}}
    "servers":   {"<name>": {"base_url": "https://…/v1", "model": "…"}}
    "effort":    "" | "low" | "medium" | "high" | "xhigh" | "max"
The local AI keeps using "base_url" and "model" as before. Keys are in the system's
credential store (see ashcode.credentials), never in these files.
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from .. import credentials
from ..llm import ChatClient, LLMError, is_local_url
from . import sdk

LABELS = {"local": "Local AI (on this computer)", "anthropic": "Claude (Anthropic API)",
          "openai": "OpenAI API", "server": "OpenAI-compatible server"}
PACKAGE = {"anthropic": "anthropic", "openai": "openai"}
ENV_KEYS = {"anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"),
            "openai": ("OPENAI_API_KEY",)}
ALIASES = {"claude": "anthropic", "anthropic": "anthropic", "openai": "openai", "gpt": "openai",
           "local": "local", "ashai": "local", "colibri": "local"}


def normalize(provider: str) -> str:
    provider = (provider or "local").strip()
    if provider.startswith("server:"):
        return provider
    return ALIASES.get(provider.lower(), provider.lower())


def kind(provider: str) -> str:
    return "server" if provider.startswith("server:") else provider


def label(provider: str) -> str:
    if provider.startswith("server:"):
        return provider.split(":", 1)[1]
    return LABELS.get(provider, provider)


def provider_settings(config: Any, provider: str) -> Dict[str, Any]:
    if provider.startswith("server:"):
        return dict((config.get("servers") or {}).get(provider.split(":", 1)[1]) or {})
    return dict((config.get("providers") or {}).get(provider) or {})


def model_for(config: Any, provider: str) -> str:
    if provider == "local":
        return config.get("model", "") or ""
    return provider_settings(config, provider).get("model", "") or ""


def env_key(provider: str) -> bool:
    return any(os.environ.get(k) for k in ENV_KEYS.get(provider, ()))


def key_name(provider: str) -> str:
    return provider  # "anthropic", "openai", "server:<name>"


def make_client(config: Any, provider: Optional[str] = None, model: Optional[str] = None) -> Any:
    """A client for the provider. Raises sdk.SDKMissing when its package is not installed,
    LLMError (with .auth) when it has no credentials."""
    provider = normalize(provider or config.get("provider") or "local")
    timeout = float(config.get("request_timeout") or 3600)
    effort = str(config.get("effort") or "")
    prices = config.get("prices") or None
    settings = provider_settings(config, provider)
    model = model if model is not None else model_for(config, provider)
    if provider == "local":
        return ChatClient(config["base_url"], config.get("api_key", "local"), model, timeout=timeout)
    if provider == "anthropic":
        from .anthropic_client import ClaudeClient
        key = None if env_key("anthropic") else credentials.get("anthropic")
        return ClaudeClient(model or "", api_key=key, base_url=settings.get("base_url") or None,
                            timeout=timeout, effort=effort, prices=prices)
    if provider == "openai":
        from .openai_client import OpenAIClient
        key = None if env_key("openai") else credentials.get("openai")
        return OpenAIClient(model or "", api_key=key, base_url=settings.get("base_url") or None, timeout=timeout,
                            effort=effort, prices=prices, context_window=int(settings.get("context_window") or 0))
    if provider.startswith("server:"):
        if not settings.get("base_url"):
            raise LLMError(f"no server named {provider.split(':', 1)[1]} (add one with /connect server)")
        key = credentials.get(key_name(provider)) or "local"
        client = ChatClient(settings["base_url"], key, model or "", timeout=timeout, provider="server")
        client.prices = prices
        return client
    raise LLMError(f"unknown provider {provider!r} (local, claude, openai or server:<name>)")


def is_cloud(client: Any) -> bool:
    return bool(getattr(client, "cloud", False))


def where(client: Any) -> str:
    """Where the conversation goes, in words."""
    if not is_cloud(client):
        return "this computer"
    return getattr(client, "provider_label", lambda: "the provider")()


def provider_of(client: Any) -> str:
    p = getattr(client, "provider", "local")
    if p == "server":
        return "server"
    return p


def configured(config: Any) -> List[Tuple[str, str]]:
    """(provider, state) for the model picker: connected, not connected, or needs its package."""
    out = [("local", "this computer")]
    for p in ("anthropic", "openai"):
        if not sdk.available(PACKAGE[p]):
            state = "not set up"
        elif env_key(p) or credentials.get(p):
            state = "connected"
        elif p == "anthropic":
            state = "sign in"      # ant auth login may have set it up; the list call tells
        else:
            state = "not connected"
        out.append((p, state))
    for name in sorted(config.get("servers") or {}):
        out.append((f"server:{name}", (config.get("servers") or {})[name].get("base_url", "")))
    return out


def parse_model_arg(text: str) -> Tuple[Optional[str], str]:
    """'/model claude-sonnet-5-6', '/model openai:gpt-x', '/model local:qwen' -> (provider, model)."""
    text = text.strip()
    if ":" in text and not text.startswith(("http:", "https:")):
        head, _, rest = text.partition(":")
        if head.lower() in ALIASES:
            return normalize(head), rest.strip()
        if head == "server":
            name, _, model = rest.partition(":")
            return f"server:{name.strip()}", model.strip()
    if text.lower().startswith("claude-"):
        return "anthropic", text
    if re.match(r"^(gpt-|o\d|chatgpt-)", text.lower()):
        return "openai", text
    return None, text

