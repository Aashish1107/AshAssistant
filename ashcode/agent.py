"""The agent loop: ask the model, run the tools it calls, repeat until it answers."""

from __future__ import annotations

import json
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

from .config import Config
from .llm import AssistantTurn, ChatClient, InterruptedTurn, LLMError, ToolCall, extract_text_tool_calls
from .permissions import ASK_ALWAYS, ASK_YES, Permissions
from .prompts import COMPACT_PROMPT, build_system_prompt
from .tools import ToolContext, ToolError, ToolRegistry, ToolResult, truncate
from .tools.shell import pick_shell
from .ui import UI

CHARS_PER_TOKEN = 3.5


class ToolBlockFilter:
    """Hides <tool_call>...</tool_call> blocks from streamed text (text tool mode)."""

    OPEN, CLOSE = "<tool_call>", "</tool_call>"

    def __init__(self, forward: Callable[[str, Any], None]):
        self.forward = forward
        self.buffer = ""
        self.inside = False

    def __call__(self, kind: str, data: Any) -> None:
        if kind != "text":
            self.forward(kind, data)
            return
        self.buffer += data
        out = ""
        while self.buffer:
            tag = self.CLOSE if self.inside else self.OPEN
            at = self.buffer.find(tag)
            if at >= 0:
                if not self.inside:
                    out += self.buffer[:at]
                self.buffer = self.buffer[at + len(tag):]
                self.inside = not self.inside
                if not self.inside:
                    self.forward("tool", "")
                continue
            # Keep a tail that could be the start of the tag.
            keep = 0
            for n in range(min(len(tag) - 1, len(self.buffer)), 0, -1):
                if tag.startswith(self.buffer[-n:]):
                    keep = n
                    break
            if not self.inside:
                out += self.buffer[: len(self.buffer) - keep]
            self.buffer = self.buffer[len(self.buffer) - keep:] if keep else ""
            break
        if out:
            self.forward("text", out)


PROVIDER_KEYS = {"anthropic_content", "is_error"}


class Agent:
    def __init__(self, config: Config, client: ChatClient, registry: ToolRegistry,
                 permissions: Permissions, ui: UI, ctx: ToolContext):
        self.config = config
        self.client = client
        self.registry = registry
        self.permissions = permissions
        self.ui = ui
        self.ctx = ctx
        self.messages: List[Dict[str, Any]] = []
        mode = str(config.get("tool_mode", "auto")).lower()
        self.tool_mode = "text" if mode == "text" else "native"
        self.tool_mode_locked = mode in ("text", "native")
        if getattr(client, "provider", "local") in ("anthropic", "openai"):
            self.tool_mode, self.tool_mode_locked = "native", True
        self.cost_total = 0.0
        self.cost_known = False
        self.effort: str = str(config.get("effort") or "")
        # Claude checks that earlier turns were not edited: the instructions a conversation
        # started with stay, and later changes are appended as system messages.
        self._frozen: Optional[Tuple[Dict[str, Any], str]] = None   # (first message, instructions)
        self._announced = ""
        self.thinking: Optional[bool] = config.get("thinking")
        self.context_window = int(config.get("context_window") or 0)
        self.usage_total = {"prompt_tokens": 0, "completion_tokens": 0}
        self._usage_mark: Tuple[int, int] = (0, 0)   # (messages counted, tokens)
        self._recent_calls: List[str] = []
        self.last_error: Optional[str] = None
        self.system_prompt = ""
        self.on_save: Optional[Callable[[], None]] = None
        self.rlm = dict(config.get("rlm") or {})
        self.root_slot: Optional[int] = None
        self._rlm_ready = False
        self.subcall_log: Optional[str] = None     # sub-call prompt -> answer pairs (Ash-mini's data)
        self.subcalls_on = ""
        self.rebuild_system_prompt()

    # ------------------------------------------------------------------
    # setup
    # ------------------------------------------------------------------
    def rebuild_system_prompt(self) -> None:
        kind, _ = pick_shell(self.ctx.shell)
        text_tools = self.registry.schemas() if self.tool_mode == "text" else None
        where = ""
        if getattr(self.client, "cloud", False):
            where = "via " + getattr(self.client, "provider_label", lambda: "a remote server")() + "'s API"
        self.system_prompt = build_system_prompt(
            self.ctx.cwd, self.ctx.project_root, self.config.home, kind,
            self.client.model, text_tools,
            python_tool=self.registry.get("python") is not None, where=where)

    def set_client(self, client: Any) -> None:
        """Talk to another model from the next request on; the conversation stays."""
        self.client = client
        self.context_window = int(self.config.get("context_window") or 0)
        self._usage_mark = (0, 0)
        if getattr(client, "provider", "local") in ("anthropic", "openai"):
            self.tool_mode, self.tool_mode_locked = "native", True
        else:
            mode = str(self.config.get("tool_mode", "auto")).lower()
            self.tool_mode = "text" if mode == "text" else "native"
            self.tool_mode_locked = mode in ("text", "native")
        if self.ctx.repl is not None:
            self.ctx.repl.stop()
            self.ctx.repl = None
        self._rlm_ready = False
        self.root_slot = None
        self._frozen = None
        self.rebuild_system_prompt()

    def setup_rlm(self) -> None:
        """Ash-Context: give the python tool its REPL, aimed at the same model.
        On colibri with several KV slots, this conversation keeps slot 0 and the
        sub-calls use the others, so a batch of sub-calls never evicts its cache."""
        if self._rlm_ready or self.registry.get("python") is None or not self.rlm.get("enabled", True):
            return
        from .tools.repl import PythonREPL
        info = self.client.server_info()
        slots: List[int] = []
        kv = int(info.get("kv_slots") or 1) if info.get("colibri") else 1
        if info.get("colibri") and kv > 1:
            # ashbench collect runs several AshCodes at once: each gets its own root slot
            # (ASHCODE_ROOT_SLOT) and the sub-call slots no root uses (ASHCODE_SUBCALL_SLOTS).
            root = os.environ.get("ASHCODE_ROOT_SLOT", self.rlm.get("root_slot", 0))
            self.root_slot = min(kv - 1, max(0, int(root)))
            given = os.environ.get("ASHCODE_SUBCALL_SLOTS") or self.rlm.get("subcall_slots") or ""
            if isinstance(given, str):
                given = [int(x) for x in given.split(",") if x.strip().isdigit()]
            slots = [s for s in given if 0 <= s < kv and s != self.root_slot] or \
                [s for s in range(kv) if s != self.root_slot]
        target = self.subcall_target(info, slots)
        self.ctx.rlm_max_iterations = int(self.rlm.get("max_iterations", 20))
        self.ctx.rlm_print_limit = int(self.rlm.get("print_limit", 8000))
        if self.ctx.repl is None:
            self.ctx.repl = PythonREPL(self.ctx.cwd, {
                "base_url": target["base_url"], "api_key": self.client.api_key,
                "model": target["model"], "colibri": target["colibri"], "slots": target["slots"],
                "log_path": self.subcall_log or "",
                "max_subcalls": int(self.rlm.get("max_subcalls", 64)),
                "subcall_max_tokens": int(self.rlm.get("subcall_max_tokens", 1024)),
                "subcall_timeout": float(self.rlm.get("subcall_timeout", 600)),
                "subcall_thinking": bool(self.rlm.get("subcall_thinking", False)),
                "chunk_chars": int(self.rlm.get("chunk_chars", 40000)),
                "temperature": self.config.get("temperature"),
            })
        self._rlm_ready = True

    def subcall_target(self, info: Dict[str, Any], slots: List[int]) -> Dict[str, Any]:
        """Where llm_query/llm_batch go: Ash-mini when it runs (the user's choice: the
        small fine-tuned model answers the sub-calls), else Ash-Core's other KV slots."""
        mini = self.config.get("mini") or {}
        # ASHCODE_SUBCALLS=core: Ash-Core answers (ashbench collect, so Ash-mini learns from
        # the teacher's answers and not from its own).
        if os.environ.get("ASHCODE_SUBCALLS", "").lower() != "core" and mini.get("enabled") and mini.get("base_url"):
            from .llm import ChatClient
            client = ChatClient(mini["base_url"], self.client.api_key, mini.get("model", ""), timeout=30)
            if client.reachable(timeout=3):
                try:
                    model = client.resolve_model()
                    minfo = client.server_info()
                    kv = int(minfo.get("kv_slots") or 1) if minfo.get("colibri") else 1
                    self.subcalls_on = f"Ash-mini ({model})"
                    return {"base_url": client.base_url, "model": model, "colibri": bool(minfo.get("colibri")),
                            "slots": list(range(kv)) if kv > 1 else []}
                except Exception:
                    pass
        if getattr(self.client, "provider", "local") in ("anthropic", "openai"):
            # llm_query/llm_batch speak the OpenAI-compatible protocol and carry no cloud key:
            # on Claude or OpenAI they go to the local AI when it runs.
            self.subcalls_on = "the local AI"
            return {"base_url": self.config.get("base_url", ""), "model": "", "colibri": False, "slots": []}
        self.subcalls_on = "Ash-Core"
        return {"base_url": self.client.base_url, "model": self.client.model,
                "colibri": bool(info.get("colibri")), "slots": slots}

    def close(self) -> None:
        if self.ctx.repl is not None:
            self.ctx.repl.stop()

    def detect_context_window(self) -> int:
        if not self.context_window:
            self.context_window = self.client.context_length() or 32768
        return self.context_window

    def reset(self) -> None:
        self.messages = []
        self._frozen = None
        self._usage_mark = (0, 0)
        self._recent_calls = []
        self.ctx.todos = []
        self.ctx.read_files.clear()

    def _options(self) -> Dict[str, Any]:
        opts: Dict[str, Any] = {
            "temperature": self.config.get("temperature"),
            "max_tokens": self.config.get("max_tokens"),
        }
        if self.thinking is not None:
            opts["enable_thinking"] = bool(self.thinking)
        model = (self.client.model or "").lower()
        if "qwen3.6" in model or "qwen36" in model:
            # Send past reasoning back so colibri's KV prefix cache can reuse it.
            opts["preserve_thinking"] = True
        if self.root_slot is not None:
            opts["cache_slot"] = self.root_slot
        if self.effort:
            opts["effort"] = self.effort
        return opts

    def instructions(self) -> str:
        """The system prompt this conversation is sent with."""
        if not getattr(self.client, "append_only", False) or not self.messages:
            return self.system_prompt
        first = self.messages[0]
        if self._frozen is None or self._frozen[0] is not first:
            self._frozen = (first, self.system_prompt)
            self._announced = self.system_prompt
        return self._frozen[1]

    def freeze_instructions(self, text: str) -> None:
        """A resumed session: keep the instructions it was sent with (Claude checks them)."""
        if self.messages and text:
            self._frozen = (self.messages[0], text)
            self._announced = text

    def _announce_changes(self) -> None:
        """Instructions changed mid-conversation (a new folder, an edited ASH.md or rules file):
        say what changed in a system message instead of editing the history."""
        if not getattr(self.client, "append_only", False) or len(self.messages) < 2:
            return
        self.instructions()
        if self._announced == self.system_prompt:
            return
        import difflib
        old, new = self._announced.splitlines(), self.system_prompt.splitlines()
        gone = [l for l in difflib.unified_diff(old, new, lineterm="", n=0)
                if l.startswith("-") and not l.startswith("---") and l[1:].strip()]
        added = [l[1:] for l in difflib.unified_diff(old, new, lineterm="", n=0)
                 if l.startswith("+") and not l.startswith("+++") and l[1:].strip()]
        note = ["This app received the following while you were working. AshCode's instructions changed; "
                "these lines now replace the earlier ones."]
        if added:
            note.append("Now:\n" + "\n".join(added)[:12000])
        if gone:
            note.append("No longer true:\n" + "\n".join(l[1:] for l in gone)[:4000])
        self.messages.append({"role": "system", "content": "\n\n".join(note)})
        self._announced = self.system_prompt

    def _wire_messages(self) -> List[Dict[str, Any]]:
        messages = [{"role": "system", "content": self.instructions()}] + self.messages
        if getattr(self.client, "provider", "local") == "anthropic":
            return messages
        # Other servers get plain OpenAI-style messages: no Claude blocks or error flags.
        messages = [{k: v for k, v in m.items() if k not in PROVIDER_KEYS} if PROVIDER_KEYS & m.keys() else m
                    for m in messages]
        if getattr(self.client, "supports_system_messages", lambda: False)():
            return messages
        # Models whose chat template takes one system message: notes join the user's message.
        out: List[Dict[str, Any]] = [messages[0]]
        for m in messages[1:]:
            if m.get("role") == "system":
                text = "[AshCode] " + str(m.get("content") or "")
                if out[-1].get("role") == "user" and isinstance(out[-1].get("content"), str):
                    out[-1] = dict(out[-1], content=out[-1]["content"] + "\n\n" + text)
                else:
                    out.append({"role": "user", "content": text})
            else:
                out.append(m)
        return out

    # ------------------------------------------------------------------
    # token accounting
    # ------------------------------------------------------------------
    def estimate_tokens(self) -> int:
        counted, tokens = self._usage_mark
        if tokens and counted <= len(self.messages):
            extra = json.dumps(self.messages[counted:], ensure_ascii=False)
            return tokens + int(len(extra) / CHARS_PER_TOKEN)
        text = self.instructions() + json.dumps(self.messages, ensure_ascii=False)
        if self.tool_mode == "native":
            text += json.dumps(self.registry.schemas())
        return int(len(text) / CHARS_PER_TOKEN)

    def _record_usage(self, turn: AssistantTurn) -> None:
        usage = turn.usage or {}
        prompt = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
        completion = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
        self.usage_total["prompt_tokens"] += prompt
        self.usage_total["completion_tokens"] += completion
        if turn.cost is not None:
            self.cost_total += turn.cost
            self.cost_known = True
        if prompt:
            self._usage_mark = (len(self.messages), prompt + completion)

    # ------------------------------------------------------------------
    # the loop
    # ------------------------------------------------------------------
    def run(self, user_text: str) -> str:
        """One user message, as many model calls and tool runs as it takes."""
        self.detect_context_window()
        self.setup_rlm()
        self._maybe_compact()
        self.messages.append({"role": "user", "content": user_text})
        self._announce_changes()
        self._recent_calls = []
        self.last_error = None
        self.ctx.python_calls = 0
        if self.ctx.repl is not None:
            try:
                self.ctx.repl.reset_budget()
            except Exception:
                pass
        final_text = ""
        max_turns = int(self.config.get("max_turns") or 60)
        try:
            for _ in range(max_turns):
                self._maybe_compact(mid_task=True)
                try:
                    turn = self._call_model()
                except InterruptedTurn as stop:
                    self.ui.end_turn()
                    partial = stop.turn.content.strip()
                    if partial:
                        self.messages.append({"role": "assistant", "content": partial})
                    self.messages.append({"role": "user", "content": "[Request interrupted by user]"})
                    self.ui.warn("  ⎿  Interrupted. What should AshCode do instead?")
                    return partial
                except LLMError as error:
                    self.ui.end_turn()
                    self.last_error = str(error)
                    self.ui.error(f"  ⎿  Model error: {error}")
                    self._drop_dangling_user()
                    return ""
                self.ui.end_turn()
                calls = turn.tool_calls
                content = turn.content
                if self.tool_mode == "text" or (not calls and "<tool_call>" in content):
                    content, text_calls = extract_text_tool_calls(content)
                    if text_calls and not calls:
                        calls = text_calls
                        if self.tool_mode == "native":
                            turn.content, turn.tool_calls = content, calls
                for note in turn.notices:
                    self.ui.info("  ⎿  " + note)
                message = self._assistant_message(turn, calls)
                self.messages.append(message)
                self._record_usage(turn)
                if turn.finish_reason == "refusal":
                    self._after_refusal(turn, calls)
                    return content.strip()
                if calls and turn.finish_reason in ("length", "schema_failed"):
                    # A tool call cut off at the output limit parses as a valid, partial input:
                    # none of this turn's calls run; the model is told and tries again.
                    self.ui.warn("  ⎿  The model's answer hit its output limit in the middle of a tool call; "
                                 "asking it to retry in smaller steps.")
                    self._append_tool_results([(c, "Not run: the response hit the output limit before this "
                                                   "tool call was complete. Redo it in smaller pieces.")
                                               for c in calls], failed=True)
                    continue
                if not calls:
                    final_text = content.strip()
                    if turn.finish_reason == "length":
                        self.ui.warn("  ⎿  The answer hit the token limit; say 'continue' for the rest.")
                    break
                if not self._run_tools(calls):
                    return final_text
            else:
                self.ui.warn(f"  ⎿  Stopped after {max_turns} model calls (max_turns). Say 'continue' to go on.")
        finally:
            if self.on_save:
                try:
                    self.on_save()
                except Exception:
                    pass
        return final_text

    def _assistant_message(self, turn: AssistantTurn, calls: List[ToolCall]) -> Dict[str, Any]:
        if self.tool_mode == "text":
            # Keep the raw text, tool_call blocks included: the model sees its own calls.
            message: Dict[str, Any] = {"role": "assistant", "content": turn.content}
        else:
            turn.tool_calls = calls
            message = turn.to_message()
        if turn.reasoning:
            message["reasoning_content"] = turn.reasoning
        return message

    def _after_refusal(self, turn: AssistantTurn, calls: List[ToolCall]) -> None:
        """Claude's safety classifier stopped the answer (after any fallback model also declined)."""
        from .providers.anthropic_client import SAFETY_NOTE
        self.ui.warn(f"  ⎿  {turn.refusal or 'an automated safety check stopped the response'}. "
                     "Nothing from the stopped part ran. Rephrase the request or try another model (/model).")
        if calls:
            self._append_tool_results([(c, "Not run: the response was stopped by a safety check.") for c in calls],
                                      failed=True)
        self.messages.append({"role": "user", "content": SAFETY_NOTE})

    def _drop_dangling_user(self) -> None:
        if self.messages and self.messages[-1].get("role") == "user":
            self.messages.pop()

    def _call_model(self) -> AssistantTurn:
        attempts = 0
        while True:
            attempts += 1
            tools = self.registry.schemas() if self.tool_mode == "native" else None
            on_event = ToolBlockFilter(self.ui.on_event)
            self.ui.begin_turn()
            try:
                return self.client.chat(self._wire_messages(), tools=tools,
                                        options=self._options(), on_event=on_event)
            except LLMError as error:
                self.ui.end_turn()
                if error.tools_rejected and self.tool_mode == "native" and not self.tool_mode_locked:
                    self.ui.warn("  ⎿  The server refused native tool calls; switching to text tool calls.")
                    self.tool_mode = "text"
                    self.tool_mode_locked = True
                    self._convert_history_to_text()
                    self.rebuild_system_prompt()
                    continue
                if error.context_exceeded:
                    if len(self.messages) < 3:
                        raise LLMError(
                            f"{error} -- even AshCode's instructions and tools do not fit this model's "
                            "context; restart the server with a larger one (e.g. `ashai start --ctx 32768`)",
                            error.status, error.body) from None
                    if attempts <= 2:
                        self.ui.warn("  ⎿  The conversation no longer fits the model's context; compacting.")
                        if self.compact(mid_task=True):
                            continue
                raise

    # ------------------------------------------------------------------
    # tools
    # ------------------------------------------------------------------
    def _run_tools(self, calls: List[ToolCall]) -> bool:
        """Run each call, append the results. False when the user stopped the task."""
        results: List[Tuple[ToolCall, str]] = []
        stopped = False
        for index, call in enumerate(calls):
            if stopped:
                results.append((call, "Not run: the user interrupted the task."))
                continue
            try:
                text, keep_going = self._execute(call)
            except KeyboardInterrupt:
                self.ui.warn("  ⎿  Interrupted by the user.")
                text, keep_going = "Interrupted by the user.", False
            results.append((call, text))
            if not keep_going:
                stopped = True
        self._append_tool_results(results)
        if stopped:
            self.messages.append({"role": "user", "content": "[Request interrupted by user]"})
        return not stopped

    def _append_tool_results(self, results: List[Tuple[ToolCall, str]], failed: bool = False) -> None:
        if self.tool_mode == "native":
            for call, text in results:
                message = {"role": "tool", "tool_call_id": call.id, "name": call.name, "content": text}
                if failed or getattr(call, "failed", False):
                    message["is_error"] = True
                self.messages.append(message)
        else:
            blocks = [f'<tool_response name="{call.name}">\n{text}\n</tool_response>'
                      for call, text in results]
            self.messages.append({"role": "user", "content": "\n".join(blocks)})

    def _execute(self, call: ToolCall) -> Tuple[str, bool]:
        """Run one call. Returns (result text for the model, keep going)."""
        tool = self.registry.get(call.name)
        if call.error:
            call.failed = True
            self.ui.tool_call(f"{call.name}(...)")
            self.ui.tool_result("the tool input was malformed; the model is told", is_error=True)
            return call.error, True
        if tool is None:
            call.failed = True
            self.ui.tool_call(f"{call.name}(?)")
            self.ui.tool_result(f"unknown tool {call.name}", is_error=True)
            return (f"Error: there is no tool named {call.name!r}. Available: "
                    f"{', '.join(self.registry.names())}.", True)
        try:
            args = call.parsed_arguments()
        except ValueError as error:
            self.ui.tool_call(f"{tool.name}(...)")
            self.ui.tool_result("invalid arguments", is_error=True)
            return f"Error: {error}. Send the arguments as a JSON object.", True
        call.name = tool.name
        self.ui.tool_call(tool.label(args))

        signature = tool.name + json.dumps(args, sort_keys=True)
        self._recent_calls.append(signature)
        if self._recent_calls[-3:] == [signature] * 3:
            self.ui.tool_result("repeated call skipped", is_error=True)
            return ("Error: you have made this exact call three times in a row. Stop repeating it: "
                    "change approach or tell the user what is blocking you.", True)

        decision, reason = self.permissions.decide(tool, args, self.ctx)
        if decision == "deny":
            self.ui.tool_result(f"denied: {reason}", is_error=True)
            return f"Permission denied: {reason}.", True
        if decision == "ask":
            preview = None
            try:
                preview = tool.preview(args, self.ctx)
            except Exception:
                preview = None
            rule = self.permissions.always_rule_for(tool, args)
            always_text = (f"don't ask again for {rule} in this project" if rule
                           else "accept all edits this session")
            answer, feedback = self.ui.ask_permission(tool.label(args), preview, always_text)
            if answer == ASK_ALWAYS:
                self.ui.info("  " + self.permissions.remember(tool, args))
            elif answer != ASK_YES:
                self.ui.tool_result("rejected by the user", is_error=True)
                if feedback and not feedback.startswith("not allowed in non-interactive"):
                    return (f"The user rejected this call and said: {feedback}", True)
                if feedback:
                    return (f"Permission denied: {feedback}", True)
                return ("The user rejected this call. Stop and wait for their instructions.", False)

        try:
            result = tool.run(args, self.ctx)
        except ToolError as error:
            result = ToolResult(f"Error: {error}", str(error), is_error=True)
        except KeyboardInterrupt:
            raise
        except Exception as error:  # a bug or an OS error: report it, keep the session alive
            result = ToolResult(f"Error: {type(error).__name__}: {error}", f"{type(error).__name__}: {error}",
                                is_error=True)
        if result.is_error:
            call.failed = True
        self.ui.tool_result(result.summary or ("error" if result.is_error else "done"),
                            is_error=result.is_error, display=result.display,
                            kind="todo" if tool.name == "todo_write" else "")
        return self._fit_output(tool.name, result.output), True

    def _fit_output(self, tool_name: str, output: str) -> str:
        """A long output goes into a REPL variable instead of the prompt (Ash-Context),
        so the model sees a preview and works on the rest with code."""
        threshold = int(self.rlm.get("offload_chars", 12000))
        if (self.ctx.repl is not None and tool_name != "python" and self.rlm.get("enabled", True)
                and len(output) > threshold):
            try:
                from .tools.repl import preview
                name = self.ctx.repl.store(output)
                self.ui.info(f"     (stored {len(output):,} characters in the python variable {name})")
                return preview(output, name)
            except Exception:
                pass
        return truncate(output, self.ctx.output_limit)

    # ------------------------------------------------------------------
    # context management
    # ------------------------------------------------------------------
    def _maybe_compact(self, mid_task: bool = False) -> None:
        # Nothing worth summarizing yet (the system prompt alone can be most of a small window).
        if not self.config.get("auto_compact", True) or len(self.messages) < 3:
            return
        if getattr(self.client, "server_compaction", False):
            return     # Claude summarizes old context itself (server-side compaction)
        window = self.detect_context_window()
        threshold = float(self.config.get("compact_threshold") or 0.8)
        if self.estimate_tokens() > window * threshold:
            self.ui.info(f"  (context {self.estimate_tokens()}/{window} tokens: compacting the conversation)")
            self.compact(mid_task=mid_task)

    def compact(self, focus: Optional[str] = None, mid_task: bool = False) -> bool:
        """Replace the history with a model-written summary."""
        if not self.messages:
            return False
        instruction = COMPACT_PROMPT + (f"\nFocus on: {focus}" if focus else "")
        summary = ""
        # First try with the history as the engine already holds it (only the
        # request is new, so the KV cache is reused); then from a trimmed transcript.
        attempts = [self._wire_messages() + [{"role": "user", "content": instruction}],
                    [{"role": "system", "content": "You summarize coding sessions."},
                     {"role": "user", "content": self._transcript(self.detect_context_window() // 2)
                      + "\n\n" + instruction}]]
        for messages in attempts:
            try:
                self.ui.begin_turn("Compacting")
                tools = self.registry.schemas() if self.tool_mode == "native" and messages is attempts[0] else None
                turn = self.client.chat(messages, tools=tools, options=self._options())
                self.ui.end_turn()
                summary = extract_text_tool_calls(turn.content)[0].strip()
                if summary:
                    break
            except (LLMError, InterruptedTurn):
                self.ui.end_turn()
                continue
        if not summary:
            # Last resort: keep only the most recent messages that fit.
            keep: List[Dict[str, Any]] = []
            budget = self.detect_context_window() * CHARS_PER_TOKEN * 0.4
            for message in reversed(self.messages):
                size = len(json.dumps(message))
                if budget - size < 0:
                    break
                budget -= size
                keep.insert(0, message)
            while keep and keep[0].get("role") != "user":
                keep.pop(0)
            if not keep or len(keep) == len(self.messages):
                return False
            self.messages = keep
            self._usage_mark = (0, 0)
            self.ui.warn("  ⎿  Could not summarize; kept only the most recent messages.")
            return True
        note = ("This session continues an earlier conversation that ran out of context. "
                "Summary of it:\n<summary>\n" + summary + "\n</summary>")
        if mid_task:
            note += "\nContinue the current task from where it stopped."
        self.messages = [{"role": "user", "content": note}]
        if not mid_task:
            self.messages.append({"role": "assistant", "content": "Understood. I have the context from the summary."})
        self._usage_mark = (0, 0)
        self.ctx.read_files.clear()
        self.ui.info(f"  (compacted: ~{self.estimate_tokens()} tokens now)")
        return True

    def _transcript(self, max_tokens: int) -> str:
        lines = []
        for m in self.messages:
            role = m.get("role")
            content = m.get("content") or ""
            if m.get("tool_calls"):
                calls = ", ".join(f"{c['function']['name']}({c['function']['arguments'][:300]})"
                                  for c in m["tool_calls"])
                content = (content + f"\n[called: {calls}]").strip()
            if role == "tool":
                content = truncate(content, 1500)
            lines.append(f"{role.upper()}: {content}")
        text = "\n\n".join(lines)
        limit = int(max_tokens * CHARS_PER_TOKEN)
        if len(text) > limit:
            text = "[earlier part omitted]\n" + text[-limit:]
        return "Conversation transcript:\n" + text

    def _convert_history_to_text(self) -> None:
        """Rewrite native tool messages as text blocks (after a switch to text mode)."""
        out: List[Dict[str, Any]] = []
        pending: List[str] = []
        for m in self.messages:
            if m.get("role") == "tool":
                pending.append(f'<tool_response name="{m.get("name", "")}">\n{m.get("content", "")}\n</tool_response>')
                continue
            if pending:
                out.append({"role": "user", "content": "\n".join(pending)})
                pending = []
            if m.get("role") == "assistant" and m.get("tool_calls"):
                blocks = []
                for c in m["tool_calls"]:
                    try:
                        args = json.loads(c["function"]["arguments"] or "{}")
                    except ValueError:
                        args = {}
                    blocks.append("<tool_call>\n" + json.dumps({"name": c["function"]["name"], "arguments": args})
                                  + "\n</tool_call>")
                out.append({"role": "assistant", "content": ((m.get("content") or "") + "\n" + "\n".join(blocks)).strip()})
            else:
                out.append(m)
        if pending:
            out.append({"role": "user", "content": "\n".join(pending)})
        self.messages = out
