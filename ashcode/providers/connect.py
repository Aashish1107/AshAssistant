"""Connecting a provider and choosing a model: the screens behind /connect and /model."""

from __future__ import annotations

import shutil
import subprocess
import sys
from typing import Any, List, Optional, Tuple

from .. import credentials
from ..config import save_user_setting
from ..llm import LLMError
from . import LABELS, PACKAGE, env_key, label, make_client, normalize, sdk

ANT_HELP = {
    "win32": ["Get Anthropic's `ant` tool for Windows from",
              "  https://github.com/anthropics/anthropic-cli/releases",
              "(unzip it and put ant.exe on your PATH), then choose this again."],
    "other": ["Install Anthropic's `ant` tool with",
              "  curl -fsSL https://platform.claude.com/install/ant.sh | sh",
              "then choose this again."],
}
PRIVACY = {
    "anthropic": "Anthropic",
    "openai": "OpenAI",
}


def ensure_package(ui: Any, provider: str) -> bool:
    package = PACKAGE.get(provider)
    if not package or sdk.available(package):
        return True
    return sdk.install(package, ask=ui.confirm, out=ui.info)


def privacy_ok(ui: Any, config: Any, client: Any) -> bool:
    """Once per provider: say plainly that the code leaves this computer."""
    if not getattr(client, "cloud", False):
        return True
    if not getattr(ui, "interactive", True):
        return True          # ashcode -p: the person running it chose the provider
    provider = getattr(client, "provider", "server")
    key = provider if provider in PRIVACY else getattr(client, "base_url", provider)
    agreed = list(config.get("cloud_ok") or [])
    if key in agreed:
        return True
    company = PRIVACY.get(provider) or getattr(client, "provider_label", lambda: "that server")()
    ok = ui.choose(f"Send your code to {company}?", [
        (f"Yes, use {client.model or 'this model'}", True), ("No, keep using the current model", False)],
        [f"With this model, AshCode sends {company} your messages and whatever it reads for the task: files,",
         "command output, errors. The local AI keeps everything on this computer. AshCode shows",
         "a ☁ and the running cost in the footer while a cloud model is in use."], cancel=False)
    if ok:
        agreed.append(key)
        config["cloud_ok"] = agreed
        save_user_setting("cloud_ok", agreed)
    return bool(ok)


def _verify(ui: Any, client: Any) -> bool:
    ui.info("  checking the connection…")
    try:
        models = client.list_models(timeout=20)
    except LLMError as error:
        ui.error(f"  {error}")
        return False
    ui.info(f"  connected: {len(models)} model{'s' if len(models) != 1 else ''} available.")
    return True


def connect(ui: Any, config: Any, provider: str) -> bool:
    """Set up a provider: its package, then a sign-in or key, then a test call."""
    provider = normalize(provider)
    if provider == "server" or provider.startswith("server:"):
        return bool(add_server(ui, config))
    if provider not in ("anthropic", "openai"):
        ui.error("  /connect claude | openai | server")
        return False
    if not ensure_package(ui, provider):
        return False
    if provider == "anthropic":
        return _connect_claude(ui, config)
    return _connect_key(ui, config, "openai", "OpenAI API key", "platform.openai.com → API keys")


def _connect_claude(ui: Any, config: Any) -> bool:
    options: List[Tuple[str, str]] = []
    if env_key("anthropic"):
        options.append(("Use the key already set in ANTHROPIC_API_KEY", "env"))
    ant = shutil.which("ant")
    options.append(("Sign in with your browser (ant auth login; no key to copy)" if ant else
                     "Sign in with your browser (needs Anthropic's ant tool: how to get it)", "login"))
    options.append(("Paste an API key (from platform.claude.com → API keys)", "key"))
    if credentials.get("anthropic"):
        options.append(("Forget the saved API key", "forget"))
    options.append(("Cancel", "cancel"))
    choice = ui.choose("Connect Claude", options, [
        "Claude runs on Anthropic's servers and is billed to your Claude Console account",
        "(console: platform.claude.com; separate from a claude.ai subscription).",
        f"An API key is kept in {credentials.store_name()}, never in AshCode's files."], cancel="cancel")
    if choice == "cancel" or choice is None:
        return False
    if choice == "forget":
        credentials.delete("anthropic")
        ui.info("  the saved Anthropic key is gone.")
        return False
    if choice == "login":
        if not ant:
            for line in ANT_HELP["win32" if sys.platform == "win32" else "other"]:
                ui.out("  " + line)
            return False
        ui.info("  ant has the window now; a browser opens for the sign-in. AshCode comes back when it is done.")
        with ui.suspend():
            code = subprocess.call([ant, "auth", "login"])
        if code != 0:
            ui.error(f"  the sign-in did not finish (ant exited with {code}).")
            return False
        if credentials.get("anthropic") and not env_key("anthropic"):
            # a saved key would win over the sign-in; the user chose the sign-in
            credentials.delete("anthropic")
    if choice == "key":
        if not _ask_key(ui, "anthropic", "Anthropic API key", "starts with sk-ant-"):
            return False
    client = make_client(config, "anthropic")
    return _verify(ui, client)


def _ask_key(ui: Any, provider: str, title: str, hint: str) -> bool:
    key = ui.ask_text(title, f"Paste the key ({hint}). Enter saves it, Esc cancels.", secret=True)
    if not key:
        return False
    key = key.strip().strip('"').strip("'")
    try:
        where = credentials.set(provider, key)
    except (OSError, ValueError) as error:
        ui.error(f"  could not save the key: {error}")
        return False
    ui.info(f"  saved {credentials.mask(key)} in {where}.")
    return True


def _connect_key(ui: Any, config: Any, provider: str, title: str, where: str) -> bool:
    options = []
    if env_key(provider):
        options.append(("Use the key already set in OPENAI_API_KEY", "env"))
    options.append((f"Paste an API key ({where})", "key"))
    if credentials.get(provider):
        options.append(("Forget the saved API key", "forget"))
    options.append(("Cancel", "cancel"))
    choice = ui.choose(f"Connect {LABELS.get(provider, provider)}", options,
                       [f"The key is kept in {credentials.store_name()}, never in AshCode's files."], cancel="cancel")
    if choice in ("cancel", None):
        return False
    if choice == "forget":
        credentials.delete(provider)
        ui.info("  the saved key is gone.")
        return False
    if choice == "key" and not _ask_key(ui, provider, title, "starts with sk-"):
        return False
    try:
        client = make_client(config, provider)
    except LLMError as error:
        ui.error(f"  {error}")
        return False
    return _verify(ui, client)


def add_server(ui: Any, config: Any) -> Optional[str]:
    """Any OpenAI-compatible server: Ollama, LM Studio, vLLM, OpenRouter… Returns 'server:<name>'."""
    url = ui.ask_text("Add a server", "Its OpenAI-compatible base URL (e.g. http://localhost:11434/v1):")
    if not url:
        return None
    url = url.strip().rstrip("/")
    name = ui.ask_text("Add a server", "A short name for it:", initial=_guess_name(url)) or _guess_name(url)
    name = "".join(ch for ch in name if ch.isalnum() or ch in "-_.") or "server"
    if ui.confirm("Does it need an API key?", default=False):
        if not _ask_key(ui, f"server:{name}", f"API key for {name}", "as the service gives it"):
            return None
    servers = dict(config.get("servers") or {})
    servers[name] = {"base_url": url}
    config["servers"] = servers
    save_user_setting("servers", {name: {"base_url": url}})
    client = make_client(config, f"server:{name}")
    if not _verify(ui, client):
        return None
    return f"server:{name}"


def _guess_name(url: str) -> str:
    host = url.split("//")[-1].split("/")[0].split(":")[0]
    port = url.split("//")[-1].split("/")[0].split(":")[1] if ":" in url.split("//")[-1].split("/")[0] else ""
    known = {"11434": "ollama", "1234": "lmstudio", "8000": "local"}
    if host in ("localhost", "127.0.0.1"):
        return known.get(port, "local-" + port if port else "local")
    return host.split(".")[-2] if host.count(".") >= 1 else host


# --------------------------------------------------------------------------
# the model picker
# --------------------------------------------------------------------------

def _models(config: Any, provider: str, quick: bool = True) -> Tuple[List[str], str]:
    """(model ids, problem). Lists come from each provider; failures say why."""
    try:
        client = make_client(config, provider, model="")
    except sdk.SDKMissing:
        return [], "not set up"
    except LLMError as error:
        return [], "not connected" if getattr(error, "auth", False) else str(error)
    try:
        models = client.list_models(timeout=4 if quick else 15)
    except LLMError as error:
        if getattr(error, "auth", False):
            return [], "not connected"
        if provider == "anthropic":
            from .anthropic_client import KNOWN_MODELS
            return KNOWN_MODELS, ""
        return [], "not answering"
    ids = [str(m.get("id")) for m in models if m.get("id")]
    if provider == "anthropic":
        from .anthropic_client import KNOWN_MODELS
        order = {m: i for i, m in enumerate(KNOWN_MODELS)}
        ids.sort(key=lambda m: (order.get(m, 99), m))
    return ids, ""


def pick(ui: Any, config: Any, current: Tuple[str, str]) -> Optional[Tuple[str, str]]:
    """The /model menu. Returns (provider, model) or None."""
    from .anthropic_client import NOTES
    options: List[Tuple[str, Any]] = []
    body = ["☁ marks cloud models: your code is sent to that company, and each request is billed."]
    groups = [("local", "Local AI (on this computer, free)"), ("anthropic", "Claude · Anthropic API ☁"),
              ("openai", "OpenAI API ☁")]
    groups += [(f"server:{n}", f"{n} · {s.get('base_url', '')}") for n, s in sorted((config.get("servers") or {}).items())]
    ui.info("  reading the model lists…")
    for provider, heading in groups:
        ids, problem = _models(config, provider)
        if problem:
            verb = "Set up" if problem == "not set up" else "Connect"
            if provider == "local":
                options.append((f"{heading}: {problem} (ashcode setup installs it)", ("noop", "")))
            else:
                options.append((f"{verb} {label(provider)}…", ("connect", provider)))
            continue
        for mid in ids[:12]:
            mark = "→ " if (provider, mid) == current else ""
            note = NOTES.get(mid, "") if provider == "anthropic" else ""
            options.append((f"{mark}{label(provider).split(' (')[0]}: {mid}" + (f"  ({note})" if note else ""),
                            (provider, mid)))
    options.append(("Add an OpenAI-compatible server (Ollama, LM Studio, OpenRouter…)…", ("connect", "server")))
    options.append(("Cancel", None))
    choice = ui.choose("Choose a model", options, body, cancel=None)
    if not choice or choice[0] == "noop":
        return None
    if choice[0] == "connect":
        target = choice[1]
        if target == "server":
            name = add_server(ui, config)
            if not name:
                return None
            ids, _ = _models(config, name)
            return (name, ids[0] if ids else "")
        if not connect(ui, config, target):
            return None
        ids, _ = _models(config, target, quick=False)
        if not ids:
            return None
        sub = ui.choose(f"Choose a {label(target)} model", [(m, m) for m in ids[:20]] + [("Cancel", None)], cancel=None)
        return (target, sub) if sub else None
    return choice


def remember(config: Any, provider: str, model: str) -> None:
    """The next start uses this model too."""
    config["provider"] = provider
    save_user_setting("provider", provider)
    if provider == "local":
        config["model"] = model
        save_user_setting("model", model)
    elif provider.startswith("server:"):
        name = provider.split(":", 1)[1]
        servers = dict(config.get("servers") or {})
        servers.setdefault(name, {})["model"] = model
        config["servers"] = servers
        save_user_setting("servers", {name: {"model": model}})
    else:
        providers = dict(config.get("providers") or {})
        providers.setdefault(provider, {})["model"] = model
        config["providers"] = providers
        save_user_setting("providers", {provider: {"model": model}})
