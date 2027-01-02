import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ashcode.agent import Agent, ToolBlockFilter  # noqa: E402
from ashcode.config import load_config  # noqa: E402
from ashcode.llm import ChatClient, extract_text_tool_calls, parse_arguments  # noqa: E402
from ashcode.permissions import Permissions  # noqa: E402
from ashcode.tools import ToolContext, ToolRegistry, default_tools  # noqa: E402
from ashcode.ui import QuietUI  # noqa: E402
from tests.fake_server import FakeLLM  # noqa: E402


class AgentTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        os.environ["ASHCODE_HOME"] = str(self.root / ".home")
        (self.root / ".git").mkdir()
        (self.root / "app.py").write_text("def add(a, b):\n    return a - b\n")

    def tearDown(self):
        self.tmp.cleanup()

    def make_agent(self, server, mode="default", answers=None, **overrides):
        config = load_config({"base_url": server.base_url, "permission_mode": mode, **overrides}, cwd=self.root)
        client = ChatClient(server.base_url, "local", "")
        client.resolve_model()
        ctx = ToolContext(cwd=self.root, project_root=self.root)
        perms = Permissions(mode, [], [])
        ui = QuietUI(answers=answers)
        agent = Agent(config, client, ToolRegistry(default_tools()), perms, ui, ctx)
        return agent, ui


class TestAgentLoop(AgentTestCase):
    def test_reads_edits_and_answers(self):
        replies = [
            {"content": "Let me look.", "tool_calls": [{"name": "read_file", "arguments": {"path": "app.py"}}]},
            {"tool_calls": [{"name": "edit_file", "arguments": {
                "path": "app.py", "old_string": "return a - b", "new_string": "return a + b"}}]},
            {"content": "Fixed: add() now returns a + b (app.py:2)."},
        ]
        with FakeLLM(replies) as server:
            agent, ui = self.make_agent(server, mode="accept-edits")
            answer = agent.run("fix the add function")
        self.assertIn("a + b", answer)
        self.assertEqual((self.root / "app.py").read_text(), "def add(a, b):\n    return a + b\n")
        # The tool results went back to the model as role=tool messages with matching ids.
        last = server.requests[-1]["messages"]
        tool_msgs = [m for m in last if m["role"] == "tool"]
        self.assertEqual(len(tool_msgs), 2)
        assistant_ids = [c["id"] for m in last if m["role"] == "assistant" for c in m.get("tool_calls", [])]
        self.assertEqual([m["tool_call_id"] for m in tool_msgs], assistant_ids)
        self.assertIn("1\tdef add", tool_msgs[0]["content"])
        self.assertTrue(server.requests[0]["tools"])
        self.assertEqual(server.requests[0]["messages"][0]["role"], "system")

    def test_system_prompt_is_stable_between_turns(self):
        replies = [{"content": "one"}, {"content": "two"}]
        with FakeLLM(replies) as server:
            agent, _ = self.make_agent(server)
            agent.run("hi")
            agent.run("again")
        self.assertEqual(server.requests[0]["messages"][0], server.requests[1]["messages"][0])
        self.assertEqual(server.requests[1]["messages"][1:3],
                         [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "one"}])

    def test_edit_asks_permission_in_default_mode_and_rejection_stops(self):
        replies = [
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "app.py"}}]},
            {"tool_calls": [{"name": "write_file", "arguments": {"path": "app.py", "content": "x = 1\n"}}]},
            {"content": "should not be reached"},
        ]
        with FakeLLM(replies) as server:
            agent, ui = self.make_agent(server, answers=["no"])
            agent.run("rewrite app.py")
        self.assertEqual(len(ui.asked), 1)
        self.assertIn("write_file(app.py)", ui.asked[0])
        self.assertIn("return a - b", (self.root / "app.py").read_text())
        self.assertEqual(len(server.requests), 2)    # stopped: the user said no without feedback

    def test_plan_mode_denies_edits(self):
        replies = [
            {"tool_calls": [{"name": "write_file", "arguments": {"path": "new.txt", "content": "hi"}}]},
            {"content": "Plan: create new.txt."},
        ]
        with FakeLLM(replies) as server:
            agent, ui = self.make_agent(server, mode="plan")
            answer = agent.run("make a file")
        self.assertFalse((self.root / "new.txt").exists())
        denied = [m for m in server.requests[-1]["messages"] if m["role"] == "tool"][0]["content"]
        self.assertIn("plan mode", denied)
        self.assertEqual(answer, "Plan: create new.txt.")

    def test_bash_tool_runs_and_keeps_cwd(self):
        (self.root / "sub").mkdir()
        replies = [
            {"tool_calls": [{"name": "bash", "arguments": {"command": "cd sub && echo hello"}}]},
            {"tool_calls": [{"name": "bash", "arguments": {"command": "pwd"}}]},
            {"content": "done"},
        ]
        with FakeLLM(replies) as server:
            agent, _ = self.make_agent(server, mode="yolo")
            agent.run("go")
        tools = [m for m in server.requests[-1]["messages"] if m["role"] == "tool"]
        self.assertIn("hello", tools[0]["content"])
        self.assertTrue(tools[1]["content"].strip().splitlines()[0].endswith("sub"))

    def test_text_tool_mode_fallback_when_server_rejects_tools(self):
        replies = [
            {"content": 'Reading.\n<tool_call>\n{"name": "read_file", "arguments": {"path": "app.py"}}\n</tool_call>'},
            {"content": "It subtracts instead of adding."},
        ]
        with FakeLLM(replies, reject_tools=True) as server:
            agent, _ = self.make_agent(server)
            answer = agent.run("what's wrong with add?")
        self.assertEqual(agent.tool_mode, "text")
        self.assertEqual(answer, "It subtracts instead of adding.")
        final = server.requests[-1]
        self.assertNotIn("tools", final)
        self.assertIn("<tool_call>", final["messages"][0]["content"])        # tools described in the prompt
        self.assertIn("<tool_response", final["messages"][-1]["content"])    # results as text

    def test_salvages_tool_call_written_as_text_in_native_mode(self):
        replies = [
            {"content": '<tool_call>{"name": "list_dir", "arguments": {}}</tool_call>'},
            {"content": "There is app.py."},
        ]
        with FakeLLM(replies) as server:
            agent, _ = self.make_agent(server)
            answer = agent.run("what files?")
        self.assertEqual(answer, "There is app.py.")
        tool = [m for m in server.requests[-1]["messages"] if m["role"] == "tool"][0]
        self.assertIn("app.py", tool["content"])

    def test_unknown_tool_and_bad_arguments_are_reported(self):
        replies = [
            {"tool_calls": [{"name": "teleport", "arguments": {}},
                            {"name": "read_file", "arguments": "{not json"}]},
            {"content": "ok"},
        ]
        with FakeLLM(replies) as server:
            agent, _ = self.make_agent(server)
            agent.run("x")
        tools = [m["content"] for m in server.requests[-1]["messages"] if m["role"] == "tool"]
        self.assertIn("no tool named", tools[0])
        self.assertIn("Error", tools[1])

    def test_repeated_identical_call_is_cut_off(self):
        call = {"tool_calls": [{"name": "grep", "arguments": {"pattern": "zzz_not_there"}}]}
        replies = [call, call, call, {"content": "giving up"}]
        with FakeLLM(replies) as server:
            agent, _ = self.make_agent(server)
            agent.run("find zzz")
        tools = [m["content"] for m in server.requests[-1]["messages"] if m["role"] == "tool"]
        self.assertIn("three times", tools[-1])

    def test_context_exceeded_triggers_compaction_and_retry(self):
        replies = [
            {"content": "first answer"},
            {"status": 400, "error": "context_length_exceeded: prompt too long", "code": "context_length_exceeded"},
            {"content": "SUMMARY: the user said hi; we answered."},
            {"content": "second answer"},
        ]
        with FakeLLM(replies) as server:
            agent, _ = self.make_agent(server)
            agent.run("hi")
            answer = agent.run("more")
        self.assertEqual(answer, "second answer")
        self.assertIn("SUMMARY", server.requests[-1]["messages"][1]["content"])

    def test_auto_compaction_when_near_the_window(self):
        replies = [{"content": "x" * 50}, {"content": "y" * 50, "prompt_tokens": 7000},
                   {"content": "summary text"}, {"content": "ok"}]
        with FakeLLM(replies, context_length=8000) as server:
            agent, _ = self.make_agent(server)
            agent.run("a")
            agent.run("a2")
            agent.run("b")
        self.assertIn("summary text", server.requests[-1]["messages"][1]["content"])
        self.assertEqual(server.requests[-1]["messages"][-1], {"role": "user", "content": "b"})

    def test_reasoning_is_kept_for_kv_reuse(self):
        replies = [{"content": "answer", "reasoning": "thinking about it"}, {"content": "next"}]
        with FakeLLM(replies, model_id="qwen3.6-colibri") as server:
            agent, _ = self.make_agent(server)
            agent.run("q1")
            agent.run("q2")
        second = server.requests[1]
        self.assertTrue(second.get("preserve_thinking"))
        self.assertEqual(second["messages"][2].get("reasoning_content"), "thinking about it")


class TestParsing(unittest.TestCase):
    def test_parse_arguments_tolerates_slips(self):
        self.assertEqual(parse_arguments('{"a": 1,}'), {"a": 1})
        self.assertEqual(parse_arguments("{'a': 'b'}"), {"a": "b"})
        self.assertEqual(parse_arguments('"{\\"a\\": 2}"'), {"a": 2})
        self.assertEqual(parse_arguments(""), {})

    def test_extract_json_and_xml_tool_calls(self):
        text = ('I will read it.\n<tool_call>\n{"name": "read_file", "arguments": {"path": "a.py"}}\n</tool_call>\n'
                '<tool_call><function=bash><parameter=command>ls -la</parameter></function></tool_call>')
        rest, calls = extract_text_tool_calls(text)
        self.assertEqual(rest, "I will read it.")
        self.assertEqual([c.name for c in calls], ["read_file", "bash"])
        self.assertEqual(json.loads(calls[1].arguments), {"command": "ls -la"})

    def test_stream_filter_hides_tool_blocks(self):
        seen = []
        f = ToolBlockFilter(lambda k, d: seen.append((k, d)))
        for piece in ["Hello <to", "ol_call>{\"name\":", "\"x\"}</tool_", "call> bye"]:
            f("text", piece)
        text = "".join(d for k, d in seen if k == "text")
        self.assertEqual(text, "Hello  bye")


if __name__ == "__main__":
    unittest.main()
