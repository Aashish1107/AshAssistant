import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ashcode.agent import Agent  # noqa: E402
from ashcode.config import load_config  # noqa: E402
from ashcode.llm import ChatClient  # noqa: E402
from ashcode.permissions import Permissions  # noqa: E402
from ashcode.tools import ToolContext, ToolRegistry, default_tools  # noqa: E402
from ashcode.tools.base import ToolError  # noqa: E402
from ashcode.tools.repl import PythonREPL, REPLError  # noqa: E402
from ashcode.ui import QuietUI  # noqa: E402
from tests.fake_server import FakeLLM  # noqa: E402


class REPLTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repl = PythonREPL(Path(self.tmp.name), {"max_subcalls": 3})

    def tearDown(self):
        self.repl.stop()
        self.tmp.cleanup()

    def test_variables_persist_and_expressions_print(self):
        self.assertTrue(self.repl.run("x = 21")["ok"])
        reply = self.repl.run("x * 2")
        self.assertEqual(reply["stdout"].strip(), "42")
        self.assertIn("x", reply["vars"])

    def test_errors_and_subprocess_output_do_not_break_the_protocol(self):
        reply = self.repl.run("import os; os.system('echo noisy-child'); 1/0")
        self.assertFalse(reply["ok"])
        self.assertIn("ZeroDivisionError", reply["error"])
        self.assertEqual(self.repl.run("'still alive'")["stdout"].strip(), "still alive")

    def test_store_and_chunks(self):
        name = self.repl.store("line\n" * 30000)
        reply = self.repl.run(f"parts = chunks({name}, 50000); len(parts), sum(map(len, parts)) == len({name})")
        self.assertEqual(reply["stdout"].strip(), "(3, True)")

    def test_timeout_restarts(self):
        with self.assertRaises(REPLError):
            self.repl.run("import time; time.sleep(10)", timeout=1)
        self.assertEqual(self.repl.run("1 + 1", timeout=30)["stdout"].strip(), "2")


class SubcallTests(unittest.TestCase):
    def test_llm_batch_runs_in_parallel_on_non_root_slots(self):
        seen, active, peak = [], [0], [0]
        lock = threading.Lock()

        def answer(body):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
                seen.append(body.get("cache_slot"))
            time.sleep(0.3)
            with lock:
                active[0] -= 1
            text = body["messages"][-1]["content"]
            return {"content": "ECHO:" + text[-5:]}

        with tempfile.TemporaryDirectory() as tmp, FakeLLM([]) as server:
            server.subcall = answer
            repl = PythonREPL(Path(tmp), {"base_url": server.base_url, "model": "m", "colibri": True,
                                          "slots": [1, 2, 3], "max_subcalls": 10})
            try:
                reply = repl.run("res = llm_batch(['part-' + str(i) for i in range(6)]); res")
                self.assertTrue(reply["ok"], reply)
                self.assertIn("ECHO:art-0", reply["stdout"])
                self.assertEqual(reply["subcalls"], 6)
                self.assertNotIn(0, seen)                       # slot 0 is the conversation's
                self.assertEqual(sorted(set(seen)), [1, 2, 3])
                self.assertGreaterEqual(peak[0], 3)              # really parallel
                over = repl.run("llm_batch(['x'] * 5)")          # 6 + 5 > budget of 10
                self.assertIn("BudgetExceeded", over["error"])
                repl.reset_budget()
                self.assertTrue(repl.run("llm_query('again')")["ok"])
            finally:
                repl.stop()


class AgentRLMTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        os.environ["ASHCODE_HOME"] = str(self.root / ".home")
        (self.root / ".git").mkdir()
        lines = [f"INFO ok {i}" for i in range(4000)]
        lines[1234] = "ERROR E4012 database pool exhausted"
        (self.root / "big.log").write_text("\n".join(lines))

    def tearDown(self):
        self.tmp.cleanup()

    def test_long_output_is_offloaded_and_processed_with_code(self):
        replies = [
            {"tool_calls": [{"name": "bash", "arguments": {"command": "cat big.log"}}]},
            {"tool_calls": [{"name": "python", "arguments": {
                "code": "import re\nhits = [l for l in out_1.splitlines() if 'ERROR' in l]\n"
                        "notes = llm_batch(['summarize: ' + h for h in hits])\nprint(hits, notes)"}}]},
            {"content": "Root cause: E4012."},
        ]
        health = {"status": "ok", "arch": "qwen36", "kv_slots": 4}
        with FakeLLM(replies, health=health) as server:
            server.subcall = lambda body: {"content": "pool exhausted"}
            config = load_config({"base_url": server.base_url, "permission_mode": "yolo"}, cwd=self.root)
            client = ChatClient(server.base_url, "local", "")
            client.resolve_model()
            ctx = ToolContext(cwd=self.root, project_root=self.root)
            agent = Agent(config, client, ToolRegistry(default_tools(python=True)), Permissions("yolo", [], []),
                          QuietUI(), ctx)
            try:
                answer = agent.run("what is the root-cause error in big.log?")
            finally:
                agent.close()
        self.assertEqual(answer, "Root cause: E4012.")
        streamed = [r for r in server.requests if r.get("stream") is not False]
        tools = [m for m in streamed[-1]["messages"] if m["role"] == "tool"]
        self.assertIn("python variable `out_1`", tools[0]["content"])
        self.assertLess(len(tools[0]["content"]), 4000)                  # a preview, not 60 KB
        self.assertIn("E4012 database pool exhausted", tools[1]["content"])
        self.assertIn("pool exhausted", tools[1]["content"])
        self.assertTrue(all(r.get("cache_slot") == 0 for r in streamed))  # the root keeps slot 0
        subcalls = [r for r in server.requests if r.get("stream") is False]
        self.assertTrue(subcalls and all(r.get("cache_slot") in (1, 2, 3) for r in subcalls))
        self.assertIn("python", [t["function"]["name"] for t in streamed[0]["tools"]])

    def test_iteration_cap(self):
        ctx = ToolContext(cwd=self.root, project_root=self.root, rlm_max_iterations=1)
        ctx.repl = PythonREPL(self.root, {})
        tool = ToolRegistry(default_tools(python=True)).get("python")
        try:
            tool.run({"code": "1"}, ctx)
            with self.assertRaises(ToolError):
                tool.run({"code": "2"}, ctx)
        finally:
            ctx.repl.stop()


if __name__ == "__main__":
    unittest.main()


class AshMiniRoutingTests(unittest.TestCase):
    def test_subcalls_go_to_ash_mini_when_it_runs(self):
        from ashai.memory import build_plan
        from ashai.mini import core_vram_budget
        self.assertEqual(core_vram_budget(8.0, {"enabled": True, "vram_gb": 3}), 4.5)
        self.assertIsNone(core_vram_budget(8.0, {"enabled": False}))
        self.assertIn("--vram", build_plan("balanced", vram_gb=4.5).args)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            os.environ["ASHCODE_HOME"] = str(root / ".home")
            replies = [{"tool_calls": [{"name": "python", "arguments": {"code": "print(llm_batch(['a', 'b']))"}}]},
                       {"content": "ok"}]
            with FakeLLM(replies, health={"status": "ok", "arch": "qwen36", "kv_slots": 2}) as core, \
                    FakeLLM([], model_id="ash-mini", health={"status": "ok", "arch": "qwen36", "kv_slots": 4}) as mini:
                mini.subcall = lambda body: {"content": "from mini"}
                core.subcall = lambda body: {"content": "from core"}
                config = load_config({"base_url": core.base_url, "permission_mode": "yolo",
                                      "mini": {"enabled": True, "base_url": mini.base_url}}, cwd=root)
                client = ChatClient(core.base_url, "local", "")
                client.resolve_model()
                agent = Agent(config, client, ToolRegistry(default_tools(python=True)),
                              Permissions("yolo", [], []), QuietUI(), ToolContext(cwd=root, project_root=root))
                try:
                    agent.run("go")
                finally:
                    agent.close()
                self.assertEqual(agent.subcalls_on, "Ash-mini (ash-mini)")
                self.assertEqual(sum(1 for r in mini.requests if r.get("stream") is False), 2)
                self.assertFalse(any(r.get("stream") is False for r in core.requests))
                slots = sorted(r.get("cache_slot") for r in mini.requests if r.get("stream") is False)
                self.assertEqual(slots, [0, 1])               # Ash-mini's own slots

    def test_root_slot_from_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            os.environ["ASHCODE_HOME"] = str(root / ".home")
            os.environ["ASHCODE_ROOT_SLOT"] = "2"
            os.environ["ASHCODE_SUBCALL_SLOTS"] = "3"
            try:
                with FakeLLM([{"content": "ok"}], health={"status": "ok", "arch": "qwen36", "kv_slots": 4}) as core:
                    config = load_config({"base_url": core.base_url}, cwd=root)
                    client = ChatClient(core.base_url, "local", "")
                    client.resolve_model()
                    agent = Agent(config, client, ToolRegistry(default_tools(python=True)),
                                  Permissions("yolo", [], []), QuietUI(), ToolContext(cwd=root, project_root=root))
                    agent.run("hi")
                    agent.close()
                    self.assertEqual(core.requests[-1]["cache_slot"], 2)
                    self.assertEqual(agent.ctx.repl.config["slots"], [3])
            finally:
                os.environ.pop("ASHCODE_ROOT_SLOT", None)
                os.environ.pop("ASHCODE_SUBCALL_SLOTS", None)
