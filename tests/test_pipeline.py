import argparse
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ashtrain.pipeline import STEPS, Pipeline, sft_steps  # noqa: E402


def args(**kw):
    base = dict(base="Qwen/Qwen3-4B", count=10, attempts=2, parallel=2, label="t", min_samples=3, steps=None,
                max_len=4096, quant="Q4_K_M", from_step=None, yes=True)
    base.update(kw)
    return argparse.Namespace(**base)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("ASHCODE_HOME")
        os.environ["ASHCODE_HOME"] = self.tmp.name

    def tearDown(self):
        if self.old is None:
            os.environ.pop("ASHCODE_HOME", None)
        else:
            os.environ["ASHCODE_HOME"] = self.old
        self.tmp.cleanup()

    def test_steps_sized_to_data(self):
        self.assertEqual(sft_steps(1072), 51)       # ~3 passes over the paper-sized set
        self.assertEqual(sft_steps(100000), 300)    # capped at the paper's 300
        self.assertEqual(sft_steps(5), 10)

    def test_runs_in_order_resumes_and_reruns_from(self):
        calls = []
        home = Path(self.tmp.name)

        def fake_run(argv):
            calls.append(argv[2:])
            if argv[2:4] == ["ashtrain", "data"] and "--subcalls" in argv:
                out = Path(argv[argv.index("--out") + 1])
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text("{}\n{}\n{}\n{}\n")
            return 0

        p = Pipeline(args(), run=fake_run, log=lambda *_: None)
        p.preflight = lambda: p.finish("preflight") or True     # no GPU in CI
        self.assertEqual(p.run(), 0)
        modules = [c[0] + " " + c[1] for c in calls]
        self.assertEqual(modules[:2], ["ashbench run", "ashbench collect"])
        self.assertIn("ashtrain sft", modules)
        self.assertIn("ashtrain export", modules)
        self.assertEqual(modules[-1], "ashbench run")
        sft = next(c for c in calls if c[:2] == ["ashtrain", "sft"])
        self.assertEqual(sft[sft.index("--steps") + 1], "10")    # 4 samples -> the minimum
        state = json.loads((home / "train" / "pipeline.json").read_text())
        self.assertEqual(state["done"], STEPS)
        calls.clear()
        p2 = Pipeline(args(), run=fake_run, log=lambda *_: None)
        self.assertEqual(p2.run(), 0)
        self.assertEqual(calls, [])                               # all done: nothing reruns
        p3 = Pipeline(args(from_step="sft"), run=fake_run, log=lambda *_: None)
        self.assertEqual(p3.run(), 0)
        self.assertEqual(calls[0][:2], ["ashtrain", "sft"])

    def test_stops_when_data_is_too_small(self):
        def fake_run(argv):
            if "--subcalls" in argv:
                out = Path(argv[argv.index("--out") + 1])
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text("{}\n")
            return 0
        logs = []
        p = Pipeline(args(min_samples=50), run=fake_run, log=logs.append)
        p.state["done"] = ["preflight", "baseline", "collect"]
        self.assertEqual(p.run(), 1)
        self.assertTrue(any("Only 1 sub-call samples" in l for l in logs))
        self.assertNotIn("data", p.state["done"])          # it resumes at data next time


if __name__ == "__main__":
    unittest.main()
