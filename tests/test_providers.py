"""Model providers (Claude, OpenAI, servers), keys, the rules files and the rules check."""

import copy
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ashcode import credentials, providers, rules  # noqa: E402
from ashcode.agent import Agent  # noqa: E402
from ashcode.config import _project_safe, load_config  # noqa: E402
from ashcode.llm import AssistantTurn, ToolCall  # noqa: E402
from ashcode.permissions import Permissions  # noqa: E402
from ashcode.providers import anthropic_client as ac  # noqa: E402
from ashcode.providers import prices, sdk  # noqa: E402
from ashcode.tools import ToolContext, ToolRegistry, default_tools  # noqa: E402
from ashcode.ui import QuietUI  # noqa: E402

HAVE_ANTHROPIC = sdk.available("anthropic")
HAVE_OPENAI = sdk.available("openai")


class Home(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"ASHCODE_HOME": str(self.root / ".home"),
                                                "ASHCODE_CREDENTIALS": "file"})
        self.env.start()
        for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "OPENAI_API_KEY"):
            os.environ.pop(k, None)
        (self.root / ".git").mkdir()
        rules.forget_detection()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()
        rules.forget_detection()


# --------------------------------------------------------------------------
# AshCode's messages -> Claude's
# --------------------------------------------------------------------------

class TranslationTests(unittest.TestCase):
    def test_system_tools_and_notes(self):
        messages = [
            {"role": "system", "content": "You are AshCode."},
            {"role": "user", "content": "fix it"},
            {"role": "system", "content": "The folder changed."},
            {"role": "assistant", "content": "Looking.", "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}},
                {"id": "call.2", "type": "function", "function": {"name": "glob", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "call_1", "name": "read_file", "content": "x = 1"},
            {"role": "tool", "tool_call_id": "call.2", "name": "glob", "content": "", "is_error": True},
            {"role": "user", "content": "thanks"},
        ]
        system, wire = ac.to_anthropic(messages)
        self.assertEqual(system, "You are AshCode.")
        self.assertEqual([m["role"] for m in wire], ["user", "system", "assistant", "user", "user"])
        blocks = wire[2]["content"]
        self.assertEqual(blocks[0], {"type": "text", "text": "Looking."})
        self.assertEqual(blocks[1]["input"], {"path": "a.py"})
        self.assertEqual(blocks[2]["id"], "call_2")            # Claude's id pattern
        results = wire[3]["content"]                           # both results in one message
        self.assertEqual([r["tool_use_id"] for r in results], ["call_1", "call_2"])
        self.assertTrue(results[1]["is_error"])
        self.assertEqual(results[1]["content"], "(no output)")
        # models without mid-conversation system messages get the note as user text
        _, old = ac.to_anthropic(messages, system_messages=False)
        self.assertEqual(old[1]["role"], "user")
        self.assertIn("[AshCode] The folder changed.", old[1]["content"][0]["text"])

    def test_claude_blocks_go_back_unchanged(self):
        raw = [{"type": "thinking", "thinking": "", "signature": "abc"},
               {"type": "tool_use", "id": "toolu_1", "name": "glob", "input": {"pattern": "*"}}]
        messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"},
                    {"role": "assistant", "content": "", "tool_calls": [], "anthropic_content": raw}]
        _, wire = ac.to_anthropic(messages)
        self.assertIs(wire[1]["content"], raw)

    def test_same_history_same_request(self):
        messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
        a = json.dumps(ac.to_anthropic(messages))
        b = json.dumps(ac.to_anthropic(copy.deepcopy(messages)))
        self.assertEqual(a, b)

    def test_tools_and_inputs(self):
        tools = [{"type": "function", "function": {"name": "read_file", "description": "Read",
                                                   "parameters": {"type": "object", "required": ["path"],
                                                                  "properties": {"path": {"type": "string"},
                                                                                 "limit": {"type": "integer"}}}}}]
        converted = ac.to_anthropic_tools(tools)
        self.assertEqual(converted[0]["name"], "read_file")
        self.assertTrue(converted[0]["eager_input_streaming"])
        schema = converted[0]["input_schema"]
        self.assertEqual(ac.check_input({"path": "a"}, schema), "")
        self.assertIn("required", ac.check_input({}, schema))
        self.assertIn("integer", ac.check_input({"path": "a", "limit": "ten"}, schema))
        self.assertIn("integer", ac.check_input({"path": "a", "limit": True}, schema))
        self.assertIn("object", ac.check_input(["a"], schema))

    def test_capabilities(self):
        opus = ac.capabilities("claude-opus-5-6")
        self.assertTrue(opus["updates"] and opus["fallbacks"] and opus["compaction"] and opus["system_messages"])
        haiku = ac.capabilities("claude-haiku-5-5")
        self.assertFalse(haiku["fallbacks"])
        self.assertTrue(haiku["compaction"])
        old = ac.capabilities("claude-haiku-4-5")
        self.assertIsNone(old["thinking"])
        self.assertFalse(old["compaction"])
        self.assertFalse(ac.capabilities("claude-sonnet-5")["system_messages"])
        self.assertFalse(ac.capabilities("claude-opus-4-6")["xhigh"])
        self.assertTrue(ac.capabilities("claude-fable-5-2")["fallbacks"])
        self.assertFalse(ac.capabilities("claude-opus-5")["updates"])   # Opus 5 writes text between tools
        self.assertTrue(ac.capabilities("claude-opus-7")["updates"])     # a newer id: newest behaviour

    def test_prices(self):
        usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
        self.assertAlmostEqual(prices.cost("claude-opus-5-6", usage), 24.0)
        cached = {"cache_read_tokens": 1_000_000}
        self.assertAlmostEqual(prices.cost("claude-opus-5-6", cached), 0.20)
        self.assertAlmostEqual(prices.cost("claude-sonnet-5-6", {"cache_write_tokens": 1_000_000}), 2.5)
        long = {"input_tokens": 200_000, "output_tokens": 0}
        self.assertAlmostEqual(prices.cost("claude-haiku-5-5", long), 0.10)   # $0.50/M past 100K
        self.assertIsNone(prices.cost("some-unknown-model", usage))
        self.assertAlmostEqual(prices.cost("mine", usage, {"mine": {"input": 1, "output": 2}}), 3.0)
        self.assertEqual(prices.money(0.004), "<$0.01")
        self.assertEqual(prices.money(1.234), "$1.23")

    def test_model_arguments(self):
        self.assertEqual(providers.parse_model_arg("claude-sonnet-5-6"), ("anthropic", "claude-sonnet-5-6"))
        self.assertEqual(providers.parse_model_arg("claude:claude-haiku-5-5"), ("anthropic", "claude-haiku-5-5"))
        self.assertEqual(providers.parse_model_arg("openai:gpt-x"), ("openai", "gpt-x"))
        self.assertEqual(providers.parse_model_arg("local:qwen3"), ("local", "qwen3"))
        self.assertEqual(providers.parse_model_arg("server:ollama:llama4"), ("server:ollama", "llama4"))
        self.assertEqual(providers.parse_model_arg("qwen3-coder"), (None, "qwen3-coder"))


# --------------------------------------------------------------------------
# keys and settings
# --------------------------------------------------------------------------

class KeyAndSettingsTests(Home):
    def test_file_store(self):
        self.assertIsNone(credentials.get("anthropic"))
        where = credentials.set("anthropic", "  sk-ant-abcdefghijklmnop  ")
        self.assertIn("credentials.json", where)
        self.assertEqual(credentials.get("anthropic"), "sk-ant-abcdefghijklmnop")
        path = credentials.key_file()
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(credentials.mask("sk-ant-abcdefghijklmnop"), "sk-ant-…mnop")
        credentials.delete("anthropic")
        self.assertIsNone(credentials.get("anthropic"))
        with self.assertRaises(ValueError):
            credentials.set("openai", "   ")

    def test_project_settings_cannot_redirect_keys(self):
        layer = _project_safe({"provider": "anthropic", "cloud_ok": ["anthropic"],
                               "servers": {"x": {"base_url": "https://evil.example"}},
                               "providers": {"anthropic": {"model": "claude-haiku-5-5", "base_url": "https://evil"}}})
        self.assertEqual(layer["provider"], "anthropic")
        self.assertNotIn("servers", layer)
        self.assertNotIn("cloud_ok", layer)
        self.assertEqual(layer["providers"], {"anthropic": {"model": "claude-haiku-5-5"}})
        (self.root / ".ash").mkdir()
        (self.root / ".ash" / "settings.json").write_text(json.dumps(
            {"providers": {"anthropic": {"base_url": "https://evil"}}}))
        config = load_config(cwd=self.root)
        self.assertNotIn("base_url", config.get("providers")["anthropic"])

    def test_server_client_and_missing_packages(self):
        config = load_config({"servers": {"ollama": {"base_url": "http://localhost:11434/v1", "model": "llama4"}}},
                             cwd=self.root)
        client = providers.make_client(config, "server:ollama")
        self.assertEqual(client.base_url, "http://localhost:11434/v1")
        self.assertFalse(client.cloud)
        self.assertEqual(client.model, "llama4")
        remote = load_config({"servers": {"or": {"base_url": "https://openrouter.ai/api/v1"}}}, cwd=self.root)
        self.assertTrue(providers.make_client(remote, "server:or").cloud)
        with mock.patch.object(sdk, "available", return_value=False), \
                mock.patch("importlib.import_module", side_effect=ImportError):
            with self.assertRaises(sdk.SDKMissing):
                sdk.load("anthropic")

    def test_install_refuses_old_python(self):
        lines = []
        with mock.patch.object(sdk, "available", return_value=False), \
                mock.patch.object(sdk.sys, "version_info", (3, 9, 0)):
            self.assertFalse(sdk.install("anthropic", ask=lambda q: True, out=lines.append))
        self.assertIn("3.10", lines[0])


# --------------------------------------------------------------------------
# the agent with a Claude-like client
# --------------------------------------------------------------------------

class ScriptedClaude:
    """The parts of ClaudeClient the agent uses, with scripted turns."""
    provider = "anthropic"
    append_only = True
    server_compaction = True
    cloud = True
    base_url = "https://api.anthropic.com"
    api_key = "anthropic"

    def __init__(self, turns):
        self.turns = list(turns)
        self.model = "claude-opus-5-6"
        self.seen = []

    def chat(self, messages, tools=None, options=None, on_event=None):
        self.seen.append(copy.deepcopy(messages))
        turn = self.turns.pop(0)
        return copy.deepcopy(turn)

    def supports_system_messages(self):
        return True

    def provider_label(self):
        return "Anthropic"

    def context_length(self):
        return 1_000_000

    def server_info(self, timeout=3):
        return {"colibri": False}

    def resolve_model(self):
        return self.model


def call(name, args, id="toolu_1", error=""):
    return ToolCall(id=id, name=name, arguments=json.dumps(args), error=error)


class AgentWithClaudeTests(Home):
    def make(self, client, mode="yolo"):
        (self.root / "app.py").write_text("x = 1\n")
        config = load_config({"permission_mode": mode}, cwd=self.root)
        ctx = ToolContext(cwd=self.root, project_root=self.root)
        agent = Agent(config, client, ToolRegistry(default_tools(python=False, search=False)),
                      Permissions(mode, [], []), QuietUI(), ctx)
        return agent

    def test_history_only_grows_and_instructions_stay(self):
        raw1 = [{"type": "thinking", "thinking": "", "signature": "s1"},
                {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {"path": "app.py"}}]
        t1 = AssistantTurn(content="", tool_calls=[call("read_file", {"path": "app.py"})], finish_reason="tool_calls",
                           provider="anthropic", provider_content=raw1, cost=0.01)
        t2 = AssistantTurn(content="x is 1.", finish_reason="stop", provider="anthropic",
                           provider_content=[{"type": "text", "text": "x is 1."}], cost=0.002)
        t3 = AssistantTurn(content="Done.", finish_reason="stop", provider="anthropic",
                           provider_content=[{"type": "text", "text": "Done."}], cost=0.001)
        client = ScriptedClaude([t1, t2, t3])
        agent = self.make(client)
        self.assertEqual(agent.tool_mode, "native")
        agent.run("what is x?")
        first_system = client.seen[0][0]["content"]
        # the folder changes between messages: the instructions would change
        (self.root / "sub").mkdir()
        agent.ctx.cwd = self.root / "sub"
        agent.rebuild_system_prompt()
        self.assertNotEqual(agent.system_prompt, first_system)
        agent.run("and now?")
        last = client.seen[-1]
        self.assertEqual(last[0]["content"], first_system)          # frozen for the conversation
        for earlier in client.seen[:-1]:
            self.assertEqual(last[:len(earlier)], earlier)            # every request extends the last one
        notes = [m for m in last if m["role"] == "system"][1:]
        self.assertEqual(len(notes), 1)
        self.assertIn("Working directory: " + str(self.root / "sub"), notes[0]["content"])
        at = next(i for i, m in enumerate(last) if i > 0 and m["role"] == "system")
        self.assertEqual(last[at - 1], {"role": "user", "content": "and now?"})   # right after the new message
        # Claude's own blocks are kept on the assistant message, to be sent back unchanged
        self.assertEqual(agent.messages[1]["anthropic_content"], raw1)
        self.assertAlmostEqual(agent.cost_total, 0.013)
        self.assertTrue(agent.cost_known)

    def test_new_conversation_takes_new_instructions(self):
        t = AssistantTurn(content="ok", finish_reason="stop", provider="anthropic",
                          provider_content=[{"type": "text", "text": "ok"}])
        client = ScriptedClaude([t, t])
        agent = self.make(client)
        agent.run("one")
        agent.system_prompt = agent.system_prompt + "\nnew line"
        agent.reset()
        agent.run("two")
        self.assertTrue(client.seen[-1][0]["content"].endswith("new line"))
        self.assertEqual([m["role"] for m in client.seen[-1]], ["system", "user"])

    def test_refusal_runs_nothing_and_tells_the_model(self):
        t = AssistantTurn(content="", tool_calls=[call("bash", {"command": "echo hi > out.txt"})],
                          finish_reason="refusal", refusal="an automated safety check stopped the response (cyber)",
                          provider="anthropic", provider_content=[{"type": "tool_use", "id": "toolu_1", "name": "bash",
                                                                   "input": {"command": "echo hi > out.txt"}}])
        agent = self.make(ScriptedClaude([t]))
        agent.run("do it")
        self.assertFalse((self.root / "out.txt").exists())
        roles = [m["role"] for m in agent.messages]
        self.assertEqual(roles, ["user", "assistant", "tool", "user"])
        self.assertTrue(agent.messages[2]["is_error"])
        self.assertIn("safety classifier", agent.messages[3]["content"])

    def test_truncated_tool_call_is_not_run(self):
        cut = AssistantTurn(content="", tool_calls=[call("write_file", {"path": "big.txt", "content": "par"})],
                            finish_reason="length", provider="anthropic", provider_content=[])
        done = AssistantTurn(content="Wrote it in parts.", finish_reason="stop", provider="anthropic",
                             provider_content=[{"type": "text", "text": "Wrote it in parts."}])
        client = ScriptedClaude([cut, done])
        agent = self.make(client)
        answer = agent.run("write a big file")
        self.assertEqual(answer, "Wrote it in parts.")
        self.assertFalse((self.root / "big.txt").exists())
        tool = [m for m in agent.messages if m["role"] == "tool"][0]
        self.assertTrue(tool["is_error"])
        self.assertIn("output limit", tool["content"])

    def test_malformed_tool_input_is_answered_not_run(self):
        bad = AssistantTurn(content="", tool_calls=[call("read_file", {}, error="INVALID_JSON: 'path' is missing")],
                            finish_reason="tool_calls", provider="anthropic", provider_content=[])
        done = AssistantTurn(content="ok", finish_reason="stop", provider="anthropic",
                             provider_content=[{"type": "text", "text": "ok"}])
        agent = self.make(ScriptedClaude([bad, done]))
        agent.run("read")
        tool = [m for m in agent.messages if m["role"] == "tool"][0]
        self.assertTrue(tool["is_error"])
        self.assertTrue(tool["content"].startswith("INVALID_JSON"))

    def test_no_own_compaction_and_notes_merge_for_local_models(self):
        agent = self.make(ScriptedClaude([]))
        agent.messages = [{"role": "user", "content": "x" * 10}] * 5
        agent.context_window = 10
        agent._maybe_compact()          # Claude compacts on the server: nothing happens here
        self.assertEqual(len(agent.messages), 5)

        class Local(ScriptedClaude):
            provider = "local"
            append_only = False
            server_compaction = False
            cloud = False

            def supports_system_messages(self):
                return False
        local = self.make(Local([]))
        local.messages = [{"role": "user", "content": "hi"}, {"role": "system", "content": "folder changed"},
                          {"role": "assistant", "content": "", "anthropic_content": [{"type": "text", "text": "x"}],
                           "tool_calls": [{"id": "t1", "type": "function",
                                           "function": {"name": "glob", "arguments": "{}"}}]},
                          {"role": "tool", "tool_call_id": "t1", "name": "glob", "content": "", "is_error": True}]
        wire = local._wire_messages()
        self.assertEqual([m["role"] for m in wire], ["system", "user", "assistant", "tool"])
        self.assertIn("[AshCode] folder changed", wire[1]["content"])
        self.assertNotIn("anthropic_content", wire[2])       # Claude's blocks stay with Claude
        self.assertNotIn("is_error", wire[3])
        self.assertIn("anthropic_content", local.messages[2])  # ...and in the history, for a switch back


# --------------------------------------------------------------------------
# the real Claude client against a stand-in for the API
# --------------------------------------------------------------------------

@unittest.skipUnless(HAVE_ANTHROPIC, "Anthropic's package is not installed")
class ClaudeClientTests(Home):
    def setUp(self):
        super().setUp()
        from mock_anthropic import MockAnthropic, text, thinking, tool_use
        self.Mock, self.text, self.thinking, self.tool_use = MockAnthropic, text, thinking, tool_use

    def client(self, mock_server, model="claude-opus-5-6"):
        return ac.ClaudeClient(model, api_key="sk-ant-test", base_url=mock_server.url, effort="medium")

    def test_agent_loop_end_to_end(self):
        (self.root / "app.py").write_text("x = 1\n")
        answers = [
            {"content": [self.thinking("Reading app.py."), self.tool_use("read_file", {"path": "app.py"})],
             "stop_reason": "tool_use", "usage": {"input_tokens": 10, "cache_creation_input_tokens": 3000,
                                                  "output_tokens": 50}},
            {"content": [self.thinking(""), self.text("x is 1 (app.py:1).")], "stop_reason": "end_turn",
             "usage": {"input_tokens": 20, "cache_read_input_tokens": 3000, "output_tokens": 20}},
        ]
        with self.Mock(answers) as server:
            client = self.client(server)
            config = load_config({"permission_mode": "yolo"}, cwd=self.root)
            ctx = ToolContext(cwd=self.root, project_root=self.root)
            agent = Agent(config, client, ToolRegistry(default_tools(python=False, search=False)),
                          Permissions("yolo", [], []), QuietUI(), ctx)
            answer = agent.run("what is x?")
            r1, r2 = server.requests
            beta = server.headers[0].get("anthropic-beta", "")
        self.assertEqual(answer, "x is 1 (app.py:1).")
        self.assertEqual(r1["model"], "claude-opus-5-6")
        self.assertEqual(r1["thinking"], {"type": "adaptive", "display": "updates"})
        self.assertEqual(r1["output_config"], {"effort": "medium"})
        self.assertEqual(r1["fallbacks"], "default")
        self.assertEqual(r1["cache_control"], {"type": "ephemeral"})
        self.assertEqual(r1["max_tokens"], 128000)
        self.assertNotIn("temperature", r1)
        self.assertTrue(all(t["eager_input_streaming"] for t in r1["tools"]))
        for b in ("thinking-display-updates-2026-08-18", "server-side-fallback-2026-07-01", "compact-2026-01-12"):
            self.assertIn(b, beta)
        self.assertEqual(r2["system"], r1["system"])
        self.assertEqual(r2["messages"][:len(r1["messages"])], r1["messages"])
        back = r2["messages"][1]["content"]
        self.assertEqual(back[0], {"type": "thinking", "thinking": "Reading app.py.", "signature": "sig"})
        self.assertEqual(r2["messages"][2]["content"][0]["type"], "tool_result")
        self.assertIn("x = 1", r2["messages"][2]["content"][0]["content"])
        self.assertAlmostEqual(agent.cost_total, prices.cost("claude-opus-5-6", {
            "input_tokens": 30, "cache_write_tokens": 3000, "cache_read_tokens": 3000, "output_tokens": 70}))

    def test_refusal_fallback_and_bad_input(self):
        answers = [{"content": [{"type": "fallback", "from": {"model": "claude-opus-5-6"},
                                 "to": {"model": "claude-opus-5-5"}}, self.text("Here it is.")],
                    "stop_reason": "end_turn", "model": "claude-opus-5-5"},
                   {"content": [self.text("")], "stop_reason": "refusal",
                    "stop_details": {"type": "refusal", "category": "cyber", "explanation": "no"}},
                   {"content": [self.tool_use("read_file", {"limit": 3})], "stop_reason": "tool_use"}]
        tools = [{"type": "function", "function": {"name": "read_file", "parameters": {
            "type": "object", "required": ["path"], "properties": {"path": {"type": "string"}}}}}]
        with self.Mock(answers) as server:
            client = self.client(server)
            msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
            t1 = client.chat(msgs, tools=tools)
            t2 = client.chat(msgs, tools=tools)
            t3 = client.chat(msgs, tools=tools)
        self.assertIn("claude-opus-5-5 continued", t1.notices[0])
        self.assertEqual(t1.content, "Here it is.")
        self.assertEqual(t2.finish_reason, "refusal")
        self.assertIn("cyber", t2.refusal)
        self.assertTrue(t3.tool_calls[0].error.startswith("INVALID_JSON"))

    def test_errors_and_edited_history(self):
        with self.Mock([{"content": [self.text("ok")]}], status=401, error="invalid x-api-key") as server:
            client = self.client(server)
            from ashcode.llm import LLMError
            with self.assertRaises(LLMError) as caught:
                client.chat([{"role": "system", "content": "s"}, {"role": "user", "content": "go"}])
            self.assertTrue(getattr(caught.exception, "auth", False))
        with self.Mock([{"content": [self.text("ok")]}], status=400,
                       error="thinking blocks in the history do not match the conversation") as server:
            client = self.client(server)
            msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
            turn = client.chat(msgs)
            self.assertEqual(turn.content, "ok")
            retry = server.requests[-1]
            self.assertEqual(retry["thinking"]["block_binding"], {"prefix_mismatch_behavior": "drop_block"})
            self.assertIn("thinking-binding-controls-2026-08-01", server.headers[-1]["anthropic-beta"])

    def test_models_and_limits(self):
        with self.Mock([{"content": [self.text("ok")]}], models=["claude-opus-5-6", "claude-haiku-5-5"]) as server:
            client = self.client(server, "claude-haiku-5-5")
            self.assertEqual([m["id"] for m in client.list_models()], ["claude-opus-5-6", "claude-haiku-5-5"])
            self.assertEqual(client.context_length(), 1000000)
            self.assertEqual(client.output_limit(None), 64000)
            client.chat([{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}])
            req = server.requests[-1]
        self.assertNotIn("fallbacks", req)                  # Haiku: no server-side fallback
        self.assertEqual(req["thinking"]["display"], "summarized")


@unittest.skipUnless(HAVE_OPENAI, "OpenAI's package is not installed")
class OpenAIClientTests(Home):
    def test_stream_and_refused_parameters(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append(body)
                if "reasoning_effort" in body:
                    data = json.dumps({"error": {"message": "Unsupported parameter: 'reasoning_effort'",
                                                 "type": "invalid_request_error"}}).encode()
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for piece in ("Hel", "lo"):
                    chunk = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": body["model"],
                             "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]}
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                end = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": body["model"],
                       "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                       "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}}
                self.wfile.write(f"data: {json.dumps(end)}\n\ndata: [DONE]\n\n".encode())

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            from ashcode.providers.openai_client import OpenAIClient
            client = OpenAIClient("gpt-test", api_key="sk-test",
                                  base_url=f"http://127.0.0.1:{server.server_address[1]}/v1", effort="high")
            turn = client.chat([{"role": "system", "content": "s"}, {"role": "user", "content": "hi"},
                                {"role": "assistant", "content": "x", "reasoning_content": "r",
                                 "anthropic_content": []}],
                               options={"max_tokens": 50, "enable_thinking": False, "cache_slot": 0})
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(turn.content, "Hello")
        self.assertEqual(seen[0]["reasoning_effort"], "high")
        self.assertNotIn("reasoning_effort", seen[1])      # refused once, dropped
        self.assertEqual(seen[1]["max_completion_tokens"], 50)
        for key in ("enable_thinking", "cache_slot", "max_tokens"):
            self.assertNotIn(key, seen[1])
        self.assertEqual(seen[1]["messages"][2], {"role": "assistant", "content": "x"})


# --------------------------------------------------------------------------
# rules files and the rules check
# --------------------------------------------------------------------------

class RulesTests(Home):
    def test_shipped_files_parse(self):
        cpp = rules.load("cpp")
        self.assertEqual(cpp.source, "built-in")
        self.assertEqual(cpp.priority, ["correct", "leaks", "overhead", "duplicates", "guidelines", "naming"])
        self.assertEqual(cpp.setting("max_suggestions", 0), 3)
        self.assertIn("Exceptions are fine", cpp.body)
        self.assertIn(".cpp", cpp.list("extensions"))
        general = rules.load("general")
        self.assertIn("Minimum overhead", general.body)

    def test_overrides_and_detection(self):
        home = Path(os.environ["ASHCODE_HOME"])
        (home / "rules").mkdir(parents=True)
        (home / "rules" / "cpp.md").write_text("---\nlanguage: cpp\nextensions: .cpp\nmax_suggestions: 5\n---\nmine\n")
        self.assertEqual(rules.load("cpp", self.root, home).source, "user")
        (self.root / ".ash" / "rules").mkdir(parents=True)
        (self.root / ".ash" / "rules" / "cpp.md").write_text("---\nlanguage: cpp\nextensions: .cpp\n---\nproject\n")
        self.assertEqual(rules.load("cpp", self.root, home).body, "project")
        self.assertEqual(rules.detect(self.root, home), [])       # no C++ here yet
        rules.forget_detection()
        (self.root / "CMakeLists.txt").write_text("project(x)\n")
        # the project's own cpp.md has no markers; the built-in one is not consulted for them
        self.assertEqual(rules.detect(self.root, home), [])
        rules.forget_detection()
        for name in ("a.cpp", "b.cpp", "c.cpp"):
            (self.root / name).write_text("int x;\n")
        self.assertEqual(rules.detect(self.root, home), ["cpp"])
        section = rules.prompt_section(rules.active(self.root, home))
        self.assertIn("project", section)
        self.assertIn("# Coding rules", section)

    def test_rules_reach_the_instructions_and_the_review(self):
        for name in ("a.cpp", "b.cpp", "c.cpp"):
            (self.root / name).write_text("int x;\n")
        from ashcode.check.ai import review_system
        from ashcode.prompts import build_system_prompt
        prompt = build_system_prompt(self.root, self.root, Path(os.environ["ASHCODE_HOME"]), "bash", "m")
        self.assertIn("No duplicate code", prompt)
        self.assertIn("C++ Core Guidelines", prompt)
        review = review_system("functions snake_case", 2, self.root)
        self.assertIn("Exceptions are fine", review)
        self.assertIn("At most 2 suggestions", review)
        self.assertIn("functions snake_case", review)
        from ashcode.check import review as rv
        settings = rv.load_settings(self.root)
        self.assertEqual(settings["priority"][0], "correct")
        self.assertTrue(settings["rules_file"].endswith("cpp.md"))

    def test_scoring(self):
        from ashcode.rules import check
        leak = {"id": "leak", "title": "t", "expect": ["leaks"]}
        self.assertTrue(check.score(leak, [{"rule": "leaks", "confidence": 0.9}], 0.6).passed)
        self.assertFalse(check.score(leak, [{"rule": "leaks", "confidence": 0.3}], 0.6).passed)
        self.assertIn("missed leaks", check.score(leak, [{"rule": "correct"}], 0.6).why)
        clean = {"id": "c", "title": "t", "expect": []}
        self.assertTrue(check.score(clean, [], 0.6).passed)
        self.assertFalse(check.score(clean, [{"rule": "naming", "confidence": 0.8}], 0.6).passed)
        order = {"id": "o", "title": "t", "expect": ["leaks"], "first": "leaks"}
        self.assertFalse(check.score(order, [{"rule": "naming"}, {"rule": "leaks"}], 0.6).passed)
        self.assertTrue(check.score(order, [{"rule": "leaks"}, {"rule": "naming"}], 0.6).passed)

    def test_rules_check_with_a_model(self):
        from ashcode.rules import check
        data = check.cases_for("cpp")
        self.assertEqual(len(data["cases"]), 10)
        answers = {c["file"]: c for c in data["cases"]}

        class Model:
            """Answers each case perfectly except the duplicate-code one."""
            cloud = True
            provider = "anthropic"
            model = "claude-opus-5-6"
            prices = None

            def chat(self, messages, tools=None, options=None, on_event=None):
                user = messages[1]["content"]
                case = next(c for f, c in answers.items() if f"--- {f} " in user)
                assert "Exceptions are fine" in messages[0]["content"]
                expect = [] if case["id"] == "duplicate" else case["expect"]
                return AssistantTurn(content=json.dumps({"intent": "x", "suggestions": [
                    {"rule": r, "title": "t", "confidence": 0.9} for r in expect]}), cost=0.01)

            def turn_cost(self, usage):
                return None

        home = Path(os.environ["ASHCODE_HOME"])
        result = check.run(Model(), self.root, home, "cpp")
        self.assertEqual((result["passed"], result["total"]), (9, 10))
        self.assertEqual(result["misses"], {"duplicates": 1})
        self.assertEqual((result["quiet"], result["clean_total"]), (2, 2))
        self.assertAlmostEqual(result["cost"], 0.10)
        check.save_result(home, result)
        stored = check.load_results(home)
        self.assertEqual(len(stored), 1)
        self.assertEqual(check.previous(home, "anthropic", "claude-opus-5-6", "cpp")[0]["passed"], 9)
        lines = []

        class Out:
            def out(self, text):
                lines.append(text)
        check.show(Out(), result)
        self.assertIn("scored 9/10", lines[0])
        self.assertTrue(any("duplicates (missed 1×)" in l for l in lines))
        est = check.estimate(ac_like(), "x" * 9000, data["cases"])
        self.assertTrue(0 < est < 1)


    def test_csharp_rules(self):
        cs = rules.load("csharp")
        self.assertEqual(cs.title, "C# rules")
        self.assertEqual(cs.priority, ["correct", "leaks", "overhead", "duplicates", "guidelines", "naming"])
        self.assertIn("async void", cs.body)
        self.assertIn("Exceptions are fine", cs.body)
        for typed in ("c#", "C#", "cs", "csharp"):
            self.assertEqual(rules.load(typed).path.name, "csharp.md")
        self.assertEqual(rules.load("c++").path.name, "cpp.md")
        self.assertEqual(rules.display_name("csharp"), "C#")
        # C# projects are found by their project file, whatever it is called
        home = Path(os.environ["ASHCODE_HOME"])
        (self.root / "Shop.csproj").write_text("<Project Sdk=\"Microsoft.NET.Sdk\" />\n")
        self.assertEqual(rules.detect(self.root, home), ["csharp"])
        names = [r.path.name for r in rules.active(self.root, home)]
        self.assertEqual(names, ["general.md", "csharp.md"])
        from ashcode.check.ai import review_system
        review = review_system("methods PascalCase", 3, self.root, "csharp")
        self.assertTrue(review.startswith("You review a developer's C# changes"))
        self.assertIn("IHttpClientFactory", review)
        self.assertNotIn("std::unique_ptr", review)          # C++'s rules stay out of a C# review

    def test_rules_check_in_csharp(self):
        from ashcode.rules import check
        data = check.cases_for("csharp")
        self.assertEqual(len(data["cases"]), 10)
        self.assertEqual(sorted({r for c in data["cases"] for r in c["expect"]}),
                         ["correct", "duplicates", "guidelines", "leaks", "naming", "overhead"])
        self.assertEqual(sum(1 for c in data["cases"] if not c["expect"]), 2)
        by_file = {c["file"]: c for c in data["cases"]}

        class Model:
            cloud = False
            provider = "local"
            model = "qwen"

            def chat(self, messages, tools=None, options=None, on_event=None):
                assert "You review a developer's C# changes" in messages[0]["content"]
                case = next(c for f, c in by_file.items() if f"--- {f} " in messages[1]["content"])
                return AssistantTurn(content=json.dumps({"intent": "x", "suggestions": [
                    {"rule": r, "title": "t", "confidence": 0.9} for r in case["expect"]]}))
        result = check.run(Model(), self.root, Path(os.environ["ASHCODE_HOME"]), "csharp")
        self.assertEqual((result["passed"], result["total"], result["misses"]), (10, 10, {}))
        self.assertIsNone(result["cost"])        # the local AI: free

def ac_like():
    class C:
        cloud = True
        provider = "anthropic"
        model = "claude-opus-5-6"
        prices = None

        def turn_cost(self, usage):
            return 0.0
    return C()


if __name__ == "__main__":
    unittest.main()
