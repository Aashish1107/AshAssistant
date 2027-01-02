import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ashbench import cli as bench_cli  # noqa: E402
from ashbench.generator import FAMILIES, generate  # noqa: E402
from ashtrain.data import build_sft, build_subcall_sft  # noqa: E402
from tests.fake_server import FakeLLM  # noqa: E402


def cwd_of(body):
    m = re.search(r"Working directory: (.+)", body["messages"][0]["content"])
    return Path(m.group(1).strip())


class GeneratorTests(unittest.TestCase):
    def test_every_family_is_solvable_and_checked(self):
        for family in FAMILIES:
            for task in generate(6, seed=3, families=[family]):
                folder = Path(tempfile.mkdtemp())
                try:
                    task.setup(folder)
                    self.assertFalse(task.check(folder, "I could not do it.")[0], task.id)
                    self.assertTrue(task.check(folder, task.solve(folder))[0], task.id)
                finally:
                    shutil.rmtree(folder)

    def test_seeds_are_stable(self):
        a = [(t.id, t.prompt) for t in generate(20, seed=5)]
        b = [(t.id, t.prompt) for t in generate(20, seed=5)]
        self.assertEqual(a, b)
        self.assertEqual(len({t.id for t in generate(300, seed=0)}), 300)


class CollectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.old_home = os.environ.get("ASHCODE_HOME")
        os.environ["ASHCODE_HOME"] = str(self.home)

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("ASHCODE_HOME", None)
        else:
            os.environ["ASHCODE_HOME"] = self.old_home
        self.tmp.cleanup()

    def test_collect_labels_resumes_and_feeds_ashtrain(self):
        def python_call(body):
            return {"tool_calls": [{"name": "python", "arguments": {"code": (
                "parts = chunks(open('service.log').read(), 200000)\n"
                "notes = llm_batch(['root causes in: ' + p[:100] for p in parts])\nprint(len(notes))")}}]}

        def oracle(body):
            log = (cwd_of(body) / "service.log").read_text()
            codes = sorted({m for m in re.findall(r"ERROR (E\d{4})", log) if not m.startswith("E9")})
            return {"content": "\n".join(f"- {c}: root cause" for c in codes)}

        tasks = generate(2, seed=0, families=["logs"])
        with FakeLLM([python_call, oracle, python_call, oracle]) as server:
            server.subcall = lambda body: {"content": "pool exhausted and cert expired"}
            out = io.StringIO()
            with redirect_stdout(out):
                bench_cli.main(["collect", "--count", "2", "--families", "logs", "--label", "t",
                                "--", "--base-url", server.base_url])
            self.assertIn("logs 2/2", out.getvalue())
            # resume: nothing left to do, the server is not asked again
            asked = len(server.requests)
            with redirect_stdout(io.StringIO()) as again:
                bench_cli.main(["collect", "--count", "2", "--families", "logs", "--label", "t",
                                "--", "--base-url", server.base_url])
            self.assertIn("0 to go", again.getvalue())
            self.assertEqual(len(server.requests), asked)
        folder = self.home / "trajectories"
        records = [json.loads(l) for l in (folder / "collect-t.jsonl").read_text().splitlines()]
        self.assertEqual(len(records), 2)
        self.assertTrue(all(r["outcome"]["passed"] for r in records))
        self.assertEqual({r["outcome"]["task"] for r in records}, {t.id for t in tasks})
        subcalls = [json.loads(l) for l in (folder / "collect-t.subcalls.jsonl").read_text().splitlines()]
        self.assertTrue(subcalls and all(s["outcome"]["passed"] for s in subcalls))
        self.assertIn("root causes in", subcalls[0]["prompt"])
        mini = build_subcall_sft([folder], self.home / "mini.jsonl")
        self.assertGreater(mini.samples, 0)
        sample = json.loads((self.home / "mini.jsonl").read_text().splitlines()[0])
        self.assertEqual([m["role"] for m in sample["messages"]], ["system", "user", "assistant"])
        sft = build_sft([folder], self.home / "sft.jsonl")
        self.assertEqual(sft.trajectories, 2)       # the sub-call log is not read as trajectories
        self.assertGreater(sft.samples, 0)

    def test_slot_plan(self):
        health = {"status": "ok", "arch": "qwen36", "kv_slots": 4}
        with FakeLLM([], health=health) as server:
            envs = bench_cli._slot_plan(["--base-url", server.base_url], 2)
            self.assertEqual([e["ASHCODE_ROOT_SLOT"] for e in envs], ["0", "1"])
            self.assertEqual(envs[0]["ASHCODE_SUBCALL_SLOTS"], "2,3")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(len(bench_cli._slot_plan(["--base-url", server.base_url], 8)), 3)


if __name__ == "__main__":
    unittest.main()
